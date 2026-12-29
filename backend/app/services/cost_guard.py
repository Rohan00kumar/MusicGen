from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.logging_utils import log_execution
from app.models.entities import ProviderUsage
from app.schemas.domain import CostCheckResult
from app.services.settings_service import get_bool_setting, get_int_setting, get_setting

# Verified free-tier & open-source local model allowlist
FREE_GEMINI_MODELS = {
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemini-1.5-flash",
    "gemini-1.5-flash-8b",
}

FREE_LOCAL_PROVIDERS = {
    "ace_step",
    "comfyui",
    "comfyui_flux",
    "comfyui_sd",
    "ffmpeg",
    "librosa",
    "pillow",
    "telegram",
    "local_fixture",
}

FREE_TIER_CLOUD_PROVIDERS = {
    "gemini",
    "youtube",
    "suno",
}

PAID_PROVIDERS_BLOCKED = {
    "openai",
    "anthropic",
    "veo",
    "runway",
    "kling",
    "pika",
    "midjourney",
    "elevenlabs",
    "suno_paid_api",
    "replicate",
    "fal",
}

FALLBACK_MAP = {
    "suno": "ace_step",
    "gemini": "local_template",
    "comfyui_flux": "comfyui_sd",
    "openai": "gemini",
    "veo": "ffmpeg",
    "runway": "ffmpeg",
    "kling": "ffmpeg",
    "pika": "ffmpeg",
}


class CostGuardService:
    """Enforces zero subscription and zero paid API usage across every provider call."""

    def _today_key(self, db: Session) -> str:
        tz_name = get_setting(db, "TIMEZONE", "Asia/Kolkata")
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = ZoneInfo("UTC")
        return datetime.now(tz).strftime("%Y-%m-%d")

    def get_daily_usage(self, db: Session, provider: str) -> Dict[str, int]:
        today = self._today_key(db)
        row = (
            db.query(
                func.coalesce(func.sum(ProviderUsage.requests_count), 0),
                func.coalesce(func.sum(ProviderUsage.quota_units), 0),
                func.coalesce(func.sum(ProviderUsage.tokens_used), 0),
            )
            .filter(ProviderUsage.usage_date == today, ProviderUsage.provider == provider)
            .filter(ProviderUsage.blocked_by_cost_guard.is_(False))
            .first()
        )
        return {
            "requests": int(row[0] or 0),
            "quota_units": int(row[1] or 0),
            "tokens": int(row[2] or 0),
        }

    def check(
        self,
        db: Session,
        provider: str,
        *,
        model_name: str = "",
        quota_units: int = 1,
        estimated_cost_usd: float = 0.0,
        workflow_run_id: Optional[int] = None,
    ) -> CostCheckResult:
        prov = provider.lower().strip()
        model = model_name.lower().strip()
        zero_cost = get_bool_setting(db, "ZERO_COST_MODE", True)
        allow_paid = get_bool_setting(db, "ALLOW_PAID_APIS", False)
        fallback = FALLBACK_MAP.get(prov)

        # 1. Hard-block known paid providers under zero-cost mode
        if (prov in PAID_PROVIDERS_BLOCKED or estimated_cost_usd > 0.0) and (zero_cost or not allow_paid):
            reason = f"CostGuard blocked '{provider}' ({model_name or 'default'}): paid provider or non-zero cost (${estimated_cost_usd:.4f}) prohibited in ZERO_COST_MODE."
            self._record_block(db, prov, model_name, reason, workflow_run_id)
            return CostCheckResult(
                allowed=False,
                provider=prov,
                model_name=model_name,
                is_free_tier=False,
                estimated_cost_usd=estimated_cost_usd,
                reason=reason,
                fallback_provider=fallback,
            )

        # 2. Local open-source providers always free
        if prov in FREE_LOCAL_PROVIDERS:
            return CostCheckResult(
                allowed=True,
                provider=prov,
                model_name=model_name,
                is_free_tier=True,
                estimated_cost_usd=0.0,
                remaining_daily_quota=None,
                reason="Open-source local provider (zero API cost).",
            )

        # 3. Gemini free-tier model & daily quota verification
        if prov == "gemini":
            is_free_model = (not model) or (model in FREE_GEMINI_MODELS) or ("flash" in model and "pro" not in model)
            if not is_free_model and (zero_cost or not allow_paid):
                reason = f"CostGuard blocked Gemini model '{model_name}': not verified as a free-tier Flash model."
                self._record_block(db, prov, model_name, reason, workflow_run_id)
                return CostCheckResult(
                    allowed=False,
                    provider=prov,
                    model_name=model_name,
                    is_free_tier=False,
                    estimated_cost_usd=estimated_cost_usd,
                    reason=reason,
                    fallback_provider="gemini-2.5-flash",
                )
            limit = max(1, get_int_setting(db, "GEMINI_DAILY_MAX_REQUESTS", 200))
            used = self.get_daily_usage(db, "gemini")["requests"]
            remaining = max(0, limit - used)
            if remaining <= 0:
                reason = f"Gemini free-tier daily cap reached ({used}/{limit} requests)."
                self._record_block(db, prov, model_name, reason, workflow_run_id)
                return CostCheckResult(
                    allowed=False,
                    provider=prov,
                    model_name=model_name,
                    is_free_tier=True,
                    remaining_daily_quota=0,
                    reason=reason,
                    fallback_provider="local_template",
                )
            return CostCheckResult(
                allowed=True,
                provider=prov,
                model_name=model_name,
                is_free_tier=True,
                estimated_cost_usd=0.0,
                remaining_daily_quota=remaining,
                reason=f"Within free-tier quota ({used}/{limit} used).",
            )

        # 4. YouTube Data API v3 daily quota guard
        if prov == "youtube":
            limit = max(100, get_int_setting(db, "YOUTUBE_DAILY_QUOTA_LIMIT", 10000))
            used = self.get_daily_usage(db, "youtube")["quota_units"]
            remaining = max(0, limit - used)
            if used + quota_units > limit:
                reason = f"YouTube Data API daily quota cap reached ({used}+{quota_units} > {limit} units)."
                self._record_block(db, prov, model_name, reason, workflow_run_id)
                return CostCheckResult(
                    allowed=False,
                    provider=prov,
                    model_name=model_name,
                    is_free_tier=True,
                    remaining_daily_quota=remaining,
                    reason=reason,
                )
            return CostCheckResult(
                allowed=True,
                provider=prov,
                model_name=model_name,
                is_free_tier=True,
                estimated_cost_usd=0.0,
                remaining_daily_quota=remaining,
                reason=f"Within YouTube daily quota ({used}/{limit} units used).",
            )

        # 5. Suno free-tier daily attempts guard
        if prov == "suno":
            limit = max(1, get_int_setting(db, "SUNO_DAILY_MAX_ATTEMPTS", 5))
            used = self.get_daily_usage(db, "suno")["requests"]
            remaining = max(0, limit - used)
            if remaining <= 0:
                reason = f"Suno daily free attempt cap reached ({used}/{limit}). Switching to ACE-Step fallback."
                self._record_block(db, prov, model_name, reason, workflow_run_id)
                return CostCheckResult(
                    allowed=False,
                    provider=prov,
                    model_name=model_name,
                    is_free_tier=True,
                    remaining_daily_quota=0,
                    reason=reason,
                    fallback_provider="ace_step",
                )
            return CostCheckResult(
                allowed=True,
                provider=prov,
                model_name=model_name,
                is_free_tier=True,
                estimated_cost_usd=0.0,
                remaining_daily_quota=remaining,
                reason=f"Suno attempt {used + 1}/{limit} allowed (requires free account & authorized export).",
            )

        # 6. Unknown provider: block in strict zero-cost mode
        if zero_cost and not allow_paid:
            reason = f"CostGuard blocked unverified provider '{provider}' under ZERO_COST_MODE."
            self._record_block(db, prov, model_name, reason, workflow_run_id)
            return CostCheckResult(
                allowed=False,
                provider=prov,
                model_name=model_name,
                is_free_tier=False,
                reason=reason,
                fallback_provider=fallback,
            )

        return CostCheckResult(
            allowed=True,
            provider=prov,
            model_name=model_name,
            is_free_tier=False,
            estimated_cost_usd=estimated_cost_usd,
            reason="Allowed because ZERO_COST_MODE is disabled.",
        )

    def _record_block(
        self,
        db: Session,
        provider: str,
        model_name: str,
        reason: str,
        workflow_run_id: Optional[int],
    ) -> None:
        today = self._today_key(db)
        db.add(
            ProviderUsage(
                usage_date=today,
                provider=provider,
                model_name=model_name,
                operation="cost_guard_block",
                requests_count=0,
                quota_units=0,
                estimated_cost_usd=0.0,
                is_free_tier=False,
                blocked_by_cost_guard=True,
                notes=reason,
            )
        )
        log_execution(
            db,
            "cost_guard",
            reason,
            level="WARNING",
            workflow_run_id=workflow_run_id,
            details={"provider": provider, "model": model_name},
        )
        db.flush()

    def record_usage(
        self,
        db: Session,
        provider: str,
        operation: str,
        *,
        model_name: str = "",
        requests_count: int = 1,
        quota_units: int = 1,
        tokens_used: int = 0,
        estimated_cost_usd: float = 0.0,
        notes: str = "",
    ) -> None:
        today = self._today_key(db)
        db.add(
            ProviderUsage(
                usage_date=today,
                provider=provider.lower().strip(),
                model_name=model_name,
                operation=operation,
                requests_count=requests_count,
                quota_units=quota_units,
                tokens_used=tokens_used,
                estimated_cost_usd=estimated_cost_usd,
                is_free_tier=estimated_cost_usd == 0.0,
                blocked_by_cost_guard=False,
                notes=notes,
            )
        )
        db.flush()

    def get_summary(self, db: Session) -> Dict[str, Any]:
        today = self._today_key(db)
        gemini_used = self.get_daily_usage(db, "gemini")
        yt_used = self.get_daily_usage(db, "youtube")
        suno_used = self.get_daily_usage(db, "suno")
        ace_used = self.get_daily_usage(db, "ace_step")
        comfy_used = self.get_daily_usage(db, "comfyui_flux")
        blocks = (
            db.query(func.count(ProviderUsage.id))
            .filter(ProviderUsage.usage_date == today, ProviderUsage.blocked_by_cost_guard.is_(True))
            .scalar()
            or 0
        )
        total_paid_usd = (
            db.query(func.coalesce(func.sum(ProviderUsage.estimated_cost_usd), 0.0)).scalar() or 0.0
        )
        return {
            "date": today,
            "zero_cost_mode": get_bool_setting(db, "ZERO_COST_MODE", True),
            "allow_paid_apis": get_bool_setting(db, "ALLOW_PAID_APIS", False),
            "subscription_cost_usd": 0.0,
            "api_usage_cost_usd": round(float(total_paid_usd), 4),
            "hardware_note": "Existing local PC/GPU hardware (no cloud GPU rental).",
            "utility_note": "Local electricity and internet billed separately by ISP/utility.",
            "blocked_requests_today": int(blocks),
            "quotas": {
                "gemini": {
                    "used": gemini_used["requests"],
                    "limit": get_int_setting(db, "GEMINI_DAILY_MAX_REQUESTS", 200),
                    "tokens": gemini_used["tokens"],
                    "unit": "requests",
                },
                "youtube": {
                    "used": yt_used["quota_units"],
                    "limit": get_int_setting(db, "YOUTUBE_DAILY_QUOTA_LIMIT", 10000),
                    "unit": "quota units",
                },
                "suno": {
                    "used": suno_used["requests"],
                    "limit": get_int_setting(db, "SUNO_DAILY_MAX_ATTEMPTS", 5),
                    "unit": "attempts",
                },
                "ace_step": {
                    "used": ace_used["requests"],
                    "limit": None,
                    "unit": "local runs",
                },
                "comfyui": {
                    "used": comfy_used["requests"],
                    "limit": None,
                    "unit": "local renders",
                },
            },
        }
