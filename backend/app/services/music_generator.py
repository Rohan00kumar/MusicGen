from __future__ import annotations

import math
import struct
import wave
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
from sqlalchemy.orm import Session

from app.config import get_settings
from app.logging_utils import log_execution
from app.models.entities import MusicConcept, MusicTrack
from app.providers.ace_step import ACEStepProvider, ACEStepUnavailableError
from app.providers.suno import SunoProvider
from app.security import sanitize_filename, sha256_file
from app.services.license_validator import LicenseValidatorService
from app.services.settings_service import get_setting


def synthesize_dry_run_wav(
    dest: Path,
    *,
    duration_seconds: float = 12.0,
    bpm: int = 96,
    sample_rate: int = 44100,
    seed: int = 42,
) -> Path:
    """
    Generate a clean harmonic ambient WAV strictly for dry-run / automated testing.
    Always marked with is_dry_run_fixture=True and commercial_use_allowed=False so it
    can NEVER be mistaken for AI-generated music or published to YouTube.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    n_samples = int(max(3.0, duration_seconds) * sample_rate)
    t = np.linspace(0.0, duration_seconds, n_samples, endpoint=False, dtype=np.float32)

    # Soft minor-9th harmonic chord progression shifted by seed so dry-run fixtures stay unique
    shift = 2.0 ** (((seed % 12) - 4) / 12.0)
    chords = [
        [220.0 * shift, 261.63 * shift, 329.63 * shift, 493.88 * shift],
        [174.61 * shift, 220.0 * shift, 261.63 * shift, 329.63 * shift],
        [130.81 * shift, 196.0 * shift, 246.94 * shift, 329.63 * shift],
        [196.0 * shift, 246.94 * shift, 293.66 * shift, 392.0 * shift],
    ]
    signal = np.zeros(n_samples, dtype=np.float32)
    seg_len = max(1, n_samples // len(chords))
    for i, chord in enumerate(chords):
        start = i * seg_len
        end = n_samples if i == len(chords) - 1 else (i + 1) * seg_len
        seg_t = t[start:end] - t[start]
        pad = np.zeros(end - start, dtype=np.float32)
        for freq in chord:
            pad += 0.14 * np.sin(2.0 * math.pi * freq * seg_t)
            pad += 0.05 * np.sin(2.0 * math.pi * freq * 2.0 * seg_t)
        # Gentle crossfade envelope per chord
        env = np.minimum(1.0, seg_t / 0.6) * np.minimum(1.0, (seg_t[-1] - seg_t + 0.001) / 0.6)
        signal[start:end] += pad * env

    # Subtle beat-synced pulse using BPM
    beat_freq = max(0.5, bpm / 60.0)
    beat_env = np.power(np.maximum(0.0, np.sin(math.pi * beat_freq * t)), 8)
    sub = 0.18 * np.sin(2.0 * math.pi * 55.0 * t) * beat_env
    signal += sub

    # Master fade-in / fade-out and headroom
    fade_samples = min(n_samples // 4, int(1.2 * sample_rate))
    if fade_samples > 0:
        signal[:fade_samples] *= np.linspace(0.0, 1.0, fade_samples, dtype=np.float32)
        signal[-fade_samples:] *= np.linspace(1.0, 0.0, fade_samples, dtype=np.float32)

    peak = float(np.max(np.abs(signal))) or 1.0
    signal = (signal / peak) * 0.72
    pcm = np.int16(np.clip(signal, -1.0, 1.0) * 32767)

    with wave.open(str(dest), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        stereo = np.column_stack((pcm, pcm)).ravel()
        wf.writeframes(struct.pack(f"<{len(stereo)}h", *stereo.tolist()))

    return dest


class MusicGeneratorService:
    """Orchestrates Suno AI -> ACE-Step 1.5 fallback with rights & hardware validation."""

    def __init__(
        self,
        suno: Optional[SunoProvider] = None,
        ace_step: Optional[ACEStepProvider] = None,
        license_validator: Optional[LicenseValidatorService] = None,
    ) -> None:
        self.settings = get_settings()
        self.suno = suno or SunoProvider()
        self.ace_step = ace_step or ACEStepProvider()
        self.license_validator = license_validator or LicenseValidatorService()

    def generate_for_concept(
        self,
        db: Session,
        concept: MusicConcept,
        *,
        preferred_provider: Optional[str] = None,
        duration_override: Optional[int] = None,
        seed: Optional[int] = None,
        dry_run: bool = False,
        workflow_run_id: Optional[int] = None,
    ) -> MusicTrack:
        target_duration = int(duration_override or concept.duration_seconds or 180)
        provider = (preferred_provider or get_setting(db, "PRIMARY_MUSIC_PROVIDER", "suno")).lower().strip()

        if dry_run:
            fixture_duration = min(target_duration, 15)
            dest = self.settings.music_dir / f"DRYRUN_{sanitize_filename(concept.song_title)}.wav"
            synthesize_dry_run_wav(dest, duration_seconds=float(fixture_duration), bpm=concept.bpm)
            track = MusicTrack(
                workflow_run_id=workflow_run_id,
                concept_id=concept.id,
                title=concept.song_title,
                genre=concept.genre,
                provider="local_fixture",
                generation_prompt=concept.music_prompt,
                lyrics=concept.lyrics,
                seed=seed or 42,
                audio_path=str(dest),
                audio_format="wav",
                duration_seconds=float(fixture_duration),
                file_size_bytes=dest.stat().st_size,
                content_hash=sha256_file(dest),
                export_authorized=True,
                commercial_use_allowed=False,
                license_reference="internal://dry-run-fixture (NOT FOR PUBLISHING)",
                generation_status="COMPLETED",
                is_dry_run_fixture=True,
                provider_metadata_json={
                    "provider": "local_fixture",
                    "note": "Synthesized harmonic test WAV for dry-run pipeline verification only.",
                },
            )
            db.add(track)
            db.flush()
            self.license_validator.record_track_license(db, track, notes="Dry-run test fixture only.")
            log_execution(
                db,
                "music_generator",
                f"Created clearly labeled DRY-RUN fixture audio '{dest.name}' ({fixture_duration}s).",
                workflow_run_id=workflow_run_id,
            )
            return track

        suno_meta: Dict[str, Any] = {}
        if provider == "suno":
            suno_res = self.suno.attempt_generation(
                db,
                song_title=concept.song_title,
                music_prompt=concept.music_prompt,
                lyrics=concept.lyrics,
                workflow_run_id=workflow_run_id,
            )
            suno_meta = suno_res.to_metadata()
            if suno_res.requires_user_action:
                track = MusicTrack(
                    workflow_run_id=workflow_run_id,
                    concept_id=concept.id,
                    title=concept.song_title,
                    genre=concept.genre,
                    provider="suno",
                    share_url=suno_res.share_url or None,
                    generation_prompt=concept.music_prompt,
                    lyrics=concept.lyrics,
                    export_authorized=False,
                    commercial_use_allowed=False,
                    license_reference=suno_res.license_reference,
                    generation_status="WAITING_FOR_AUDIO",
                    provider_metadata_json=suno_meta,
                )
                db.add(track)
                db.flush()
                self.license_validator.record_track_license(db, track, notes=suno_res.message)
                return track

            if suno_res.should_fallback_ace_step:
                provider = get_setting(db, "FALLBACK_MUSIC_PROVIDER", "ace_step").lower().strip()

        if provider == "ace_step":
            try:
                res = self.ace_step.generate(
                    db,
                    song_title=concept.song_title,
                    prompt=concept.music_prompt,
                    lyrics=concept.lyrics,
                    duration_seconds=target_duration,
                    bpm=concept.bpm,
                    seed=seed,
                    workflow_run_id=workflow_run_id,
                )
                audio_file = Path(res["audio_path"])
                track = MusicTrack(
                    workflow_run_id=workflow_run_id,
                    concept_id=concept.id,
                    title=concept.song_title,
                    genre=concept.genre,
                    provider="ace_step",
                    provider_song_id=res.get("provider_song_id"),
                    generation_prompt=concept.music_prompt,
                    lyrics=concept.lyrics,
                    seed=seed,
                    audio_path=str(audio_file),
                    audio_format=res.get("audio_format", "wav"),
                    duration_seconds=float(target_duration),
                    file_size_bytes=audio_file.stat().st_size if audio_file.exists() else 0,
                    content_hash=sha256_file(audio_file) if audio_file.exists() else None,
                    export_authorized=True,
                    commercial_use_allowed=True,
                    license_reference=res["license_reference"],
                    generation_status="COMPLETED",
                    provider_metadata_json={**res, "suno_fallback_from": suno_meta} if suno_meta else res,
                )
                db.add(track)
                db.flush()
                self.license_validator.record_track_license(db, track, notes="Generated locally via ACE-Step 1.5 (MIT).")
                return track
            except ACEStepUnavailableError as exc:
                log_execution(
                    db,
                    "music_generator",
                    f"ACE-Step 1.5 unavailable: {exc}. Marking track WAITING_FOR_AUDIO so user can import authorized audio or start ACE-Step server.",
                    level="WARNING",
                    workflow_run_id=workflow_run_id,
                )
                track = MusicTrack(
                    workflow_run_id=workflow_run_id,
                    concept_id=concept.id,
                    title=concept.song_title,
                    genre=concept.genre,
                    provider="ace_step",
                    generation_prompt=concept.music_prompt,
                    lyrics=concept.lyrics,
                    seed=seed,
                    export_authorized=False,
                    commercial_use_allowed=False,
                    license_reference="pending://start-ace-step-or-import-authorized-audio",
                    generation_status="WAITING_FOR_AUDIO",
                    provider_metadata_json={"error": str(exc), "suno_fallback_from": suno_meta},
                )
                db.add(track)
                db.flush()
                return track

        raise ValueError(f"Unsupported music provider: {provider}")
