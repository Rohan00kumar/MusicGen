from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.config import get_settings
from app.logging_utils import log_execution
from app.models.entities import (
    AudioAnalysis,
    MusicConcept,
    MusicTrack,
    PosterAsset,
    VideoAsset,
    WorkflowRun,
    WorkflowTask,
    YouTubeUpload,
    utcnow,
)
from app.providers.gemini import GeminiProvider
from app.providers.youtube import YouTubeNotConfiguredError, YouTubeProvider
from app.services.analytics_service import AnalyticsService
from app.services.audio_analyzer import AudioAnalyzerService
from app.services.license_validator import LicenseValidatorService
from app.services.music_generator import MusicGeneratorService
from app.services.notification_service import NotificationService
from app.services.poster_generator import PosterGeneratorService
from app.services.seo_generator import SEOGeneratorService
from app.services.settings_service import get_bool_setting, get_int_setting, get_setting
from app.services.thumbnail_generator import ThumbnailGeneratorService
from app.services.trend_research import TrendResearchService
from app.services.video_renderer import VideoRendererService

PIPELINE_STAGES: List[str] = [
    "RESEARCHING",
    "PLANNING",
    "GENERATING_MUSIC",
    "ANALYZING_AUDIO",
    "GENERATING_POSTER",
    "RENDERING_VIDEO",
    "VALIDATING",
    "READY_FOR_UPLOAD",
    "UPLOADING",
]


class PipelineOrchestrator:
    """Persistent, resumable, dependency-driven daily music publishing pipeline."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self.gemini = GeminiProvider()
        self.trends = TrendResearchService()
        self.music_gen = MusicGeneratorService()
        self.analyzer = AudioAnalyzerService()
        self.poster_gen = PosterGeneratorService()
        self.thumb_gen = ThumbnailGeneratorService()
        self.video_renderer = VideoRendererService()
        self.seo_gen = SEOGeneratorService()
        self.license_validator = LicenseValidatorService()
        self.youtube = YouTubeProvider()
        self.analytics = AnalyticsService()
        self.notifier = NotificationService()

    def create_run(
        self,
        db: Session,
        *,
        niche: Optional[str] = None,
        trigger_type: str = "manual",
        dry_run: bool = False,
        schedule_key: Optional[str] = None,
        music_provider: Optional[str] = None,
        video_template: Optional[str] = None,
        duration_seconds: Optional[int] = None,
    ) -> WorkflowRun:
        # Prevent duplicate scheduled executions
        if schedule_key:
            existing = db.query(WorkflowRun).filter(WorkflowRun.schedule_key == schedule_key).first()
            if existing:
                log_execution(
                    db,
                    "pipeline",
                    f"Prevented duplicate scheduled run for key '{schedule_key}' (existing run #{existing.id}).",
                    workflow_run_id=existing.id,
                )
                return existing

        chosen_niche = niche or get_setting(db, "PRIMARY_NICHE", "Epic cinematic music")
        run = WorkflowRun(
            run_uid=f"run_{uuid.uuid4().hex[:12]}",
            schedule_key=schedule_key,
            trigger_type=trigger_type,
            niche=chosen_niche,
            state="PENDING",
            dry_run=dry_run,
            metadata_json={
                "music_provider": music_provider,
                "video_template": video_template,
                "duration_seconds": duration_seconds,
            },
        )
        db.add(run)
        db.flush()

        for idx, stage in enumerate(PIPELINE_STAGES):
            db.add(
                WorkflowTask(
                    workflow_run_id=run.id,
                    stage_name=stage,
                    sequence_order=idx,
                    status="PENDING",
                )
            )
        db.flush()
        log_execution(
            db,
            "pipeline",
            f"Created workflow run {run.run_uid} (trigger={trigger_type}, niche={chosen_niche}, dry_run={dry_run}).",
            workflow_run_id=run.id,
        )
        return run

    def recover_interrupted_runs(self, db: Session) -> int:
        """Mark mid-flight runs interrupted by crash/restart as FAILED so they can resume cleanly."""
        active_states = {"RESEARCHING", "PLANNING", "GENERATING_MUSIC", "ANALYZING_AUDIO", "GENERATING_POSTER", "RENDERING_VIDEO", "VALIDATING", "UPLOADING"}
        stuck = db.query(WorkflowRun).filter(WorkflowRun.state.in_(list(active_states))).all()
        for run in stuck:
            run.error_message = "Interrupted by application restart. Use Resume/Retry to continue from last completed stage."
            run.state = "FAILED"
            for t in run.tasks:
                if t.status == "RUNNING":
                    t.status = "FAILED"
                    t.error_message = "Interrupted by application restart."
            log_execution(db, "recovery", f"Recovered interrupted run {run.run_uid} -> FAILED (resumable).", level="WARNING", workflow_run_id=run.id)
        db.flush()
        return len(stuck)

    def execute_run(self, db: Session, run_id: int) -> WorkflowRun:
        run = db.get(WorkflowRun, run_id)
        if run is None:
            raise ValueError(f"WorkflowRun #{run_id} not found.")
        if run.is_paused:
            log_execution(db, "pipeline", f"Run {run.run_uid} is paused; halting execution.", workflow_run_id=run.id)
            return run

        if not run.started_at:
            run.started_at = utcnow()
        run.error_message = None
        db.flush()

        if run.trigger_type == "scheduled":
            self.notifier.notify(
                db,
                "Daily Pipeline Started",
                f"Run `{run.run_uid}` started for niche **{run.niche}**.",
                workflow_run_id=run.id,
            )

        tasks_by_stage = {t.stage_name: t for t in sorted(run.tasks, key=lambda x: x.sequence_order)}
        meta = dict(run.metadata_json or {})

        for stage in PIPELINE_STAGES:
            db.refresh(run)
            if run.is_paused:
                log_execution(db, "pipeline", f"Run {run.run_uid} paused before stage {stage}.", workflow_run_id=run.id)
                return run

            task = tasks_by_stage.get(stage)
            if task is None:
                continue
            if task.status in ("COMPLETED", "SKIPPED"):
                continue

            run.state = stage
            run.current_stage = stage
            task.status = "RUNNING"
            task.attempts += 1
            task.started_at = utcnow()
            task.error_message = None
            db.commit()

            try:
                output, next_state = self._run_stage(db, run, stage, meta)
                task.output_json = output
                task.completed_at = utcnow()

                if next_state == "WAITING_FOR_AUDIO":
                    task.status = "WAITING_FOR_AUDIO"
                    run.state = "WAITING_FOR_AUDIO"
                    run.current_stage = stage
                    db.commit()
                    self.notifier.notify(
                        db,
                        "Action Needed: Audio Export Required",
                        f"Run `{run.run_uid}` is waiting for an authorized audio file in Music Library (or start local ACE-Step 1.5).",
                        severity="WARNING",
                        workflow_run_id=run.id,
                    )
                    return run

                task.status = "COMPLETED"
                if next_state in ("AWAITING_APPROVAL", "SCHEDULED", "PUBLISHED"):
                    run.state = next_state
                    run.completed_at = utcnow()
                db.commit()
            except Exception as exc:
                task.status = "FAILED"
                task.error_message = str(exc)[:1000]
                run.state = "FAILED"
                run.error_message = f"Stage {stage} failed: {exc}"[:1000]
                log_execution(db, "pipeline", run.error_message, level="ERROR", workflow_run_id=run.id, stage_name=stage)
                db.commit()
                self.notifier.notify(
                    db,
                    f"Pipeline Failed at {stage}",
                    f"Run `{run.run_uid}` encountered an error:\n{exc}",
                    severity="ERROR",
                    workflow_run_id=run.id,
                )
                return run

        if run.state not in ("AWAITING_APPROVAL", "SCHEDULED", "PUBLISHED", "WAITING_FOR_AUDIO"):
            run.state = "AWAITING_APPROVAL"
            run.completed_at = utcnow()
            db.commit()
        return run

    def _run_stage(
        self,
        db: Session,
        run: WorkflowRun,
        stage: str,
        meta: Dict[str, Any],
    ) -> tuple[Dict[str, Any], Optional[str]]:
        if stage == "RESEARCHING":
            res = self.trends.research(db, run.niche, workflow_run_id=run.id, dry_run=run.dry_run)
            return res, None

        if stage == "PLANNING":
            research_task = db.query(WorkflowTask).filter_by(workflow_run_id=run.id, stage_name="RESEARCHING").first()
            trend_summary = (research_task.output_json or {}).get("summary", "") if research_task else ""
            recent_titles = [c.song_title for c in db.query(MusicConcept).order_by(MusicConcept.created_at.desc()).limit(10).all()]
            analytics_summary = self.analytics.get_dashboard_summary(db)
            analytics_text = ""
            if analytics_summary["videos_tracked"] > 0:
                analytics_text = f"Top genres: {analytics_summary['best_genres'][:3]}"

            concept_schema, model_used, raw_json = self.gemini.plan_music_concept(
                db,
                niche=run.niche,
                trend_summary=trend_summary,
                analytics_insights=analytics_text,
                recent_titles=recent_titles,
                workflow_run_id=run.id,
                dry_run=run.dry_run,
            )
            concept = MusicConcept(
                workflow_run_id=run.id,
                song_title=concept_schema.song_title,
                genre=concept_schema.genre,
                language=concept_schema.language,
                mood=concept_schema.mood,
                bpm=concept_schema.bpm,
                duration_seconds=int(meta.get("duration_seconds") or concept_schema.duration_seconds),
                lyrics=concept_schema.lyrics,
                instruments_json=concept_schema.instruments,
                music_prompt=concept_schema.music_prompt,
                negative_music_prompt=concept_schema.negative_music_prompt,
                poster_prompt=concept_schema.poster_prompt,
                negative_poster_prompt=concept_schema.negative_poster_prompt,
                color_palette_json=concept_schema.color_palette,
                video_effects_json=concept_schema.video_effects,
                recommended_template=meta.get("video_template") or concept_schema.recommended_template,
                youtube_title=concept_schema.youtube_title,
                youtube_description=concept_schema.youtube_description,
                youtube_tags_json=concept_schema.youtube_tags,
                hashtags_json=concept_schema.hashtags,
                playlist_recommendation=concept_schema.playlist_recommendation,
                thumbnail_text=concept_schema.thumbnail_text,
                trend_context_json={"summary": trend_summary},
                raw_ai_response_json=raw_json,
                provider_model=model_used,
            )
            db.add(concept)
            db.flush()
            return {"concept_id": concept.id, "song_title": concept.song_title, "model": model_used}, None

        if stage == "GENERATING_MUSIC":
            concept = self._latest_concept(db, run.id)
            existing_track = (
                db.query(MusicTrack)
                .filter(MusicTrack.workflow_run_id == run.id, MusicTrack.audio_path.isnot(None), MusicTrack.export_authorized.is_(True))
                .order_by(MusicTrack.id.desc())
                .first()
            )
            if existing_track and Path(existing_track.audio_path or "").is_file():
                return {"track_id": existing_track.id, "provider": existing_track.provider, "reused": True}, None

            track = self.music_gen.generate_for_concept(
                db,
                concept,
                preferred_provider=meta.get("music_provider"),
                duration_override=meta.get("duration_seconds"),
                dry_run=run.dry_run,
                workflow_run_id=run.id,
            )
            if track.generation_status == "WAITING_FOR_AUDIO":
                return {"track_id": track.id, "provider": track.provider, "status": "WAITING_FOR_AUDIO"}, "WAITING_FOR_AUDIO"
            self.notifier.notify(
                db,
                "Music Generation Completed",
                f"Song: **{track.title}**\nProvider: `{track.provider}`\nPaid API cost: ₹0",
                workflow_run_id=run.id,
                send_telegram=not run.dry_run,
            )
            return {"track_id": track.id, "provider": track.provider, "audio_path": track.audio_path}, None

        if stage == "ANALYZING_AUDIO":
            track = self._latest_track(db, run.id)
            analysis = self.analyzer.analyze_and_normalize(db, track)
            if not analysis.validation_passed and get_bool_setting(db, "REQUIRE_QUALITY_VALIDATION", True):
                raise RuntimeError(f"Audio QA failed: {'; '.join(analysis.validation_issues_json)}")
            return {
                "analysis_id": analysis.id,
                "duration_seconds": analysis.duration_seconds,
                "bpm": analysis.bpm,
                "loudness_lufs": analysis.loudness_lufs,
                "validation_passed": analysis.validation_passed,
            }, None

        if stage == "GENERATING_POSTER":
            concept = self._latest_concept(db, run.id)
            track = self._latest_track(db, run.id)
            analysis = db.query(AudioAnalysis).filter_by(track_id=track.id).first()
            channel_name = get_setting(db, "CHANNEL_NAME", "AutoTune AI Studio")

            plan, _model = self.gemini.plan_poster(
                db,
                song_title=concept.song_title,
                genre=concept.genre,
                mood=concept.mood,
                bpm=int(analysis.bpm if analysis else concept.bpm),
                instruments=list(concept.instruments_json or []),
                lyrics=concept.lyrics,
                music_prompt=concept.music_prompt,
                audio_analysis={"summary": analysis.ai_atmosphere_summary if analysis else ""},
                channel_name=channel_name,
                workflow_run_id=run.id,
                dry_run=run.dry_run,
            )
            poster = self.poster_gen.generate_poster(
                db,
                song_title=concept.song_title,
                prompt=plan.poster_prompt,
                negative_prompt=plan.negative_poster_prompt,
                visual_style=plan.visual_style,
                palette=plan.color_palette,
                track=track,
                workflow_run_id=run.id,
                dry_run=run.dry_run,
            )
            thumb_path = self.thumb_gen.generate(
                Path(poster.image_path),
                title_text=plan.thumbnail_text or concept.thumbnail_text or concept.song_title,
                channel_name=channel_name,
                genre_badge=concept.genre,
                output_name=f"{'DRYRUN_' if run.dry_run else ''}{concept.song_title}",
            )
            poster.thumbnail_path = str(thumb_path)
            db.flush()
            return {
                "poster_id": poster.id,
                "image_path": poster.image_path,
                "thumbnail_path": str(thumb_path),
                "quality_score": poster.quality_score,
            }, None

        if stage == "RENDERING_VIDEO":
            concept = self._latest_concept(db, run.id)
            track = self._latest_track(db, run.id)
            poster = self._latest_poster(db, run.id)
            analysis = db.query(AudioAnalysis).filter_by(track_id=track.id).first()
            template = meta.get("video_template") or concept.recommended_template or get_setting(db, "VIDEO_TEMPLATE", "cinematic")
            width = get_int_setting(db, "VIDEO_WIDTH", 1920)
            height = get_int_setting(db, "VIDEO_HEIGHT", 1080)
            fps = get_int_setting(db, "VIDEO_FPS", 30)
            thumb_path = Path(poster.thumbnail_path) if poster.thumbnail_path else None

            video = self.video_renderer.render(
                db,
                track=track,
                poster=poster,
                template=template,
                width=width,
                height=height,
                fps=fps,
                thumbnail_path=thumb_path,
                lyrics=concept.lyrics,
                analysis=analysis,
                workflow_run_id=run.id,
                dry_run=run.dry_run,
            )
            return {
                "video_id": video.id,
                "video_path": video.video_path,
                "template": video.template,
                "duration_seconds": video.duration_seconds,
            }, None

        if stage == "VALIDATING":
            concept = self._latest_concept(db, run.id)
            track = self._latest_track(db, run.id)
            poster = self._latest_poster(db, run.id)
            video = self._latest_video(db, run.id)

            seo = self.seo_gen.generate(
                db,
                concept=concept,
                track=track,
                poster=poster,
                workflow_run_id=run.id,
                dry_run=run.dry_run,
            )
            rights_check = self.license_validator.validate_for_publishing(
                db,
                track,
                poster,
                require_commercial_rights=get_bool_setting(db, "REQUIRE_RIGHTS_VALIDATION", True),
                allow_dry_run_fixture=run.dry_run,
            )
            quality_ok = bool(video.validation_passed and poster.validation_passed)
            return {
                "seo": seo.model_dump(),
                "rights_check": rights_check,
                "quality_ok": quality_ok,
            }, None

        if stage == "READY_FOR_UPLOAD":
            track = self._latest_track(db, run.id)
            video = self._latest_video(db, run.id)
            val_task = db.query(WorkflowTask).filter_by(workflow_run_id=run.id, stage_name="VALIDATING").first()
            val_out = val_task.output_json if val_task else {}
            seo = val_out.get("seo", {})
            rights_ok = bool(val_out.get("rights_check", {}).get("passed", False))
            quality_ok = bool(val_out.get("quality_ok", False))

            # Duplicate upload prevention by audio hash
            if track.content_hash:
                dup = (
                    db.query(YouTubeUpload)
                    .filter(YouTubeUpload.audio_hash == track.content_hash, YouTubeUpload.youtube_video_id.isnot(None))
                    .first()
                )
                if dup:
                    log_execution(db, "pipeline", f"Duplicate upload prevented for hash {track.content_hash[:12]} (already uploaded as {dup.youtube_video_id}).", level="WARNING", workflow_run_id=run.id)
                    return {"duplicate_prevented": True, "existing_youtube_video_id": dup.youtube_video_id}, "AWAITING_APPROVAL"

            upload = YouTubeUpload(
                workflow_run_id=run.id,
                video_id_fk=video.id,
                audio_hash=track.content_hash,
                title=(seo.get("youtube_title") or video.title)[:100],
                description=seo.get("youtube_description", ""),
                tags_json=seo.get("youtube_tags", []),
                hashtags_json=seo.get("hashtags", []),
                category_id=self.settings.youtube_default_category_id,
                playlist_name=seo.get("playlist_recommendation", ""),
                thumbnail_path=video.thumbnail_path,
                thumbnail_text=seo.get("thumbnail_text", ""),
                contains_synthetic_media=True,
                made_for_kids=False,
                privacy_status="private",
                approval_status="DRY_RUN" if run.dry_run else "PENDING",
                rights_verified=rights_ok,
                quality_verified=quality_ok,
                upload_status="DRY_RUN_READY" if run.dry_run else "READY",
            )
            db.add(upload)
            db.flush()
            return {"upload_record_id": upload.id, "rights_verified": rights_ok, "quality_verified": quality_ok}, None

        if stage == "UPLOADING":
            upload = db.query(YouTubeUpload).filter_by(workflow_run_id=run.id).order_by(YouTubeUpload.id.desc()).first()
            video = self._latest_video(db, run.id)
            if not upload:
                return {"skipped": True, "reason": "No upload record created (possible duplicate prevented)."}, "AWAITING_APPROVAL"

            if run.dry_run:
                upload.upload_status = "DRY_RUN_SKIPPED"
                upload.approval_status = "DRY_RUN"
                self.notifier.notify(
                    db,
                    "Dry-Run Pipeline Completed",
                    f"Song: {video.title}\nTemplate: {video.template}\nDry-run skipped external YouTube upload.\nPaid API cost: ₹0",
                    workflow_run_id=run.id,
                    send_telegram=False,
                )
                return {"dry_run": True, "uploaded": False, "upload_record_id": upload.id}, "AWAITING_APPROVAL"

            # Respect rights & quality safety gates
            if get_bool_setting(db, "REQUIRE_RIGHTS_VALIDATION", True) and not upload.rights_verified:
                upload.upload_status = "BLOCKED_RIGHTS"
                upload.error_message = "Upload blocked: track/poster failed commercial rights verification."
                return {"uploaded": False, "reason": upload.error_message}, "AWAITING_APPROVAL"

            if not self.youtube.get_auth_status(db)["connected"]:
                upload.upload_status = "AWAITING_OAUTH"
                upload.error_message = "YouTube channel not connected yet. Authorize OAuth 2.0 in Publishing Studio."
                self.notifier.notify(
                    db,
                    "Video Ready — Connect YouTube",
                    f"Video **{upload.title}** is rendered and validated.\nAuthorize YouTube OAuth in Publishing Studio to upload.",
                    severity="WARNING",
                    workflow_run_id=run.id,
                )
                return {"uploaded": False, "reason": upload.error_message}, "AWAITING_APPROVAL"

            # Respect daily upload limit
            today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            uploads_today = (
                db.query(YouTubeUpload)
                .filter(YouTubeUpload.youtube_video_id.isnot(None), YouTubeUpload.created_at >= today_start)
                .count()
            )
            limit = get_int_setting(db, "DAILY_UPLOAD_LIMIT", 1)
            if uploads_today >= limit:
                upload.upload_status = "DEFERRED_LIMIT"
                upload.error_message = f"Daily upload limit reached ({uploads_today}/{limit})."
                return {"uploaded": False, "reason": upload.error_message}, "AWAITING_APPROVAL"

            auto_publish = get_bool_setting(db, "AUTO_PUBLISH", False)
            publish_at: Optional[datetime] = None
            if auto_publish:
                publish_at = self._compute_next_publish_time(db)

            res = self.youtube.upload_video(
                db,
                video_path=Path(video.video_path),
                title=upload.title,
                description=upload.description,
                tags=list(upload.tags_json or []),
                category_id=upload.category_id,
                privacy_status="private",
                contains_synthetic_media=True,
                made_for_kids=False,
                thumbnail_path=Path(upload.thumbnail_path) if upload.thumbnail_path else None,
                playlist_name=upload.playlist_name,
                scheduled_publish_at=publish_at,
                workflow_run_id=run.id,
            )
            upload.youtube_video_id = res["youtube_video_id"]
            upload.youtube_url = res["youtube_url"]
            upload.upload_status = "UPLOADED_PRIVATE"
            upload.upload_progress = 100.0
            if publish_at:
                upload.scheduled_publish_at = publish_at
                upload.approval_status = "AUTO_SCHEDULED"
                next_state = "SCHEDULED"
            else:
                upload.approval_status = "PENDING"
                next_state = "AWAITING_APPROVAL"

            self.notifier.notify(
                db,
                "Daily Music Pipeline Completed",
                f"Song: {video.title}\nYouTube ID: `{res['youtube_video_id']}`\nStatus: {next_state}\nPaid API cost: ₹0",
                workflow_run_id=run.id,
            )
            return res, next_state

        return {}, None

    def _compute_next_publish_time(self, db: Session) -> datetime:
        tz_name = get_setting(db, "TIMEZONE", "Asia/Kolkata")
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = ZoneInfo("Asia/Kolkata")
        hh_mm = get_setting(db, "DAILY_PUBLISH_TIME", "18:00")
        hour, minute = [int(x) for x in hh_mm.split(":")]
        now_local = datetime.now(tz)
        candidate = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= now_local + timedelta(minutes=5):
            candidate += timedelta(days=1)
        return candidate.astimezone(timezone.utc)

    def _latest_concept(self, db: Session, run_id: int) -> MusicConcept:
        obj = db.query(MusicConcept).filter_by(workflow_run_id=run_id).order_by(MusicConcept.id.desc()).first()
        if not obj:
            raise ValueError(f"No MusicConcept found for run #{run_id}.")
        return obj

    def _latest_track(self, db: Session, run_id: int) -> MusicTrack:
        obj = db.query(MusicTrack).filter_by(workflow_run_id=run_id).order_by(MusicTrack.id.desc()).first()
        if not obj:
            raise ValueError(f"No MusicTrack found for run #{run_id}.")
        return obj

    def _latest_poster(self, db: Session, run_id: int) -> PosterAsset:
        obj = db.query(PosterAsset).filter_by(workflow_run_id=run_id).order_by(PosterAsset.id.desc()).first()
        if not obj:
            raise ValueError(f"No PosterAsset found for run #{run_id}.")
        return obj

    def _latest_video(self, db: Session, run_id: int) -> VideoAsset:
        obj = db.query(VideoAsset).filter_by(workflow_run_id=run_id).order_by(VideoAsset.id.desc()).first()
        if not obj:
            raise ValueError(f"No VideoAsset found for run #{run_id}.")
        return obj

    def retry_stage(self, db: Session, run_id: int, stage_name: str) -> WorkflowRun:
        run = db.get(WorkflowRun, run_id)
        if not run:
            raise ValueError(f"WorkflowRun #{run_id} not found.")
        target = db.query(WorkflowTask).filter_by(workflow_run_id=run_id, stage_name=stage_name).first()
        if not target:
            raise ValueError(f"Stage '{stage_name}' not found in run #{run_id}.")
        target.status = "PENDING"
        target.error_message = None
        run.is_paused = False
        run.state = "PENDING"
        db.commit()
        return self.execute_run(db, run_id)

    def skip_stage(self, db: Session, run_id: int, stage_name: str, reason: str = "") -> WorkflowRun:
        run = db.get(WorkflowRun, run_id)
        if not run:
            raise ValueError(f"WorkflowRun #{run_id} not found.")
        target = db.query(WorkflowTask).filter_by(workflow_run_id=run_id, stage_name=stage_name).first()
        if not target:
            raise ValueError(f"Stage '{stage_name}' not found in run #{run_id}.")
        target.status = "SKIPPED"
        target.output_json = {"skipped": True, "reason": reason}
        target.completed_at = utcnow()
        log_execution(db, "pipeline", f"Stage '{stage_name}' manually skipped: {reason}", level="WARNING", workflow_run_id=run.id)
        db.commit()
        return run
