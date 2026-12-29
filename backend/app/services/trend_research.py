from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.logging_utils import log_execution
from app.providers.youtube import YouTubeNotConfiguredError, YouTubeProvider
from app.schemas.domain import SUPPORTED_NICHES


def _parse_iso_duration(iso_str: str) -> int:
    match = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_str or "")
    if not match:
        return 0
    h = int(match.group(1) or 0)
    m = int(match.group(2) or 0)
    s = int(match.group(3) or 0)
    return h * 3600 + m * 60 + s


class TrendResearchService:
    """Researches trending music signals via official YouTube Data API v3 with response caching."""

    CACHE_TTL_SECONDS = 6 * 3600

    def __init__(self, youtube: Optional[YouTubeProvider] = None) -> None:
        self.youtube = youtube or YouTubeProvider()
        self._cache: Dict[str, tuple[float, Dict[str, Any]]] = {}

    def research(
        self,
        db: Session,
        niche: str,
        *,
        workflow_run_id: Optional[int] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        target_niche = niche if niche in SUPPORTED_NICHES else (niche or SUPPORTED_NICHES[0])
        cache_key = target_niche.lower().strip()
        cached = self._cache.get(cache_key)
        if cached and (time.monotonic() - cached[0]) < self.CACHE_TTL_SECONDS:
            return {**cached[1], "cached": True}

        if dry_run:
            return {
                "niche": target_niche,
                "source": "dry_run_fixture",
                "cached": False,
                "videos_analyzed": 0,
                "top_keywords": [target_niche.lower(), "original instrumental", "atmospheric soundtrack"],
                "videos": [],
                "summary": f"Dry-run mode: skipped external YouTube trend API call for '{target_niche}'.",
            }

        published_after = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat().replace("+00:00", "Z")
        try:
            raw_items = self.youtube.search_music_videos(
                db,
                target_niche,
                max_results=12,
                published_after_iso=published_after,
                workflow_run_id=workflow_run_id,
            )
        except YouTubeNotConfiguredError:
            msg = "YOUTUBE_API_KEY not configured; proceeding without live YouTube trend data."
            log_execution(db, "trend_research", msg, level="WARNING", workflow_run_id=workflow_run_id)
            return {
                "niche": target_niche,
                "source": "unavailable_no_api_key",
                "cached": False,
                "videos_analyzed": 0,
                "top_keywords": [target_niche.lower(), "original music"],
                "videos": [],
                "summary": msg,
            }
        except Exception as exc:
            msg = f"YouTube trend research failed ({exc}); continuing with niche defaults."
            log_execution(db, "trend_research", msg, level="WARNING", workflow_run_id=workflow_run_id)
            return {
                "niche": target_niche,
                "source": "error_fallback",
                "cached": False,
                "videos_analyzed": 0,
                "top_keywords": [target_niche.lower()],
                "videos": [],
                "summary": msg,
            }

        now = datetime.now(timezone.utc)
        analyzed: List[Dict[str, Any]] = []
        keyword_counts: Dict[str, int] = {}
        stop_words = {"the", "and", "for", "with", "official", "music", "video", "audio", "song", "full", "new", "from"}

        for item in raw_items:
            snippet = item.get("snippet", {})
            stats = item.get("statistics", {})
            content = item.get("contentDetails", {})
            pub_raw = snippet.get("publishedAt", "")
            try:
                pub_dt = datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
                age_days = max(1.0, (now - pub_dt).total_seconds() / 86400.0)
            except Exception:
                age_days = 1.0

            views = int(stats.get("viewCount", 0) or 0)
            likes = int(stats.get("likeCount", 0) or 0)
            comments = int(stats.get("commentCount", 0) or 0)
            views_per_day = round(views / age_days, 1)
            engagement_ratio = round(((likes + comments) / max(1, views)) * 100.0, 2)
            duration_s = _parse_iso_duration(content.get("duration", ""))

            title = snippet.get("title", "")
            for tok in re.findall(r"[A-Za-z]{4,}", title.lower()):
                if tok not in stop_words:
                    keyword_counts[tok] = keyword_counts.get(tok, 0) + 1

            analyzed.append(
                {
                    "video_id": item.get("id", ""),
                    "title": title,
                    "channel_title": snippet.get("channelTitle", ""),
                    "published_at": pub_raw,
                    "duration_seconds": duration_s,
                    "views": views,
                    "likes": likes,
                    "comments": comments,
                    "views_per_day": views_per_day,
                    "engagement_ratio_pct": engagement_ratio,
                }
            )

        analyzed.sort(key=lambda v: v["views_per_day"], reverse=True)
        top_keywords = [k for k, _c in sorted(keyword_counts.items(), key=lambda kv: kv[1], reverse=True)[:10]]
        avg_vpd = round(sum(v["views_per_day"] for v in analyzed) / max(1, len(analyzed)), 1)
        avg_eng = round(sum(v["engagement_ratio_pct"] for v in analyzed) / max(1, len(analyzed)), 2)

        result = {
            "niche": target_niche,
            "source": "youtube_data_api_v3",
            "cached": False,
            "videos_analyzed": len(analyzed),
            "avg_views_per_day": avg_vpd,
            "avg_engagement_ratio_pct": avg_eng,
            "top_keywords": top_keywords,
            "videos": analyzed[:10],
            "summary": (
                f"Analyzed {len(analyzed)} recent YouTube videos in '{target_niche}'. "
                f"Avg {avg_vpd} views/day, {avg_eng}% engagement. "
                f"Trending theme tokens (for inspiration only, do not copy): {', '.join(top_keywords[:8])}."
            ),
        }
        self._cache[cache_key] = (time.monotonic(), result)
        log_execution(db, "trend_research", result["summary"], workflow_run_id=workflow_run_id)
        return result
