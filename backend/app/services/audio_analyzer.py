from __future__ import annotations

import math
import subprocess
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from sqlalchemy.orm import Session

from app.config import find_ffmpeg_binary, get_settings
from app.logging_utils import log_execution
from app.models.entities import AudioAnalysis, MusicTrack
from app.services.settings_service import get_float_setting


class AudioAnalyzerService:
    """
    Analyzes audio files using Librosa (when installed) or NumPy/SciPy WAV fallback,
    validates technical integrity, and normalizes loudness via FFmpeg (-14 LUFS default).
    """

    def __init__(self) -> None:
        self.settings = get_settings()

    def analyze_and_normalize(
        self,
        db: Session,
        track: MusicTrack,
        *,
        min_duration_seconds: float = 5.0,
        normalize: bool = True,
    ) -> AudioAnalysis:
        if not track.audio_path or not Path(track.audio_path).is_file():
            raise FileNotFoundError(f"Audio file missing for track '{track.title}': {track.audio_path}")

        audio_path = Path(track.audio_path)
        file_size = audio_path.stat().st_size
        issues: List[str] = []

        if file_size == 0:
            raise ValueError("Audio file is empty (0 bytes).")

        metrics = self._extract_features(audio_path)

        # Validation checks
        if metrics["duration_seconds"] < min_duration_seconds:
            issues.append(f"Duration too short ({metrics['duration_seconds']:.1f}s < {min_duration_seconds:.1f}s).")
        if metrics["silence_percentage"] > 45.0:
            issues.append(f"Excessive silence detected ({metrics['silence_percentage']:.1f}%).")
        if metrics["clipping_ratio"] > 0.05:
            issues.append(f"Severe clipping detected ({metrics['clipping_ratio']*100:.2f}% of samples).")
        if metrics["rms_energy"] < 0.002:
            issues.append("Audio signal is near-silent (extremely low RMS energy).")

        # Duplicate hash check against other tracks
        if track.content_hash:
            dup = (
                db.query(MusicTrack)
                .filter(MusicTrack.content_hash == track.content_hash, MusicTrack.id != track.id)
                .first()
            )
            if dup:
                issues.append(f"Duplicate audio hash matches existing track '{dup.title}' (ID {dup.id}).")

        # Loudness normalization via FFmpeg (preserving original file separately)
        normalized_path: Optional[str] = None
        if normalize:
            target_lufs = get_float_setting(db, "AUDIO_TARGET_LUFS", -14.0)
            ffmpeg_bin = find_ffmpeg_binary(self.settings.ffmpeg_path)
            if ffmpeg_bin:
                norm_dest = audio_path.with_name(f"{audio_path.stem}_norm{audio_path.suffix}")
                try:
                    cmd = [
                        ffmpeg_bin,
                        "-y",
                        "-i",
                        str(audio_path),
                        "-af",
                        f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11",
                        "-ar",
                        str(metrics["sample_rate"]),
                        str(norm_dest),
                    ]
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
                    if proc.returncode == 0 and norm_dest.is_file() and norm_dest.stat().st_size > 0:
                        normalized_path = str(norm_dest)
                        track.normalized_audio_path = normalized_path
                except Exception as exc:
                    log_execution(db, "audio_analyzer", f"FFmpeg normalization skipped: {exc}", level="WARNING", workflow_run_id=track.workflow_run_id)

        validation_passed = len(issues) == 0
        summary = (
            f"{metrics['duration_seconds']:.1f}s | {metrics['bpm']:.0f} BPM | "
            f"{metrics['loudness_lufs']:.1f} LUFS est. | {metrics['silence_percentage']:.1f}% silence | "
            f"{'PASS' if validation_passed else 'ISSUES: ' + '; '.join(issues)}"
        )

        existing = db.query(AudioAnalysis).filter(AudioAnalysis.track_id == track.id).first()
        if existing is None:
            existing = AudioAnalysis(track_id=track.id)
            db.add(existing)

        existing.duration_seconds = metrics["duration_seconds"]
        existing.sample_rate = metrics["sample_rate"]
        existing.bpm = metrics["bpm"]
        existing.rms_energy = metrics["rms_energy"]
        existing.loudness_lufs = metrics["loudness_lufs"]
        existing.silence_percentage = metrics["silence_percentage"]
        existing.dynamic_range_db = metrics["dynamic_range_db"]
        existing.clipping_ratio = metrics["clipping_ratio"]
        existing.spectral_centroid = metrics["spectral_centroid"]
        existing.beat_positions_json = metrics["beat_positions"]
        existing.onset_positions_json = metrics["onset_positions"]
        existing.frequency_bands_json = metrics["frequency_bands"]
        existing.ai_atmosphere_summary = summary
        existing.validation_passed = validation_passed
        existing.validation_issues_json = issues
        existing.normalized_path = normalized_path
        existing.analyzer_backend = metrics["backend"]

        track.duration_seconds = metrics["duration_seconds"]
        db.flush()

        log_execution(
            db,
            "audio_analyzer",
            f"Analyzed '{track.title}' via {metrics['backend']}: {summary}",
            level="INFO" if validation_passed else "WARNING",
            workflow_run_id=track.workflow_run_id,
        )
        return existing

    def _extract_features(self, audio_path: Path) -> Dict[str, Any]:
        # Prefer librosa when installed (supports MP3/WAV/FLAC/OGG)
        try:
            import librosa  # type: ignore

            y, sr = librosa.load(str(audio_path), sr=None, mono=True)
            duration = float(librosa.get_duration(y=y, sr=sr))
            tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
            bpm = float(np.asarray(tempo).flat[0]) if np.size(tempo) else 0.0
            beat_times = [round(float(t), 2) for t in librosa.frames_to_time(beat_frames, sr=sr)[:120]]
            onset_frames = librosa.onset.onset_detect(y=y, sr=sr)
            onset_times = [round(float(t), 2) for t in librosa.frames_to_time(onset_frames, sr=sr)[:120]]
            centroid = float(np.mean(librosa.feature.spectral_centroid(y=y, sr=sr)))
            return self._finalize_metrics(y, int(sr), duration, bpm, beat_times, onset_times, centroid, "librosa")
        except ImportError:
            pass

        # Fallback: standard library WAV reader + numpy FFT analysis
        if audio_path.suffix.lower() != ".wav":
            raise RuntimeError("Install librosa and soundfile to analyze non-WAV audio formats.")

        with wave.open(str(audio_path), "rb") as wf:
            n_channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sr = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)

        if sampwidth == 2:
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif sampwidth == 1:
            arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        elif sampwidth == 4:
            arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes.")

        if n_channels > 1:
            arr = arr.reshape(-1, n_channels).mean(axis=1)
        duration = float(len(arr) / max(1, sr))

        # Simple envelope-based beat & spectral centroid estimation
        hop = max(256, sr // 20)
        frames = [arr[i : i + hop] for i in range(0, len(arr) - hop, hop)]
        energies = np.array([float(np.sqrt(np.mean(f * f))) for f in frames]) if frames else np.array([0.0])
        threshold = float(np.mean(energies) + 0.6 * np.std(energies))
        peaks = [round((i * hop) / sr, 2) for i in range(1, len(energies) - 1) if energies[i] > threshold and energies[i] >= energies[i - 1] and energies[i] >= energies[i + 1]]
        if len(peaks) >= 2:
            diffs = np.diff(peaks)
            med = float(np.median(diffs))
            bpm = round(60.0 / med, 1) if med > 0.2 else 95.0
        else:
            bpm = 0.0

        fft_mag = np.abs(np.fft.rfft(arr[: min(len(arr), sr * 10)]))
        freqs = np.fft.rfftfreq(min(len(arr), sr * 10), 1.0 / sr)
        centroid = float(np.sum(freqs * fft_mag) / (np.sum(fft_mag) + 1e-9))

        return self._finalize_metrics(arr, int(sr), duration, bpm, peaks[:120], peaks[:120], centroid, "numpy_wav")

    def _finalize_metrics(
        self,
        y: np.ndarray,
        sr: int,
        duration: float,
        bpm: float,
        beat_times: List[float],
        onset_times: List[float],
        centroid: float,
        backend: str,
    ) -> Dict[str, Any]:
        if len(y) == 0:
            raise ValueError("Decoded audio contains zero samples.")

        abs_y = np.abs(y)
        rms = float(np.sqrt(np.mean(y * y)))
        peak = float(np.max(abs_y))
        loudness_lufs = round(20.0 * math.log10(max(rms, 1e-6)) - 0.691, 2)
        dynamic_range_db = round(20.0 * math.log10(max(peak, 1e-6) / max(rms, 1e-6)), 2)
        clipping_ratio = float(np.mean(abs_y >= 0.995))

        frame_len = max(256, sr // 10)
        n_win = max(1, len(y) // frame_len)
        win_rms = np.array([float(np.sqrt(np.mean(y[i * frame_len : (i + 1) * frame_len] ** 2))) for i in range(n_win)])
        silence_pct = round(float(np.mean(win_rms < 0.005)) * 100.0, 2)

        # Frequency band energy distribution
        sample_chunk = y[: min(len(y), sr * 10)]
        fft_pow = np.abs(np.fft.rfft(sample_chunk)) ** 2
        freqs = np.fft.rfftfreq(len(sample_chunk), 1.0 / sr)
        total_pow = float(np.sum(fft_pow)) + 1e-12
        bands = {
            "sub_bass": round(float(np.sum(fft_pow[(freqs >= 20) & (freqs < 80)]) / total_pow), 3),
            "bass": round(float(np.sum(fft_pow[(freqs >= 80) & (freqs < 250)]) / total_pow), 3),
            "midrange": round(float(np.sum(fft_pow[(freqs >= 250) & (freqs < 2000)]) / total_pow), 3),
            "presence": round(float(np.sum(fft_pow[(freqs >= 2000) & (freqs < 6000)]) / total_pow), 3),
            "brilliance": round(float(np.sum(fft_pow[freqs >= 6000]) / total_pow), 3),
        }

        return {
            "duration_seconds": round(duration, 2),
            "sample_rate": sr,
            "bpm": round(bpm, 1),
            "rms_energy": round(rms, 5),
            "loudness_lufs": loudness_lufs,
            "silence_percentage": silence_pct,
            "dynamic_range_db": dynamic_range_db,
            "clipping_ratio": round(clipping_ratio, 5),
            "spectral_centroid": round(centroid, 1),
            "beat_positions": beat_times,
            "onset_positions": onset_times,
            "frequency_bands": bands,
            "backend": backend,
        }
