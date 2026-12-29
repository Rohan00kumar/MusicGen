from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.entities import AppSetting
from app.security import decrypt_value, encrypt_value, is_sensitive_key

# Keys editable via the Settings UI, mapped to (category, description, is_secret, default_attr)
CONFIG_FIELDS: Dict[str, tuple[str, str, bool, str]] = {
    "GEMINI_API_KEY": ("ai", "Google AI Studio free-tier API key", True, "gemini_api_key"),
    "GEMINI_MODEL": ("ai", "Primary free-tier Gemini Flash model", False, "gemini_model"),
    "GEMINI_DAILY_MAX_REQUESTS": ("ai", "Daily Gemini free-tier request cap", False, "gemini_daily_max_requests"),
    "YOUTUBE_CLIENT_ID": ("youtube", "Google OAuth 2.0 Client ID", True, "youtube_client_id"),
    "YOUTUBE_CLIENT_SECRET": ("youtube", "Google OAuth 2.0 Client Secret", True, "youtube_client_secret"),
    "YOUTUBE_REDIRECT_URI": ("youtube", "OAuth redirect URI", False, "youtube_redirect_uri"),
    "YOUTUBE_API_KEY": ("youtube", "YouTube Data API v3 key", True, "youtube_api_key"),
    "YOUTUBE_DAILY_QUOTA_LIMIT": ("youtube", "Daily YouTube Data API unit cap", False, "youtube_daily_quota_limit"),
    "PRIMARY_MUSIC_PROVIDER": ("music", "Primary provider (suno | ace_step)", False, "primary_music_provider"),
    "FALLBACK_MUSIC_PROVIDER": ("music", "Fallback provider (ace_step | local_fixture)", False, "fallback_music_provider"),
    "SUNO_DAILY_MAX_ATTEMPTS": ("music", "Max daily Suno generation attempts", False, "suno_daily_max_attempts"),
    "SUNO_SHARE_URL": ("music", "Optional Suno share URL for import", False, "suno_share_url"),
    "ACE_STEP_API_URL": ("music", "Local ACE-Step 1.5 REST API URL", False, "ace_step_api_url"),
    "COMFYUI_API_URL": ("poster", "Local ComfyUI REST API URL", False, "comfyui_api_url"),
    "COMFYUI_DEFAULT_WORKFLOW": ("poster", "Primary ComfyUI workflow (flux1_schnell)", False, "comfyui_default_workflow"),
    "COMFYUI_FALLBACK_WORKFLOW": ("poster", "Fallback ComfyUI workflow (sd_xl_base)", False, "comfyui_fallback_workflow"),
    "SCHEDULER_ENABLED": ("schedule", "Enable daily automatic scheduler", False, "scheduler_enabled"),
    "TIMEZONE": ("schedule", "Scheduler timezone", False, "timezone"),
    "DAILY_RUN_TIME": ("schedule", "Daily start time (HH:MM)", False, "daily_run_time"),
    "DAILY_PUBLISH_TIME": ("schedule", "Daily publish time (HH:MM)", False, "daily_publish_time"),
    "DAILY_ANALYTICS_TIME": ("schedule", "Daily analytics collection time (HH:MM)", False, "daily_analytics_time"),
    "DAILY_GENERATION_LIMIT": ("schedule", "Daily generation attempt cap", False, "daily_generation_limit"),
    "DAILY_UPLOAD_LIMIT": ("schedule", "Daily public upload cap", False, "daily_upload_limit"),
    "PRIMARY_NICHE": ("content", "Primary YouTube music niche", False, "primary_niche"),
    "CHANNEL_NAME": ("content", "Channel branding name", False, "channel_name"),
    "CHANNEL_WATERMARK_TEXT": ("content", "Optional channel watermark overlay text", False, "channel_watermark_text"),
    "VIDEO_WIDTH": ("video", "Output video width", False, "video_width"),
    "VIDEO_HEIGHT": ("video", "Output video height", False, "video_height"),
    "VIDEO_FPS": ("video", "Output video FPS", False, "video_fps"),
    "VIDEO_TEMPLATE": ("video", "Default rendering template", False, "video_template"),
    "AUDIO_TARGET_LUFS": ("video", "Loudness normalization target (LUFS)", False, "audio_target_lufs"),
    "AUTO_PUBLISH": ("publishing", "Allow automatic scheduled publish after gates pass", False, "auto_publish"),
    "REQUIRE_RIGHTS_VALIDATION": ("publishing", "Block uploads without verified rights", False, "require_rights_validation"),
    "REQUIRE_QUALITY_VALIDATION": ("publishing", "Block uploads without passing QA", False, "require_quality_validation"),
    "ZERO_COST_MODE": ("cost", "Enforce zero subscription & API cost", False, "zero_cost_mode"),
    "ALLOW_PAID_APIS": ("cost", "Permit paid API calls (kept false)", False, "allow_paid_apis"),
    "OUTPUTS_DIR": ("storage", "Storage root for generated assets", False, "outputs_dir"),
    "TELEGRAM_BOT_TOKEN": ("notifications", "Telegram Bot API token", True, "telegram_bot_token"),
    "TELEGRAM_CHAT_ID": ("notifications", "Telegram target chat ID", False, "telegram_chat_id"),
}


def get_setting(db: Session, key: str, default: Optional[str] = None) -> str:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row is not None and row.value != "":
        return decrypt_value(row.value) if row.is_secret else row.value

    meta = CONFIG_FIELDS.get(key)
    if meta:
        env_val = getattr(get_settings(), meta[3], None)
        if env_val is not None:
            return str(env_val)
    return "" if default is None else default


def get_bool_setting(db: Session, key: str, default: bool = False) -> bool:
    raw = get_setting(db, key, str(default)).strip().lower()
    if raw in ("true", "1", "yes", "on"):
        return True
    if raw in ("false", "0", "no", "off"):
        return False
    return default


def get_int_setting(db: Session, key: str, default: int = 0) -> int:
    try:
        return int(float(get_setting(db, key, str(default))))
    except ValueError:
        return default


def get_float_setting(db: Session, key: str, default: float = 0.0) -> float:
    try:
        return float(get_setting(db, key, str(default)))
    except ValueError:
        return default


def set_setting(db: Session, key: str, value: Any) -> AppSetting:
    str_val = str(value).lower() if isinstance(value, bool) else str(value if value is not None else "")
    meta = CONFIG_FIELDS.get(key)
    category = meta[0] if meta else "custom"
    description = meta[1] if meta else ""
    secret = meta[2] if meta else is_sensitive_key(key)

    stored_val = encrypt_value(str_val) if (secret and str_val) else str_val

    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row is None:
        row = AppSetting(
            key=key,
            value=stored_val,
            is_secret=secret,
            category=category,
            description=description,
        )
        db.add(row)
    else:
        # Don't wipe secrets when masked placeholder is submitted
        if secret and str_val.startswith("••••"):
            return row
        row.value = stored_val
        row.is_secret = secret
        row.category = category
        row.description = description
    db.flush()
    return row


def list_settings_masked(db: Session) -> Dict[str, Any]:
    """Return all known settings with secret values masked."""
    result: Dict[str, Any] = {}
    for key, (category, description, secret, _attr) in CONFIG_FIELDS.items():
        raw = get_setting(db, key, "")
        if secret:
            display = ("••••" + raw[-4:]) if len(raw) > 4 else ("••••" if raw else "")
            is_set = bool(raw)
        else:
            display = raw
            is_set = bool(raw)
        result[key] = {
            "key": key,
            "value": display,
            "is_secret": secret,
            "is_set": is_set,
            "category": category,
            "description": description,
        }
    return result
