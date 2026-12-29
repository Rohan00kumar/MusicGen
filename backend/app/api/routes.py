from __future__ import annotations

import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import detect_hardware, get_settings
from app.database import db_session, get_db
from app.logging_utils import log_execution
from app.models.entities import (
    AudioAnalysis,
    ExecutionLog,
    LicenseRecord,
    MusicConcept,
    MusicTrack,
    Notification,
    PosterAsset,
    VideoAsset,
    WorkflowRun,
    WorkflowTask,
    YouTubeUpload,
)
from app.providers.ace_step import ACEStepProvider
from app.providers.comfyui import ComfyUIProvider
from app.providers.gemini import GeminiProvider
from app.providers.youtube import YouTubeNotConfiguredError, YouTubeProvider
from app.schemas.domain import (
    ApproveUploadRequest,
    RegenerateMusicRequest,
    RegeneratePosterRequest,
    RenderVideoRequest,
    RetryStageRequest,
    RunPipelineRequest,
    ScheduleUpdateRequest,
    SettingsUpdateRequest,
    SkipStageRequest,
    SunoManualImportRequest,
    SUPPORTED_NICHES,
)
from app.security import ensure_within_directory, sanitize_filename
from app.services.analytics_service import AnalyticsService
from app.services.audio_analyzer import AudioAnalyzerService
from app.services.audio_import import AudioImportService
from app.services.cost_guard import CostGuardService
from app.services.music_generator import MusicGeneratorService
from app.services.notification_service import NotificationService
from app.services.poster_generator import PosterGeneratorService
from app.services.settings_service import get_setting, list_settings_masked, set_setting
from app.services.thumbnail_generator import ThumbnailGeneratorService
from app.services.trend_research import TrendResearchService
from app.services.video_renderer import SUPPORTED_TEMPLATES, VideoRendererService
from app.workflows.pipeline import PIPELINE_STAGES, PipelineOrchestrator

router = APIRouter(prefix="/api")

cost_guard = CostGuardService()
orchestrator = PipelineOrchestrator()
ace_step_provider = ACEStepProvider(cost_guard)
comfyui_provider = ComfyUIProvider(cost_guard)
youtube_provider = YouTubeProvider(cost_guard)
analytics_service = AnalyticsService(youtube_provider)
trend_service = TrendResearchService(youtube_provider)
audio_import_service = AudioImportService()
audio_analyzer = AudioAnalyzerService()
music_generator = MusicGeneratorService()
poster_generator = PosterGeneratorService()
thumb_generator = ThumbnailGeneratorService()
video_renderer = VideoRendererService()
notifier = NotificationService()

_scheduler_ref = None


def set_scheduler(scheduler) -> None:
    global _scheduler_ref
    _scheduler_ref = scheduler


def _dir_size_mb(path: Path) -> float:
    if not path.is_dir():
        return 0.0
    total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return round(total / (1024 * 1024), 2)


def _execute_in_background(run_id: int) -> None:
    with db_session() as db:
        orchestrator.execute_run(db, run_id)


def _serialize_run(run: WorkflowRun) -> Dict[str, Any]:
    tasks = sorted(run.tasks, key=lambda t: t.sequence_order)
    return {
        "id": run.id,
        "run_uid": run.run_uid,
        "schedule_key": run.schedule_key,
        "trigger_type": run.trigger_type,
        "niche": run.niche,
        "state": run.state,
        "current_stage": run.current_stage,
        "is_paused": run.is_paused,
        "dry_run": run.dry_run,
        "estimated_cost_usd": run.estimated_cost_usd,
        "error_message": run.error_message,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "tasks": [
            {
                "id": t.id,
                "stage_name": t.stage_name,
                "sequence_order": t.sequence_order,
                "status": t.status,
                "attempts": t.attempts,
                "output": t.output_json,
                "error_message": t.error_message,
                "started_at": t.started_at.isoformat() if t.started_at else None,
                "completed_at": t.completed_at.isoformat() if t.completed_at else None,
            }
            for t in tasks
        ],
    }


def _media_url(path_str: Optional[str]) -> Optional[str]:
    if not path_str:
        return None
    settings = get_settings()
    try:
        p = Path(path_str).resolve()
        rel = p.relative_to(settings.outputs_path.resolve())
        return f"/api/media/{rel.as_posix()}"
    except Exception:
        return None


# ---------------- System / Overview ---------------- #

@router.get("/health")
def health(db: Session = Depends(get_db)):
    hw = detect_hardware()
    return {
        "status": "ok",
        "app": get_settings().app_name,
        "timezone": get_setting(db, "TIMEZONE", "Asia/Kolkata"),
        "zero_cost_mode": True,
        "hardware": hw,
        "services": {
            "ace_step": ace_step_provider.check_health(db),
            "comfyui": comfyui_provider.check_health(db),
            "gemini_configured": bool(get_setting(db, "GEMINI_API_KEY", "").strip()),
            "youtube_api_key_configured": bool(get_setting(db, "YOUTUBE_API_KEY", "").strip()),
            "youtube_oauth_configured": youtube_provider.is_oauth_configured(db),
        },
    }


@router.get("/overview")
def get_overview(db: Session = Depends(get_db)):
    settings = get_settings()
    total_songs = db.query(func.count(MusicTrack.id)).scalar() or 0
    total_posters = db.query(func.count(PosterAsset.id)).scalar() or 0
    total_videos = db.query(func.count(VideoAsset.id)).filter(VideoAsset.render_status == "COMPLETED").scalar() or 0
    total_uploads = db.query(func.count(YouTubeUpload.id)).filter(YouTubeUpload.youtube_video_id.isnot(None)).scalar() or 0
    pending_approvals = (
        db.query(func.count(YouTubeUpload.id))
        .filter(YouTubeUpload.approval_status == "PENDING", YouTubeUpload.upload_status.in_(["READY", "UPLOADED_PRIVATE", "AWAITING_OAUTH"]))
        .scalar()
        or 0
    )
    failed_jobs = db.query(func.count(WorkflowRun.id)).filter(WorkflowRun.state == "FAILED").scalar() or 0
    successful_jobs = (
        db.query(func.count(WorkflowRun.id))
        .filter(WorkflowRun.state.in_(["AWAITING_APPROVAL", "SCHEDULED", "PUBLISHED"]))
        .scalar()
        or 0
    )
    latest_run = db.query(WorkflowRun).order_by(WorkflowRun.id.desc()).first()
    recent_logs = db.query(ExecutionLog).order_by(ExecutionLog.id.desc()).limit(15).all()
    unread_notifs = db.query(func.count(Notification.id)).filter(Notification.channel == "dashboard", Notification.is_read.is_(False)).scalar() or 0

    sched_status = _scheduler_ref.get_status() if _scheduler_ref else {"enabled": False, "running": False, "next_run_at": None}

    return {
        "scheduler": sched_status,
        "latest_run": _serialize_run(latest_run) if latest_run else None,
        "stats": {
            "total_songs": int(total_songs),
            "total_posters": int(total_posters),
            "total_videos": int(total_videos),
            "total_uploads": int(total_uploads),
            "pending_approvals": int(pending_approvals),
            "successful_jobs": int(successful_jobs),
            "failed_jobs": int(failed_jobs),
            "unread_notifications": int(unread_notifs),
        },
        "storage_mb": {
            "music": _dir_size_mb(settings.music_dir),
            "posters": _dir_size_mb(settings.posters_dir),
            "videos": _dir_size_mb(settings.videos_dir),
            "thumbnails": _dir_size_mb(settings.thumbnails_dir),
            "total": _dir_size_mb(settings.outputs_path),
        },
        "cost": cost_guard.get_summary(db),
        "hardware": detect_hardware(),
        "recent_activity": [
            {
                "id": l.id,
                "level": l.level,
                "module": l.module,
                "stage_name": l.stage_name,
                "message": l.message,
                "created_at": l.created_at.isoformat(),
            }
            for l in recent_logs
        ],
        "supported_niches": SUPPORTED_NICHES,
        "supported_templates": list(SUPPORTED_TEMPLATES),
        "pipeline_stages": PIPELINE_STAGES,
    }


@router.get("/media/{rel_path:path}")
def serve_media(rel_path: str):
    settings = get_settings()
    try:
        target = ensure_within_directory(settings.outputs_path / rel_path, settings.outputs_path)
    except ValueError:
        raise HTTPException(status_code=403, detail="Invalid media path")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Media file not found")
    return FileResponse(target)


# ---------------- Workflows ---------------- #

@router.get("/workflows")
def list_workflows(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    runs = db.query(WorkflowRun).order_by(WorkflowRun.id.desc()).limit(limit).all()
    return {"runs": [_serialize_run(r) for r in runs]}


@router.get("/workflows/{run_id}")
def get_workflow(run_id: int, db: Session = Depends(get_db)):
    run = db.get(WorkflowRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return _serialize_run(run)


@router.post("/workflows/run")
def run_workflow(req: RunPipelineRequest, run_async: bool = Query(True), db: Session = Depends(get_db)):
    run = orchestrator.create_run(
        db,
        niche=req.niche,
        trigger_type=req.trigger_type,
        dry_run=req.dry_run,
        schedule_key=req.schedule_key,
        music_provider=req.music_provider,
        video_template=req.video_template,
        duration_seconds=req.duration_seconds,
    )
    db.commit()
    if run_async and run.state == "PENDING":
        thread = threading.Thread(target=_execute_in_background, args=(run.id,), daemon=True)
        thread.start()
        return {"started": True, "async": True, "run": _serialize_run(run)}
    if run.state == "PENDING":
        executed = orchestrator.execute_run(db, run.id)
        return {"started": True, "async": False, "run": _serialize_run(executed)}
    return {"started": False, "duplicate": True, "run": _serialize_run(run)}


@router.post("/workflows/{run_id}/pause")
def pause_workflow(run_id: int, db: Session = Depends(get_db)):
    run = db.get(WorkflowRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    run.is_paused = True
    log_execution(db, "pipeline", f"Paused run {run.run_uid}.", workflow_run_id=run.id)
    db.commit()
    return _serialize_run(run)


@router.post("/workflows/{run_id}/resume")
def resume_workflow(run_id: int, run_async: bool = Query(True), db: Session = Depends(get_db)):
    run = db.get(WorkflowRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    run.is_paused = False
    db.commit()
    if run_async:
        threading.Thread(target=_execute_in_background, args=(run.id,), daemon=True).start()
        return {"resumed": True, "run": _serialize_run(run)}
    executed = orchestrator.execute_run(db, run.id)
    return {"resumed": True, "run": _serialize_run(executed)}


@router.post("/workflows/{run_id}/stop")
def stop_workflow(run_id: int, db: Session = Depends(get_db)):
    run = db.get(WorkflowRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    run.is_paused = True
    run.state = "FAILED"
    run.error_message = "Stopped by user."
    log_execution(db, "pipeline", f"Stopped run {run.run_uid}.", level="WARNING", workflow_run_id=run.id)
    db.commit()
    return _serialize_run(run)


@router.post("/workflows/{run_id}/retry")
def retry_workflow_stage(run_id: int, req: RetryStageRequest, db: Session = Depends(get_db)):
    try:
        updated = orchestrator.retry_stage(db, run_id, req.stage_name)
        return _serialize_run(updated)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/workflows/{run_id}/skip")
def skip_workflow_stage(run_id: int, req: SkipStageRequest, db: Session = Depends(get_db)):
    try:
        updated = orchestrator.skip_stage(db, run_id, req.stage_name, req.reason)
        return _serialize_run(updated)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/scheduler")
def update_schedule(req: ScheduleUpdateRequest, db: Session = Depends(get_db)):
    set_setting(db, "SCHEDULER_ENABLED", req.scheduler_enabled)
    set_setting(db, "DAILY_RUN_TIME", req.daily_run_time)
    set_setting(db, "DAILY_PUBLISH_TIME", req.daily_publish_time)
    set_setting(db, "DAILY_ANALYTICS_TIME", req.daily_analytics_time)
    set_setting(db, "DAILY_GENERATION_LIMIT", req.daily_generation_limit)
    set_setting(db, "DAILY_UPLOAD_LIMIT", req.daily_upload_limit)
    set_setting(db, "PRIMARY_NICHE", req.primary_niche)
    set_setting(db, "TIMEZONE", req.timezone)
    db.commit()
    return _scheduler_ref.get_status() if _scheduler_ref else {"enabled": req.scheduler_enabled}


# ---------------- Trends ---------------- #

@router.get("/trends")
def get_trends(niche: Optional[str] = None, dry_run: bool = False, db: Session = Depends(get_db)):
    target = niche or get_setting(db, "PRIMARY_NICHE", "Epic cinematic music")
    return trend_service.research(db, target, dry_run=dry_run)


# ---------------- Music Library ---------------- #

@router.get("/music")
def list_music(db: Session = Depends(get_db)):
    tracks = db.query(MusicTrack).order_by(MusicTrack.id.desc()).all()
    items = []
    for t in tracks:
        a = db.query(AudioAnalysis).filter_by(track_id=t.id).first()
        items.append(
            {
                "id": t.id,
                "workflow_run_id": t.workflow_run_id,
                "concept_id": t.concept_id,
                "title": t.title,
                "genre": t.genre,
                "provider": t.provider,
                "share_url": t.share_url,
                "generation_prompt": t.generation_prompt,
                "lyrics": t.lyrics,
                "duration_seconds": t.duration_seconds,
                "audio_format": t.audio_format,
                "file_size_bytes": t.file_size_bytes,
                "audio_url": _media_url(t.audio_path),
                "normalized_audio_url": _media_url(t.normalized_audio_path),
                "export_authorized": t.export_authorized,
                "commercial_use_allowed": t.commercial_use_allowed,
                "license_reference": t.license_reference,
                "generation_status": t.generation_status,
                "is_dry_run_fixture": t.is_dry_run_fixture,
                "created_at": t.created_at.isoformat(),
                "analysis": (
                    {
                        "bpm": a.bpm,
                        "loudness_lufs": a.loudness_lufs,
                        "silence_percentage": a.silence_percentage,
                        "dynamic_range_db": a.dynamic_range_db,
                        "validation_passed": a.validation_passed,
                        "summary": a.ai_atmosphere_summary,
                        "frequency_bands": a.frequency_bands_json,
                        "analyzer_backend": a.analyzer_backend,
                    }
                    if a
                    else None
                ),
            }
        )
    return {"tracks": items}


@router.post("/music/import-file")
async def import_audio_file(
    file: UploadFile = File(...),
    title: str = Form(...),
    genre: str = Form("Epic Cinematic"),
    provider: str = Form("user_import"),
    share_url: str = Form(""),
    license_reference: str = Form("user-supplied-authorized"),
    export_authorized: bool = Form(True),
    commercial_use_allowed: bool = Form(False),
    workflow_run_id: Optional[int] = Form(None),
    existing_track_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    settings.ensure_directories()
    suffix = Path(file.filename or "audio.wav").suffix.lower() or ".wav"
    temp_path = settings.music_dir / f"upload_{sanitize_filename(title)}{suffix}"
    with open(temp_path, "wb") as out:
        shutil.copyfileobj(file.file, out)
    try:
        track = audio_import_service.import_local_file(
            db,
            temp_path,
            title=title,
            genre=genre,
            provider=provider,
            share_url=share_url,
            license_reference=license_reference,
            export_authorized=export_authorized,
            commercial_use_allowed=commercial_use_allowed,
            workflow_run_id=workflow_run_id,
            existing_track_id=existing_track_id,
        )
        try:
            audio_analyzer.analyze_and_normalize(db, track)
        except Exception:
            pass
        db.commit()
        return {"track_id": track.id, "audio_url": _media_url(track.audio_path), "status": track.generation_status}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/music/import-url")
def import_audio_url(req: SunoManualImportRequest, db: Session = Depends(get_db)):
    if not req.audio_url:
        raise HTTPException(status_code=400, detail="Provide an authorized direct audio URL.")
    try:
        track = audio_import_service.import_from_url(
            db,
            req.audio_url,
            title=req.title,
            genre=req.genre,
            provider="suno" if "suno" in (req.share_url or req.audio_url).lower() else "authorized_url",
            share_url=req.share_url,
            license_reference=req.license_reference,
            export_authorized=req.export_authorized,
            commercial_use_allowed=req.commercial_use_allowed,
            workflow_run_id=req.workflow_run_id,
            existing_track_id=req.track_id,
        )
        db.commit()
        return {"track_id": track.id, "audio_url": _media_url(track.audio_path)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/music/{track_id}/regenerate")
def regenerate_music(track_id: int, req: RegenerateMusicRequest, db: Session = Depends(get_db)):
    old = db.get(MusicTrack, track_id)
    if not old or not old.concept_id:
        raise HTTPException(status_code=404, detail="Track or linked concept not found")
    concept = db.get(MusicConcept, old.concept_id)
    if req.music_prompt:
        concept.music_prompt = req.music_prompt
    new_track = music_generator.generate_for_concept(
        db,
        concept,
        preferred_provider=req.provider,
        duration_override=req.duration_seconds,
        seed=req.seed,
        workflow_run_id=old.workflow_run_id,
    )
    db.commit()
    return {"track_id": new_track.id, "status": new_track.generation_status, "provider": new_track.provider}


# ---------------- Poster Studio ---------------- #

@router.get("/posters")
def list_posters(db: Session = Depends(get_db)):
    posters = db.query(PosterAsset).order_by(PosterAsset.id.desc()).all()
    return {
        "posters": [
            {
                "id": p.id,
                "workflow_run_id": p.workflow_run_id,
                "track_id": p.track_id,
                "provider": p.provider,
                "model_name": p.model_name,
                "prompt": p.prompt,
                "negative_prompt": p.negative_prompt,
                "visual_style": p.visual_style,
                "image_url": _media_url(p.image_path),
                "thumbnail_url": _media_url(p.thumbnail_path),
                "width": p.width,
                "height": p.height,
                "quality_score": p.quality_score,
                "validation_passed": p.validation_passed,
                "validation_issues": p.validation_issues_json,
                "commercial_use_allowed": p.commercial_use_allowed,
                "is_dry_run_fixture": p.is_dry_run_fixture,
                "is_selected": p.is_selected,
                "created_at": p.created_at.isoformat(),
            }
            for p in posters
        ]
    }


@router.post("/posters/generate")
def generate_poster(req: RegeneratePosterRequest, dry_run: bool = False, db: Session = Depends(get_db)):
    track = db.get(MusicTrack, req.track_id) if req.track_id else None
    title = track.title if track else "Original Artwork"
    prompt = req.prompt or f"Widescreen 16:9 original cinematic artwork inspired by {title}, dramatic volumetric lighting, no text, no watermark."
    neg = req.negative_prompt or "watermark, logo, signature, random text, blurry, low resolution"
    try:
        asset = poster_generator.generate_poster(
            db,
            song_title=title,
            prompt=prompt,
            negative_prompt=neg,
            visual_style=req.visual_style or "Epic Cinematic",
            track=track,
            workflow_run_id=req.workflow_run_id or (track.workflow_run_id if track else None),
            dry_run=dry_run,
        )
        thumb = thumb_generator.generate(
            Path(asset.image_path),
            title_text=req.thumbnail_text or title,
            channel_name=get_setting(db, "CHANNEL_NAME", "AutoTune AI Studio"),
            genre_badge=track.genre if track else "",
        )
        asset.thumbnail_path = str(thumb)
        db.commit()
        return {"poster_id": asset.id, "image_url": _media_url(asset.image_path), "thumbnail_url": _media_url(asset.thumbnail_path)}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc))


# ---------------- Video Studio ---------------- #

@router.get("/videos")
def list_videos(db: Session = Depends(get_db)):
    videos = db.query(VideoAsset).order_by(VideoAsset.id.desc()).all()
    return {
        "videos": [
            {
                "id": v.id,
                "workflow_run_id": v.workflow_run_id,
                "track_id": v.track_id,
                "poster_id": v.poster_id,
                "title": v.title,
                "template": v.template,
                "video_url": _media_url(v.video_path),
                "thumbnail_url": _media_url(v.thumbnail_path),
                "width": v.width,
                "height": v.height,
                "fps": v.fps,
                "duration_seconds": v.duration_seconds,
                "file_size_bytes": v.file_size_bytes,
                "codec_info": v.codec_info_json,
                "render_status": v.render_status,
                "render_progress": v.render_progress,
                "render_error": v.render_error,
                "validation_passed": v.validation_passed,
                "is_dry_run_fixture": v.is_dry_run_fixture,
                "created_at": v.created_at.isoformat(),
            }
            for v in videos
        ]
    }


@router.post("/videos/render")
def render_video(req: RenderVideoRequest, db: Session = Depends(get_db)):
    track = db.get(MusicTrack, req.track_id)
    poster = db.get(PosterAsset, req.poster_id)
    if not track or not poster:
        raise HTTPException(status_code=404, detail="Track or poster not found")
    try:
        video = video_renderer.render(
            db,
            track=track,
            poster=poster,
            template=req.template,
            width=req.width,
            height=req.height,
            fps=req.fps,
            include_watermark=req.include_watermark,
            thumbnail_path=Path(poster.thumbnail_path) if poster.thumbnail_path else None,
            workflow_run_id=track.workflow_run_id,
            dry_run=req.dry_run,
        )
        db.commit()
        return {"video_id": video.id, "video_url": _media_url(video.video_path), "status": video.render_status}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------- Publishing Studio & YouTube OAuth ---------------- #

@router.get("/youtube/status")
def youtube_status(db: Session = Depends(get_db)):
    return youtube_provider.get_auth_status(db)


@router.get("/youtube/oauth/start")
def youtube_oauth_start(db: Session = Depends(get_db)):
    try:
        url = youtube_provider.build_oauth_authorization_url(db)
        return {"authorization_url": url}
    except YouTubeNotConfiguredError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/youtube/oauth/callback")
def youtube_oauth_callback(code: str, db: Session = Depends(get_db)):
    try:
        youtube_provider.exchange_oauth_code(db, code)
        db.commit()
        return RedirectResponse(url="http://localhost:5173/publishing?connected=1")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/youtube/disconnect")
def youtube_disconnect(db: Session = Depends(get_db)):
    youtube_provider.disconnect(db)
    db.commit()
    return {"connected": False}


@router.get("/uploads")
def list_uploads(db: Session = Depends(get_db)):
    uploads = db.query(YouTubeUpload).order_by(YouTubeUpload.id.desc()).all()
    return {
        "uploads": [
            {
                "id": u.id,
                "workflow_run_id": u.workflow_run_id,
                "video_id_fk": u.video_id_fk,
                "youtube_video_id": u.youtube_video_id,
                "youtube_url": u.youtube_url,
                "title": u.title,
                "description": u.description,
                "tags": u.tags_json,
                "hashtags": u.hashtags_json,
                "playlist_name": u.playlist_name,
                "thumbnail_url": _media_url(u.thumbnail_path),
                "thumbnail_text": u.thumbnail_text,
                "contains_synthetic_media": u.contains_synthetic_media,
                "privacy_status": u.privacy_status,
                "approval_status": u.approval_status,
                "rights_verified": u.rights_verified,
                "quality_verified": u.quality_verified,
                "upload_status": u.upload_status,
                "upload_progress": u.upload_progress,
                "scheduled_publish_at": u.scheduled_publish_at.isoformat() if u.scheduled_publish_at else None,
                "published_at": u.published_at.isoformat() if u.published_at else None,
                "error_message": u.error_message,
                "created_at": u.created_at.isoformat(),
            }
            for u in uploads
        ]
    }


@router.post("/uploads/{upload_id}/approve")
def approve_upload(upload_id: int, req: ApproveUploadRequest, db: Session = Depends(get_db)):
    upload = db.get(YouTubeUpload, upload_id)
    if not upload:
        raise HTTPException(status_code=404, detail="Upload record not found")
    if not req.approved:
        upload.approval_status = "REJECTED"
        db.commit()
        return {"id": upload.id, "approval_status": upload.approval_status}
    if not upload.rights_verified or not upload.quality_verified:
        raise HTTPException(status_code=400, detail="Cannot approve upload until rights and quality checks pass.")

    upload.approval_status = "APPROVED"
    if req.scheduled_publish_at:
        upload.scheduled_publish_at = req.scheduled_publish_at
    if req.publish_now:
        upload.privacy_status = "public"
        upload.published_at = datetime.now(timezone.utc)
    log_execution(db, "publishing", f"Upload #{upload.id} '{upload.title}' marked {upload.approval_status}.", workflow_run_id=upload.workflow_run_id)
    db.commit()
    return {"id": upload.id, "approval_status": upload.approval_status, "privacy_status": upload.privacy_status}


# ---------------- Analytics, Licenses, CostGuard, Logs, Settings ---------------- #

@router.get("/analytics")
def get_analytics(insights: bool = Query(False), db: Session = Depends(get_db)):
    return analytics_service.get_dashboard_summary(db, include_ai_insights=insights)


@router.post("/analytics/collect")
def collect_analytics(db: Session = Depends(get_db)):
    res = analytics_service.collect_latest(db)
    db.commit()
    return res


@router.get("/licenses")
def list_licenses(db: Session = Depends(get_db)):
    rows = db.query(LicenseRecord).order_by(LicenseRecord.id.desc()).limit(100).all()
    return {
        "licenses": [
            {
                "id": r.id,
                "asset_type": r.asset_type,
                "asset_id": r.asset_id,
                "provider": r.provider,
                "license_name": r.license_name,
                "license_reference": r.license_reference,
                "export_authorized": r.export_authorized,
                "commercial_use_allowed": r.commercial_use_allowed,
                "ai_disclosure_required": r.ai_disclosure_required,
                "notes": r.notes,
                "verified_at": r.verified_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.get("/cost-guard")
def get_cost_guard(db: Session = Depends(get_db)):
    return cost_guard.get_summary(db)


@router.get("/logs")
def list_logs(limit: int = Query(100, ge=1, le=500), run_id: Optional[int] = None, db: Session = Depends(get_db)):
    q = db.query(ExecutionLog)
    if run_id is not None:
        q = q.filter(ExecutionLog.workflow_run_id == run_id)
    rows = q.order_by(ExecutionLog.id.desc()).limit(limit).all()
    return {
        "logs": [
            {
                "id": l.id,
                "workflow_run_id": l.workflow_run_id,
                "stage_name": l.stage_name,
                "level": l.level,
                "module": l.module,
                "message": l.message,
                "details": l.details_json,
                "created_at": l.created_at.isoformat(),
            }
            for l in rows
        ]
    }


@router.get("/notifications")
def list_notifications(db: Session = Depends(get_db)):
    rows = db.query(Notification).order_by(Notification.id.desc()).limit(50).all()
    return {
        "notifications": [
            {
                "id": n.id,
                "channel": n.channel,
                "severity": n.severity,
                "title": n.title,
                "message": n.message,
                "delivered": n.delivered,
                "is_read": n.is_read,
                "created_at": n.created_at.isoformat(),
            }
            for n in rows
        ]
    }


@router.post("/notifications/read-all")
def mark_notifications_read(db: Session = Depends(get_db)):
    db.query(Notification).filter(Notification.is_read.is_(False)).update({"is_read": True})
    db.commit()
    return {"ok": True}


@router.get("/settings")
def get_all_settings(db: Session = Depends(get_db)):
    return {"settings": list_settings_masked(db)}


@router.put("/settings")
def update_settings(req: SettingsUpdateRequest, db: Session = Depends(get_db)):
    for key, val in req.values.items():
        set_setting(db, key, val)
    log_execution(db, "settings", f"Updated {len(req.values)} setting(s): {', '.join(sorted(req.values.keys()))}.")
    db.commit()
    return {"settings": list_settings_masked(db)}
