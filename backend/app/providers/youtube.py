from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.config import get_settings
from app.logging_utils import log_execution
from app.services.cost_guard import CostGuardService
from app.services.settings_service import get_setting, set_setting

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]

OAUTH_TOKEN_SETTING_KEY = "YOUTUBE_OAUTH_TOKEN_JSON"


class YouTubeNotConfiguredError(RuntimeError):
    """Raised when YouTube API key or OAuth credentials are missing."""


class YouTubeProvider:
    """Official YouTube Data API v3 + YouTube Analytics API + OAuth 2.0 client."""

    def __init__(self, cost_guard: Optional[CostGuardService] = None) -> None:
        self.settings = get_settings()
        self.cost_guard = cost_guard or CostGuardService()

    def is_oauth_configured(self, db: Session) -> bool:
        cid = get_setting(db, "YOUTUBE_CLIENT_ID", "").strip()
        csec = get_setting(db, "YOUTUBE_CLIENT_SECRET", "").strip()
        return bool(cid and csec)

    def get_stored_credentials(self, db: Session):
        raw_token = get_setting(db, OAUTH_TOKEN_SETTING_KEY, "").strip()
        if not raw_token:
            return None
        try:
            from google.auth.transport.requests import Request  # type: ignore
            from google.oauth2.credentials import Credentials  # type: ignore

            info = json.loads(raw_token)
            creds = Credentials.from_authorized_user_info(info, scopes=YOUTUBE_SCOPES)
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
                set_setting(db, OAUTH_TOKEN_SETTING_KEY, creds.to_json())
                db.flush()
            return creds
        except Exception as exc:
            log_execution(db, "youtube", f"Failed to load/refresh YouTube OAuth token: {exc}", level="WARNING")
            return None

    def get_auth_status(self, db: Session) -> Dict[str, Any]:
        configured = self.is_oauth_configured(db)
        creds = self.get_stored_credentials(db)
        connected = bool(creds and creds.valid)
        channel_info: Optional[Dict[str, Any]] = None
        if connected:
            try:
                from googleapiclient.discovery import build  # type: ignore

                yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
                resp = yt.channels().list(part="snippet,statistics", mine=True).execute()
                items = resp.get("items", [])
                if items:
                    ch = items[0]
                    channel_info = {
                        "id": ch.get("id"),
                        "title": ch.get("snippet", {}).get("title"),
                        "subscribers": int(ch.get("statistics", {}).get("subscriberCount", 0) or 0),
                        "videos": int(ch.get("statistics", {}).get("videoCount", 0) or 0),
                        "views": int(ch.get("statistics", {}).get("viewCount", 0) or 0),
                    }
            except Exception as exc:
                log_execution(db, "youtube", f"Could not fetch connected channel info: {exc}", level="WARNING")
        return {
            "oauth_configured": configured,
            "api_key_configured": bool(get_setting(db, "YOUTUBE_API_KEY", "").strip()),
            "connected": connected,
            "channel": channel_info,
            "scopes": YOUTUBE_SCOPES,
            "redirect_uri": get_setting(db, "YOUTUBE_REDIRECT_URI", self.settings.youtube_redirect_uri),
        }

    def build_oauth_authorization_url(self, db: Session, state: str = "autotune") -> str:
        if not self.is_oauth_configured(db):
            raise YouTubeNotConfiguredError("Set YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in Settings first.")
        from google_auth_oauthlib.flow import Flow  # type: ignore

        client_config = {
            "web": {
                "client_id": get_setting(db, "YOUTUBE_CLIENT_ID"),
                "client_secret": get_setting(db, "YOUTUBE_CLIENT_SECRET"),
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": [get_setting(db, "YOUTUBE_REDIRECT_URI", self.settings.youtube_redirect_uri)],
            }
        }
        flow = Flow.from_client_config(client_config, scopes=YOUTUBE_SCOPES, state=state)
        flow.redirect_uri = get_setting(db, "YOUTUBE_REDIRECT_URI", self.settings.youtube_redirect_uri)
        auth_url, _state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )
        return auth_url

    def exchange_oauth_code(self, db: Session, code: str) -> Dict[str, Any]:
        if not self.is_oauth_configured(db):
            raise YouTubeNotConfiguredError("YouTube OAuth client credentials missing.")
        from google_auth_oauthlib.flow import Flow  # type: ignore

        client_config = {
            "web": {
                "client_id": get_setting(db, "YOUTUBE_CLIENT_ID"),
                "client_secret": get_setting(db, "YOUTUBE_CLIENT_SECRET"),
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": [get_setting(db, "YOUTUBE_REDIRECT_URI", self.settings.youtube_redirect_uri)],
            }
        }
        flow = Flow.from_client_config(client_config, scopes=YOUTUBE_SCOPES)
        flow.redirect_uri = get_setting(db, "YOUTUBE_REDIRECT_URI", self.settings.youtube_redirect_uri)
        flow.fetch_token(code=code)
        creds = flow.credentials
        set_setting(db, OAUTH_TOKEN_SETTING_KEY, creds.to_json())
        db.flush()
        log_execution(db, "youtube", "YouTube OAuth 2.0 channel connected and token encrypted at rest.")
        return self.get_auth_status(db)

    def disconnect(self, db: Session) -> None:
        set_setting(db, OAUTH_TOKEN_SETTING_KEY, "")
        db.flush()

    def search_music_videos(
        self,
        db: Session,
        query: str,
        *,
        max_results: int = 12,
        published_after_iso: Optional[str] = None,
        workflow_run_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        api_key = get_setting(db, "YOUTUBE_API_KEY", "").strip()
        if not api_key:
            raise YouTubeNotConfiguredError("YOUTUBE_API_KEY is not configured.")

        check = self.cost_guard.check(db, "youtube", model_name="data-api-v3", quota_units=102, workflow_run_id=workflow_run_id)
        if not check.allowed:
            raise RuntimeError(check.reason)

        from googleapiclient.discovery import build  # type: ignore

        yt = build("youtube", "v3", developerKey=api_key, cache_discovery=False)
        params: Dict[str, Any] = {
            "part": "snippet",
            "q": query,
            "type": "video",
            "videoCategoryId": "10",
            "order": "viewCount",
            "maxResults": max_results,
        }
        if published_after_iso:
            params["publishedAfter"] = published_after_iso

        search_resp = yt.search().list(**params).execute()
        video_ids = [item["id"]["videoId"] for item in search_resp.get("items", []) if item.get("id", {}).get("videoId")]
        self.cost_guard.record_usage(db, "youtube", "search.list", model_name="data-api-v3", quota_units=100)

        if not video_ids:
            return []

        stats_resp = yt.videos().list(
            part="snippet,statistics,contentDetails",
            id=",".join(video_ids),
        ).execute()
        self.cost_guard.record_usage(db, "youtube", "videos.list", model_name="data-api-v3", quota_units=1)
        return stats_resp.get("items", [])

    def upload_video(
        self,
        db: Session,
        *,
        video_path: Path,
        title: str,
        description: str,
        tags: List[str],
        category_id: str = "10",
        privacy_status: str = "private",
        contains_synthetic_media: bool = True,
        made_for_kids: bool = False,
        thumbnail_path: Optional[Path] = None,
        playlist_name: Optional[str] = None,
        scheduled_publish_at: Optional[datetime] = None,
        workflow_run_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        creds = self.get_stored_credentials(db)
        if not creds or not creds.valid:
            raise YouTubeNotConfiguredError("YouTube channel is not authorized. Complete OAuth setup in Publishing Studio.")

        # Official YouTube Data API v3 uses a dedicated upload bucket (default 100/day, 1 unit/call)
        check = self.cost_guard.check(db, "youtube", model_name="videos.insert", quota_units=1, workflow_run_id=workflow_run_id)
        if not check.allowed:
            raise RuntimeError(check.reason)

        from googleapiclient.discovery import build  # type: ignore
        from googleapiclient.http import MediaFileUpload  # type: ignore

        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)

        status_body: Dict[str, Any] = {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": made_for_kids,
            "containsSyntheticMedia": contains_synthetic_media,
        }
        if scheduled_publish_at and privacy_status == "private":
            dt = scheduled_publish_at
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            status_body["publishAt"] = dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

        body = {
            "snippet": {
                "title": title[:100],
                "description": description[:5000],
                "tags": tags[:15],
                "categoryId": category_id,
            },
            "status": status_body,
        }

        media = MediaFileUpload(str(video_path), chunksize=4 * 1024 * 1024, resumable=True, mimetype="video/mp4")
        request = yt.videos().insert(part="snippet,status", body=body, media_body=media)

        response = None
        while response is None:
            _status, response = request.next_chunk()

        yt_video_id = response["id"]
        self.cost_guard.record_usage(
            db,
            "youtube",
            "videos.insert",
            model_name="data-api-v3",
            quota_units=1,
            notes=f"Uploaded video_id={yt_video_id} privacy={privacy_status} synthetic={contains_synthetic_media}",
        )

        # Upload custom thumbnail if available
        if thumbnail_path and thumbnail_path.is_file():
            try:
                thumb_mime = "image/jpeg" if thumbnail_path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
                yt.thumbnails().set(
                    videoId=yt_video_id,
                    media_body=MediaFileUpload(str(thumbnail_path), mimetype=thumb_mime),
                ).execute()
                self.cost_guard.record_usage(db, "youtube", "thumbnails.set", model_name="data-api-v3", quota_units=50)
            except Exception as exc:
                log_execution(db, "youtube", f"Thumbnail upload failed for {yt_video_id}: {exc}", level="WARNING", workflow_run_id=workflow_run_id)

        # Assign to playlist if requested
        if playlist_name:
            try:
                self._ensure_and_add_playlist(yt, yt_video_id, playlist_name)
            except Exception as exc:
                log_execution(db, "youtube", f"Playlist assignment skipped: {exc}", level="WARNING", workflow_run_id=workflow_run_id)

        return {
            "youtube_video_id": yt_video_id,
            "youtube_url": f"https://www.youtube.com/watch?v={yt_video_id}",
            "privacy_status": privacy_status,
        }

    def _ensure_and_add_playlist(self, yt, video_id: str, playlist_name: str) -> None:
        resp = yt.playlists().list(part="snippet", mine=True, maxResults=50).execute()
        playlist_id = None
        for item in resp.get("items", []):
            if item.get("snippet", {}).get("title", "").strip().lower() == playlist_name.strip().lower():
                playlist_id = item["id"]
                break
        if not playlist_id:
            created = yt.playlists().insert(
                part="snippet,status",
                body={
                    "snippet": {"title": playlist_name[:120], "description": f"Original music playlist: {playlist_name}"},
                    "status": {"privacyStatus": "public"},
                },
            ).execute()
            playlist_id = created["id"]
        yt.playlistItems().insert(
            part="snippet",
            body={
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            },
        ).execute()

    def fetch_video_statistics(self, db: Session, video_ids: List[str]) -> List[Dict[str, Any]]:
        if not video_ids:
            return []
        creds = self.get_stored_credentials(db)
        api_key = get_setting(db, "YOUTUBE_API_KEY", "").strip()
        if not creds and not api_key:
            return []

        from googleapiclient.discovery import build  # type: ignore

        yt = (
            build("youtube", "v3", credentials=creds, cache_discovery=False)
            if (creds and creds.valid)
            else build("youtube", "v3", developerKey=api_key, cache_discovery=False)
        )
        resp = yt.videos().list(part="statistics,snippet", id=",".join(video_ids[:50])).execute()
        self.cost_guard.record_usage(db, "youtube", "videos.list_analytics", model_name="data-api-v3", quota_units=1)
        return resp.get("items", [])
