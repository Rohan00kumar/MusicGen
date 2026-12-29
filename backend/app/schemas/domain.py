from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

SUPPORTED_NICHES = [
    "Epic cinematic music",
    "Dark fantasy music",
    "Emotional orchestral music",
    "Motivational music",
    "Lo-fi music",
    "Meditation music",
    "Ambient music",
    "Gaming battle music",
    "Hindi original songs",
    "English original songs",
    "Instrumental piano music",
    "Cyberpunk and electronic music",
]


class GeminiMusicConceptSchema(BaseModel):
    song_title: str = Field(..., min_length=2, max_length=120)
    genre: str = Field(..., min_length=2, max_length=100)
    language: str = Field(default="Instrumental")
    mood: str = Field(default="Atmospheric and emotional")
    bpm: int = Field(default=95, ge=40, le=220)
    duration_seconds: int = Field(default=180, ge=30, le=600)
    lyrics: str = Field(default="")
    instruments: List[str] = Field(default_factory=list)
    music_prompt: str = Field(..., min_length=10)
    negative_music_prompt: str = Field(default="")
    poster_prompt: str = Field(..., min_length=10)
    negative_poster_prompt: str = Field(
        default="watermark, logo, signature, random text, unwanted branding, low resolution, blurry image"
    )
    color_palette: List[str] = Field(default_factory=lambda: ["#0B1021", "#1E2F5B", "#D9A441", "#F2E9DC"])
    video_effects: List[str] = Field(default_factory=lambda: ["slow_zoom", "particles", "fade_in_out"])
    recommended_template: str = Field(default="cinematic")
    youtube_title: str = Field(default="")
    youtube_description: str = Field(default="")
    youtube_tags: List[str] = Field(default_factory=list)
    hashtags: List[str] = Field(default_factory=list)
    playlist_recommendation: str = Field(default="")
    thumbnail_text: str = Field(default="")

    @field_validator("youtube_title")
    @classmethod
    def _cap_yt_title(cls, v: str) -> str:
        return v[:100]

    @field_validator("recommended_template")
    @classmethod
    def _norm_template(cls, v: str) -> str:
        allowed = {"cinematic", "visualizer", "lofi", "dark_fantasy", "lyrics"}
        lv = v.strip().lower()
        return lv if lv in allowed else "cinematic"


class GeminiPosterPlanSchema(BaseModel):
    poster_prompt: str = Field(..., min_length=10)
    negative_poster_prompt: str = Field(
        default="watermark, logo, signature, random text, unwanted branding, low resolution, blurry image, compression artifacts, distorted objects, poor composition"
    )
    color_palette: List[str] = Field(default_factory=lambda: ["#0B1021", "#1E2F5B", "#D9A441", "#F2E9DC"])
    visual_style: str = Field(default="Epic Cinematic")
    recommended_template: str = Field(default="cinematic")
    thumbnail_text: str = Field(default="")
    rationale: str = Field(default="")


class GeminiSEOSchema(BaseModel):
    youtube_title: str = Field(..., min_length=3, max_length=100)
    youtube_description: str = Field(..., min_length=10)
    youtube_tags: List[str] = Field(default_factory=list)
    hashtags: List[str] = Field(default_factory=list)
    playlist_recommendation: str = Field(default="Original AI Music")
    thumbnail_text: str = Field(default="")
    ai_disclosure: str = Field(
        default="This music and visual artwork were created with AI assistance for AutoTune AI Studio."
    )

    @field_validator("youtube_tags")
    @classmethod
    def _limit_tags(cls, v: List[str]) -> List[str]:
        cleaned: List[str] = []
        total = 0
        for tag in v:
            t = tag.strip()
            if not t or t.lower() in {c.lower() for c in cleaned}:
                continue
            if len(cleaned) >= 15 or total + len(t) + 1 > 450:
                break
            cleaned.append(t)
            total += len(t) + 1
        return cleaned


class GeminiAnalyticsInsightsSchema(BaseModel):
    summary: str = Field(default="")
    best_genres: List[str] = Field(default_factory=list)
    effective_title_patterns: List[str] = Field(default_factory=list)
    recommended_duration_seconds: int = Field(default=180, ge=60, le=600)
    recommended_publish_time_ist: str = Field(default="18:00")
    underperforming_areas: List[str] = Field(default_factory=list)
    next_concept_suggestions: List[str] = Field(default_factory=list)


class RunPipelineRequest(BaseModel):
    niche: Optional[str] = None
    dry_run: bool = False
    music_provider: Optional[str] = None
    video_template: Optional[str] = None
    duration_seconds: Optional[int] = Field(default=None, ge=10, le=600)
    trigger_type: str = "manual"
    schedule_key: Optional[str] = None


class RetryStageRequest(BaseModel):
    stage_name: str


class SkipStageRequest(BaseModel):
    stage_name: str
    reason: str = "Manually skipped"


class ScheduleUpdateRequest(BaseModel):
    scheduler_enabled: bool = True
    daily_run_time: str = Field(default="07:00", pattern=r"^\d{2}:\d{2}$")
    daily_publish_time: str = Field(default="18:00", pattern=r"^\d{2}:\d{2}$")
    daily_analytics_time: str = Field(default="22:00", pattern=r"^\d{2}:\d{2}$")
    daily_generation_limit: int = Field(default=5, ge=1, le=50)
    daily_upload_limit: int = Field(default=1, ge=1, le=10)
    primary_niche: str = "Epic cinematic music"
    timezone: str = "Asia/Kolkata"


class SettingsUpdateRequest(BaseModel):
    values: Dict[str, Any]


class SunoManualImportRequest(BaseModel):
    workflow_run_id: Optional[int] = None
    track_id: Optional[int] = None
    title: str
    genre: str = "Epic cinematic music"
    share_url: str = ""
    audio_url: str = ""
    license_reference: str = ""
    export_authorized: bool = False
    commercial_use_allowed: bool = False


class RegenerateMusicRequest(BaseModel):
    provider: str = "ace_step"
    seed: Optional[int] = None
    duration_seconds: Optional[int] = Field(default=None, ge=10, le=600)
    music_prompt: Optional[str] = None


class RegeneratePosterRequest(BaseModel):
    track_id: Optional[int] = None
    workflow_run_id: Optional[int] = None
    prompt: Optional[str] = None
    negative_prompt: Optional[str] = None
    visual_style: Optional[str] = None
    thumbnail_text: Optional[str] = None
    provider: str = "comfyui_flux"


class RenderVideoRequest(BaseModel):
    track_id: int
    poster_id: int
    template: str = "cinematic"
    width: int = 1920
    height: int = 1080
    fps: int = 30
    include_watermark: bool = True
    dry_run: bool = False


class ApproveUploadRequest(BaseModel):
    approved: bool = True
    publish_now: bool = False
    scheduled_publish_at: Optional[datetime] = None


class CostCheckResult(BaseModel):
    allowed: bool
    provider: str
    model_name: str
    is_free_tier: bool
    estimated_cost_usd: float = 0.0
    remaining_daily_quota: Optional[int] = None
    reason: str = ""
    fallback_provider: Optional[str] = None
