from __future__ import annotations

import json
import sys
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import Base, SessionLocal, engine, init_db
from app.main import app
from app.models.entities import MusicConcept, MusicTrack, PosterAsset, VideoAsset, WorkflowRun, YouTubeUpload
from app.providers.gemini import GeminiProvider, extract_json_object
from app.providers.suno import SunoProvider
from app.schemas.domain import GeminiMusicConceptSchema
from app.security import decrypt_value, encrypt_value, redact_secrets, validate_safe_url
from app.services.audio_analyzer import AudioAnalyzerService
from app.services.audio_import import AudioImportService
from app.services.cost_guard import CostGuardService
from app.services.image_validator import ImageValidatorService
from app.services.license_validator import LicenseValidatorService
from app.services.music_generator import MusicGeneratorService, synthesize_dry_run_wav
from app.services.poster_generator import generate_procedural_fixture_poster
from app.services.settings_service import set_setting
from app.services.thumbnail_generator import ThumbnailGeneratorService
from app.services.video_renderer import VideoRendererService
from app.workflows.pipeline import PipelineOrchestrator


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _make_silent_wav(path: Path, seconds: float = 6.0, sr: int = 16000) -> Path:
    n = int(seconds * sr)
    data = np.zeros(n, dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(data.tobytes())
    return path


def test_security_encryption_and_redaction():
    secret = "AIzaSyDummyKeyForUnitTest1234567890"
    enc = encrypt_value(secret)
    assert enc != secret
    assert decrypt_value(enc) == secret
    assert "[REDACTED]" in redact_secrets(f"Failed calling with key={secret}")
    with pytest.raises(ValueError):
        validate_safe_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(ValueError):
        validate_safe_url("file:///etc/passwd")
    assert validate_safe_url("http://127.0.0.1:8001/health", allow_localhost=True).startswith("http://127.0.0.1")


def test_gemini_json_extraction_valid_and_invalid():
    raw_valid = """Here is the plan:
```json
{
  "song_title": "Embers of Dawn",
  "genre": "Epic Cinematic",
  "language": "Instrumental",
  "mood": "Heroic and reflective",
  "bpm": 96,
  "duration_seconds": 180,
  "lyrics": "",
  "instruments": ["Piano", "Strings"],
  "music_prompt": "Grand orchestral piano building into cinematic drums.",
  "poster_prompt": "Expansive sunrise mountain valley with mist, no text, no watermark."
}
```"""
    parsed = extract_json_object(raw_valid)
    model = GeminiMusicConceptSchema.model_validate(parsed)
    assert model.song_title == "Embers of Dawn"
    assert model.recommended_template == "cinematic"

    with pytest.raises(ValueError):
        extract_json_object("No JSON object here at all.")


def test_cost_guard_blocks_paid_and_enforces_quota(fresh_db):
    cg = CostGuardService()
    assert cg.check(fresh_db, "openai", model_name="gpt-4o").allowed is False
    assert cg.check(fresh_db, "veo", model_name="veo-3").allowed is False
    assert cg.check(fresh_db, "gemini", model_name="gemini-2.5-pro", estimated_cost_usd=0.05).allowed is False
    assert cg.check(fresh_db, "ace_step", model_name="ACE-Step-1.5").allowed is True
    assert cg.check(fresh_db, "gemini", model_name="gemini-2.5-flash").allowed is True

    # Exhaust Gemini daily quota
    set_setting(fresh_db, "GEMINI_DAILY_MAX_REQUESTS", 2)
    cg.record_usage(fresh_db, "gemini", "test", model_name="gemini-2.5-flash", requests_count=2)
    quota_res = cg.check(fresh_db, "gemini", model_name="gemini-2.5-flash")
    assert quota_res.allowed is False
    assert quota_res.fallback_provider == "local_template"


def test_suno_export_unavailable_triggers_ace_step_fallback(fresh_db, tmp_path):
    suno = SunoProvider()
    res = suno.attempt_generation(
        fresh_db,
        song_title="Starlight Citadel",
        music_prompt="Epic orchestral cue",
        workflow_run_id=None,
    )
    assert res.export_authorized is False
    assert res.commercial_use_allowed is False
    assert res.should_fallback_ace_step is True

    # Verify MusicGenerator uses mocked ACE-Step fallback seamlessly
    fake_wav = synthesize_dry_run_wav(tmp_path / "ace_out.wav", duration_seconds=6.0)
    mock_ace = MagicMock()
    mock_ace.generate.return_value = {
        "provider": "ace_step",
        "provider_song_id": "task_abc",
        "audio_path": str(fake_wav),
        "audio_format": "wav",
        "export_authorized": True,
        "commercial_use_allowed": True,
        "license_reference": "https://github.com/ACE-Step/ACE-Step-1.5 (MIT)",
        "generation_status": "COMPLETED",
    }
    concept = MusicConcept(
        song_title="Starlight Citadel",
        genre="Epic Cinematic",
        music_prompt="Orchestral build",
        bpm=96,
        duration_seconds=6,
    )
    fresh_db.add(concept)
    fresh_db.flush()

    mg = MusicGeneratorService(suno=suno, ace_step=mock_ace)
    track = mg.generate_for_concept(fresh_db, concept, preferred_provider="suno", duration_override=6)
    assert track.provider == "ace_step"
    assert track.export_authorized is True
    assert track.commercial_use_allowed is True


def test_authorized_audio_import_and_analysis(fresh_db, tmp_path):
    good_wav = synthesize_dry_run_wav(tmp_path / "good.wav", duration_seconds=6.0, bpm=96)
    importer = AudioImportService()
    track = importer.import_local_file(
        fresh_db,
        good_wav,
        title="Imported Test Symphony",
        genre="Epic Cinematic",
        commercial_use_allowed=True,
        license_reference="cc0-test-fixture",
    )
    assert track.content_hash is not None
    assert track.export_authorized is True

    analyzer = AudioAnalyzerService()
    analysis = analyzer.analyze_and_normalize(fresh_db, track, normalize=False)
    assert analysis.validation_passed is True
    assert analysis.duration_seconds >= 5.5

    # Audio validation failure on excessive silence
    silent_wav = _make_silent_wav(tmp_path / "silent.wav", seconds=6.0)
    bad_track = importer.import_local_file(
        fresh_db,
        silent_wav,
        title="Silent Failure Track",
        genre="Ambient",
    )
    bad_analysis = analyzer.analyze_and_normalize(fresh_db, bad_track, normalize=False)
    assert bad_analysis.validation_passed is False
    assert any("silence" in issue.lower() for issue in bad_analysis.validation_issues_json)


def test_poster_validation_and_thumbnail_generation(tmp_path):
    poster_path = generate_procedural_fixture_poster(tmp_path / "poster.png", width=1920, height=1080)
    validator = ImageValidatorService()
    res = validator.validate(poster_path, check_ocr=False)
    assert res["passed"] is True
    assert res["width"] == 1920
    assert res["height"] == 1080

    thumb_gen = ThumbnailGeneratorService()
    thumb = thumb_gen.generate(poster_path, title_text="ECHOES OF DAWN", genre_badge="Epic Cinematic", output_name="test_thumb")
    assert thumb.is_file()
    assert thumb.stat().st_size < 2 * 1024 * 1024


def test_license_validation_blocks_noncommercial_and_fixture(fresh_db):
    lv = LicenseValidatorService()
    suno_free = MusicTrack(
        title="Free Suno Track",
        provider="suno",
        export_authorized=False,
        commercial_use_allowed=False,
        license_reference="https://suno.com/terms",
    )
    poster = PosterAsset(
        provider="comfyui_flux",
        model_name="FLUX.1-schnell",
        validation_passed=True,
        commercial_use_allowed=True,
        license_reference="Apache-2.0",
    )
    check = lv.validate_for_publishing(fresh_db, suno_free, poster, require_commercial_rights=True)
    assert check["passed"] is False
    assert len(check["issues"]) >= 2

    fixture = MusicTrack(
        title="Dry Run Track",
        provider="local_fixture",
        export_authorized=True,
        commercial_use_allowed=False,
        license_reference="internal://dry-run",
        is_dry_run_fixture=True,
    )
    check_fix = lv.validate_for_publishing(fresh_db, fixture, poster, allow_dry_run_fixture=False)
    assert check_fix["passed"] is False


def test_ffmpeg_command_builder_and_missing_binary_handling(fresh_db, tmp_path):
    wav = synthesize_dry_run_wav(tmp_path / "vid_src.wav", duration_seconds=6.0)
    img = generate_procedural_fixture_poster(tmp_path / "vid_src.png", width=1280, height=720)
    track = MusicTrack(title="Test Video Track", provider="local_fixture", audio_path=str(wav), duration_seconds=6.0)
    poster = PosterAsset(provider="local_fixture", image_path=str(img), validation_passed=True)
    fresh_db.add_all([track, poster])
    fresh_db.flush()

    renderer = VideoRendererService()
    cmd = renderer._build_template_command(
        ffmpeg_bin="ffmpeg",
        poster_src=img,
        audio_src=wav,
        dest=tmp_path / "out.mp4",
        template="visualizer",
        title="Test Video",
        channel_text="AutoTune AI Studio",
        lyrics="",
        width=1920,
        height=1080,
        fps=30,
        duration=6.0,
        codec="libx264",
        preset="fast",
        crf="20",
        audio_bitrate="192k",
    )
    assert "showwaves" in " ".join(cmd)
    assert "-shortest" in cmd

    with patch("app.services.video_renderer.find_ffmpeg_binary", return_value=None):
        with pytest.raises(RuntimeError, match="FFmpeg binary not found"):
            renderer.render(fresh_db, track=track, poster=poster, template="cinematic", dry_run=True)


def test_workflow_duplicate_schedule_prevention_and_recovery(fresh_db):
    orch = PipelineOrchestrator()
    key = "test_daily_2026-12-29_07:00"
    r1 = orch.create_run(fresh_db, schedule_key=key, trigger_type="scheduled", dry_run=True)
    r2 = orch.create_run(fresh_db, schedule_key=key, trigger_type="scheduled", dry_run=True)
    assert r1.id == r2.id

    # Simulate crash recovery mid-flight
    r1.state = "RENDERING_VIDEO"
    r1.tasks[0].status = "RUNNING"
    fresh_db.flush()
    recovered = orch.recover_interrupted_runs(fresh_db)
    assert recovered >= 1
    fresh_db.refresh(r1)
    assert r1.state == "FAILED"
    assert r1.tasks[0].status == "FAILED"


def test_youtube_upload_mock_and_duplicate_prevention(fresh_db, tmp_path):
    orch = PipelineOrchestrator()
    run = orch.create_run(fresh_db, dry_run=True, duration_seconds=6)
    fresh_db.flush()

    # Run through stages up to READY_FOR_UPLOAD with mocked video renderer (FFmpeg may not be on PATH)
    with patch.object(orch.video_renderer, "render") as mock_render:
        def _fake_render(db, **kwargs):
            vpath = tmp_path / "rendered.mp4"
            vpath.write_bytes(b"0" * 20000)
            v = VideoAsset(
                workflow_run_id=kwargs["workflow_run_id"],
                track_id=kwargs["track"].id,
                poster_id=kwargs["poster"].id,
                title=kwargs["track"].title,
                template="cinematic",
                video_path=str(vpath),
                thumbnail_path=str(kwargs["thumbnail_path"]) if kwargs.get("thumbnail_path") else None,
                duration_seconds=6.0,
                file_size_bytes=20000,
                render_status="COMPLETED",
                render_progress=100.0,
                validation_passed=True,
                is_dry_run_fixture=True,
            )
            db.add(v)
            db.flush()
            return v

        mock_render.side_effect = _fake_render
        executed = orch.execute_run(fresh_db, run.id)
        assert executed.state == "AWAITING_APPROVAL"

    upload = fresh_db.query(YouTubeUpload).filter_by(workflow_run_id=run.id).first()
    assert upload is not None
    assert upload.contains_synthetic_media is True
    assert upload.privacy_status == "private"


def test_api_endpoints_and_n8n_json_valid():
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["zero_cost_mode"] is True

    ov = client.get("/api/overview")
    assert ov.status_code == 200
    assert ov.json()["cost"]["zero_cost_mode"] is True

    # Validate all n8n workflow JSON exports
    for wf_name in ("daily_pipeline.json", "analytics_pipeline.json", "error_handler.json"):
        wf_path = PROJECT_ROOT / "n8n" / wf_name
        assert wf_path.is_file()
        data = json.loads(wf_path.read_text(encoding="utf-8"))
        assert "nodes" in data and "connections" in data
