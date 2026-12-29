from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.logging_utils import log_execution
from app.models.entities import MusicTrack, VideoAsset, YouTubeAnalytics, YouTubeUpload
from app.providers.gemini import GeminiProvider
from app.providers.youtube import YouTubeProvider


class AnalyticsService:
    """Collects genuine YouTube statistics and builds self-improving strategy insights."""

    def __init__(
        self,
        youtube: Optional[YouTubeProvider] = None,
        gemini: Optional[GeminiProvider] = None,
    ) -> None:
        self.youtube = youtube or YouTubeProvider()
        self.gemini = gemini or GeminiProvider()

    def collect_latest(self, db: Session, *, workflow_run_id: Optional[int] = None) -> Dict[str, Any]:
        uploads = (
            db.query(YouTubeUpload)
            .filter(YouTubeUpload.youtube_video_id.isnot(None))
            .all()
        )
        if not uploads:
            return {"collected": 0, "message": "No uploaded YouTube videos yet."}

        id_map = {u.youtube_video_id: u for u in uploads if u.youtube_video_id}
        try:
            items = self.youtube.fetch_video_statistics(db, list(id_map.keys()))
        except Exception as exc:
            log_execution(db, "analytics", f"Analytics fetch skipped: {exc}", level="WARNING", workflow_run_id=workflow_run_id)
            return {"collected": 0, "message": str(exc)}

        collected = 0
        for item in items:
            vid = item.get("id")
            upload = id_map.get(vid)
            if not upload:
                continue
            stats = item.get("statistics", {})
            genre = ""
            if upload.video_id_fk:
                video = db.get(VideoAsset, upload.video_id_fk)
                if video and video.track_id:
                    track = db.get(MusicTrack, video.track_id)
                    if track:
                        genre = track.genre
            snap = YouTubeAnalytics(
                upload_id=upload.id,
                youtube_video_id=vid,
                genre=genre or "Unknown",
                title=upload.title,
                views=int(stats.get("viewCount", 0) or 0),
                likes=int(stats.get("likeCount", 0) or 0),
                comments=int(stats.get("commentCount", 0) or 0),
            )
            db.add(snap)
            collected += 1
        db.flush()
        log_execution(db, "analytics", f"Collected live statistics for {collected} video(s).", workflow_run_id=workflow_run_id)
        return {"collected": collected, "message": f"Updated {collected} video(s)."}

    def get_dashboard_summary(self, db: Session, *, include_ai_insights: bool = False) -> Dict[str, Any]:
        # Latest snapshot per video
        rows = db.query(YouTubeAnalytics).order_by(YouTubeAnalytics.collected_at.desc()).all()
        latest_by_vid: Dict[str, YouTubeAnalytics] = {}
        for r in rows:
            if r.youtube_video_id not in latest_by_vid:
                latest_by_vid[r.youtube_video_id] = r

        snapshots = list(latest_by_vid.values())
        total_views = sum(s.views for s in snapshots)
        total_likes = sum(s.likes for s in snapshots)
        total_comments = sum(s.comments for s in snapshots)
        total_watch = round(sum(s.watch_time_minutes for s in snapshots), 1)
        total_subs = sum(s.subscribers_gained for s in snapshots)

        genre_buckets: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"genre": "", "videos": 0, "views": 0, "likes": 0})
        for s in snapshots:
            b = genre_buckets[s.genre]
            b["genre"] = s.genre
            b["videos"] += 1
            b["views"] += s.views
            b["likes"] += s.likes

        top_genres = sorted(genre_buckets.values(), key=lambda g: g["views"], reverse=True)
        top_titles = sorted(
            [
                {
                    "youtube_video_id": s.youtube_video_id,
                    "title": s.title,
                    "genre": s.genre,
                    "views": s.views,
                    "likes": s.likes,
                    "comments": s.comments,
                    "collected_at": s.collected_at.isoformat(),
                }
                for s in snapshots
            ],
            key=lambda x: x["views"],
            reverse=True,
        )

        insights_dict = None
        if include_ai_insights or snapshots:
            insights, model = self.gemini.analyze_performance(db, top_titles)
            insights_dict = {**insights.model_dump(), "model": model}

        return {
            "total_views": total_views,
            "total_watch_time_minutes": total_watch,
            "total_likes": total_likes,
            "total_comments": total_comments,
            "subscribers_gained": total_subs,
            "videos_tracked": len(snapshots),
            "best_genres": top_genres,
            "top_videos": top_titles[:15],
            "ai_insights": insights_dict,
            "data_source": "youtube_analytics_live" if snapshots else "no_live_videos_yet",
        }
