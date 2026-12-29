from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Type, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.logging_utils import log_execution
from app.schemas.domain import (
    GeminiAnalyticsInsightsSchema,
    GeminiMusicConceptSchema,
    GeminiPosterPlanSchema,
    GeminiSEOSchema,
)
from app.services.cost_guard import CostGuardService
from app.services.settings_service import get_setting

T = TypeVar("T", bound=BaseModel)


class GeminiQuotaError(RuntimeError):
    """Raised when Gemini free-tier quota or rate limit is exhausted."""


def extract_json_object(raw_text: str) -> Dict[str, Any]:
    """Robustly parse JSON from LLM output even if wrapped in markdown fences."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Model response did not contain a valid JSON object.")


class GeminiProvider:
    """Google Gemini free-tier intelligence client using the official google-genai SDK."""

    def __init__(self, cost_guard: Optional[CostGuardService] = None) -> None:
        self.settings = get_settings()
        self.cost_guard = cost_guard or CostGuardService()
        self._cache: Dict[str, Dict[str, Any]] = {}

    def _load_prompt(self, filename: str) -> str:
        path = self.settings.prompts_path / filename
        if path.is_file():
            return path.read_text(encoding="utf-8")
        return ""

    def _get_api_key(self, db: Session) -> str:
        return get_setting(db, "GEMINI_API_KEY", "").strip()

    def _get_models(self, db: Session) -> List[str]:
        primary = get_setting(db, "GEMINI_MODEL", self.settings.gemini_model).strip()
        candidates = [primary] if primary else []
        for m in self.settings.gemini_model_candidates:
            if m not in candidates:
                candidates.append(m)
        return candidates

    def generate_structured(
        self,
        db: Session,
        prompt: str,
        schema_cls: Type[T],
        *,
        operation: str,
        workflow_run_id: Optional[int] = None,
        use_cache: bool = True,
        max_retries: int = 3,
    ) -> tuple[T, str, Dict[str, Any]]:
        """Call Gemini Flash with CostGuard, caching, backoff, and Pydantic validation."""
        cache_key = hashlib.sha256(f"{operation}:{schema_cls.__name__}:{prompt}".encode("utf-8")).hexdigest()
        if use_cache and cache_key in self._cache:
            cached = self._cache[cache_key]
            return schema_cls.model_validate(cached["data"]), f"{cached['model']}:cached", cached["data"]

        api_key = self._get_api_key(db)
        if not api_key:
            raise GeminiQuotaError("GEMINI_API_KEY is not configured.")

        try:
            from google import genai  # type: ignore
            from google.genai import types  # type: ignore
        except ImportError as exc:
            raise RuntimeError("google-genai SDK is not installed. Run: pip install google-genai") from exc

        last_error: Optional[Exception] = None
        for model_name in self._get_models(db):
            check = self.cost_guard.check(
                db,
                "gemini",
                model_name=model_name,
                workflow_run_id=workflow_run_id,
            )
            if not check.allowed:
                last_error = GeminiQuotaError(check.reason)
                continue

            client = genai.Client(api_key=api_key)
            for attempt in range(1, max_retries + 1):
                try:
                    config = types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.8,
                    )
                    response = client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=config,
                    )
                    raw_text = getattr(response, "text", "") or ""
                    if not raw_text:
                        raise ValueError("Gemini returned an empty response.")

                    data = extract_json_object(raw_text)
                    validated = schema_cls.model_validate(data)

                    usage_meta = getattr(response, "usage_metadata", None)
                    tokens = int(getattr(usage_meta, "total_token_count", 0) or 0)
                    self.cost_guard.record_usage(
                        db,
                        "gemini",
                        operation,
                        model_name=model_name,
                        requests_count=1,
                        quota_units=1,
                        tokens_used=tokens,
                        estimated_cost_usd=0.0,
                        notes=f"Validated {schema_cls.__name__}",
                    )
                    self._cache[cache_key] = {"model": model_name, "data": validated.model_dump()}
                    log_execution(
                        db,
                        "gemini",
                        f"Generated {operation} using {model_name} ({tokens} tokens, $0 free tier).",
                        workflow_run_id=workflow_run_id,
                    )
                    return validated, model_name, validated.model_dump()
                except (ValidationError, ValueError) as val_exc:
                    last_error = val_exc
                    log_execution(
                        db,
                        "gemini",
                        f"Attempt {attempt}/{max_retries} invalid JSON from {model_name}: {val_exc}",
                        level="WARNING",
                        workflow_run_id=workflow_run_id,
                    )
                except Exception as exc:
                    last_error = exc
                    msg = str(exc).lower()
                    is_rate = "429" in msg or "quota" in msg or "resource_exhausted" in msg
                    wait_s = min(8.0, 1.5 ** attempt)
                    log_execution(
                        db,
                        "gemini",
                        f"Attempt {attempt}/{max_retries} Gemini error ({model_name}): {exc}",
                        level="WARNING",
                        workflow_run_id=workflow_run_id,
                    )
                    if is_rate and attempt >= max_retries:
                        break
                    if attempt < max_retries:
                        time.sleep(wait_s)

        raise GeminiQuotaError(f"All free-tier Gemini models failed for {operation}: {last_error}")

    def plan_music_concept(
        self,
        db: Session,
        *,
        niche: str,
        trend_summary: str,
        analytics_insights: str = "",
        recent_titles: Optional[List[str]] = None,
        workflow_run_id: Optional[int] = None,
        dry_run: bool = False,
    ) -> tuple[GeminiMusicConceptSchema, str, Dict[str, Any]]:
        if dry_run or not self._get_api_key(db):
            concept = self._deterministic_concept(niche, recent_titles or [])
            label = "dry_run_fixture" if dry_run else "offline_fallback_no_key"
            log_execution(
                db,
                "gemini",
                f"Using clearly labeled {label} music concept (no Gemini API call made).",
                level="INFO" if dry_run else "WARNING",
                workflow_run_id=workflow_run_id,
            )
            return concept, label, concept.model_dump()

        template = self._load_prompt("music_prompt.txt")
        prompt = template.format(
            niche=niche,
            trend_summary=trend_summary or "No external trend data available yet.",
            analytics_insights=analytics_insights or "Initial run — no historical analytics yet.",
            recent_titles=", ".join(recent_titles or []) or "None",
        )
        try:
            return self.generate_structured(
                db,
                prompt,
                GeminiMusicConceptSchema,
                operation="plan_music_concept",
                workflow_run_id=workflow_run_id,
            )
        except Exception as exc:
            log_execution(
                db,
                "gemini",
                f"Gemini unavailable ({exc}); using offline fallback concept.",
                level="WARNING",
                workflow_run_id=workflow_run_id,
            )
            concept = self._deterministic_concept(niche, recent_titles or [])
            return concept, "offline_fallback_quota", concept.model_dump()

    def plan_poster(
        self,
        db: Session,
        *,
        song_title: str,
        genre: str,
        mood: str,
        bpm: int,
        instruments: List[str],
        lyrics: str,
        music_prompt: str,
        audio_analysis: Dict[str, Any],
        channel_name: str,
        workflow_run_id: Optional[int] = None,
        dry_run: bool = False,
    ) -> tuple[GeminiPosterPlanSchema, str]:
        if dry_run or not self._get_api_key(db):
            plan = self._deterministic_poster_plan(song_title, genre, mood)
            return plan, ("dry_run_fixture" if dry_run else "offline_fallback_no_key")

        template = self._load_prompt("poster_prompt.txt")
        prompt = template.format(
            song_title=song_title,
            genre=genre,
            mood=mood,
            bpm=bpm,
            instruments=", ".join(instruments),
            lyrics=(lyrics[:400] if lyrics else "(Instrumental)"),
            music_prompt=music_prompt,
            audio_analysis=json.dumps(audio_analysis, default=str)[:800],
            channel_name=channel_name,
        )
        try:
            plan, model_name, _raw = self.generate_structured(
                db,
                prompt,
                GeminiPosterPlanSchema,
                operation="plan_poster",
                workflow_run_id=workflow_run_id,
            )
            return plan, model_name
        except Exception as exc:
            log_execution(
                db,
                "gemini",
                f"Gemini poster planning fallback triggered: {exc}",
                level="WARNING",
                workflow_run_id=workflow_run_id,
            )
            return self._deterministic_poster_plan(song_title, genre, mood), "offline_fallback_quota"

    def generate_seo(
        self,
        db: Session,
        *,
        song_title: str,
        genre: str,
        language: str,
        mood: str,
        duration_seconds: int,
        bpm: int,
        instruments: List[str],
        music_provider: str,
        commercial_use_allowed: bool,
        license_reference: str,
        artwork_provider: str,
        channel_name: str,
        workflow_run_id: Optional[int] = None,
        dry_run: bool = False,
    ) -> tuple[GeminiSEOSchema, str]:
        if dry_run or not self._get_api_key(db):
            seo = self._deterministic_seo(
                song_title,
                genre,
                mood,
                music_provider,
                commercial_use_allowed,
                license_reference,
                artwork_provider,
                channel_name,
            )
            return seo, ("dry_run_fixture" if dry_run else "offline_fallback_no_key")

        template = self._load_prompt("seo_prompt.txt")
        prompt = template.format(
            song_title=song_title,
            genre=genre,
            language=language,
            mood=mood,
            duration_seconds=duration_seconds,
            bpm=bpm,
            instruments=", ".join(instruments),
            music_provider=music_provider,
            commercial_use_allowed=commercial_use_allowed,
            license_reference=license_reference,
            artwork_provider=artwork_provider,
            channel_name=channel_name,
        )
        try:
            seo, model_name, _raw = self.generate_structured(
                db,
                prompt,
                GeminiSEOSchema,
                operation="generate_seo",
                workflow_run_id=workflow_run_id,
            )
            return seo, model_name
        except Exception as exc:
            log_execution(
                db,
                "gemini",
                f"Gemini SEO fallback triggered: {exc}",
                level="WARNING",
                workflow_run_id=workflow_run_id,
            )
            seo = self._deterministic_seo(
                song_title,
                genre,
                mood,
                music_provider,
                commercial_use_allowed,
                license_reference,
                artwork_provider,
                channel_name,
            )
            return seo, "offline_fallback_quota"

    def analyze_performance(
        self,
        db: Session,
        metrics: List[Dict[str, Any]],
        *,
        workflow_run_id: Optional[int] = None,
        dry_run: bool = False,
    ) -> tuple[GeminiAnalyticsInsightsSchema, str]:
        if dry_run or not self._get_api_key(db) or not metrics:
            genres = sorted({m.get("genre", "") for m in metrics if m.get("genre")})
            return (
                GeminiAnalyticsInsightsSchema(
                    summary=(
                        "No live YouTube analytics collected yet. Connect YouTube OAuth and publish videos to enable evidence-based insights."
                        if not metrics
                        else f"Collected {len(metrics)} analytics snapshot(s) locally (Gemini offline mode)."
                    ),
                    best_genres=genres[:3],
                    effective_title_patterns=[],
                    recommended_duration_seconds=180,
                    recommended_publish_time_ist="18:00",
                    underperforming_areas=["Collect more real channel watch-time data before adjusting strategy."],
                    next_concept_suggestions=[
                        "Atmospheric orchestral piano progression",
                        "High-tension dark fantasy percussion cue",
                        "Warm nocturnal lo-fi study beat",
                    ],
                ),
                "offline_summary",
            )

        template = self._load_prompt("analytics_prompt.txt")
        prompt = template.format(metrics_json=json.dumps(metrics[:25], default=str))
        try:
            res, model_name, _raw = self.generate_structured(
                db,
                prompt,
                GeminiAnalyticsInsightsSchema,
                operation="analyze_performance",
                workflow_run_id=workflow_run_id,
            )
            return res, model_name
        except Exception:
            return (
                GeminiAnalyticsInsightsSchema(
                    summary=f"Analyzed {len(metrics)} video snapshots using local rules (Gemini unavailable).",
                ),
                "offline_fallback_quota",
            )

    def _deterministic_concept(self, niche: str, recent_titles: List[str]) -> GeminiMusicConceptSchema:
        style_map = {
            "dark fantasy": ("Citadel of Ash", "Dark Fantasy", "Ominous, ancient, and soaring", 88, ["Cello", "War drums", "Pipe organ", "Distant choir"], "dark_fantasy", ["#0A0D14", "#2B1E3E", "#C87D32", "#E8DEC8"]),
            "lo-fi": ("Rain Over Neon Glass", "Lo-fi", "Warm, nostalgic, and calm", 76, ["Electric piano", "Vinyl crackle", "Soft drums", "Sub bass"], "lofi", ["#101829", "#283E5E", "#F0A868", "#F7E7CE"]),
            "cyberpunk": ("Midnight Circuit Pulse", "Cyberpunk Electronic", "Driving, nocturnal, and electric", 118, ["Analog synth bass", "Arpeggiator", "Punchy drums", "Pad"], "visualizer", ["#060914", "#182449", "#00E5FF", "#FF2E97"]),
            "piano": ("Silver Rain Nocturne", "Instrumental Piano", "Tender, reflective, and serene", 72, ["Grand piano", "Soft felt strings", "Ambient pad"], "cinematic", ["#0E1420", "#2A3950", "#A9C5E2", "#F4F6F9"]),
            "meditation": ("Whispering Pine Valley", "Meditation Ambient", "Peaceful, grounding, and airy", 60, ["Singing bowls", "Bamboo flute", "Nature pad"], "cinematic", ["#0C1C18", "#1F443A", "#89B6A5", "#EEF5F0"]),
            "gaming": ("Shattered Horizon Charge", "Gaming Battle", "Intense, heroic, and relentless", 136, ["Brass section", "Taiko drums", "Hybrid synths", "Strings"], "visualizer", ["#120B0E", "#4A1C24", "#FF7B2E", "#FFE7C2"]),
            "hindi": ("Khamosh Raatein", "Hindi Original", "Soulful, poetic, and yearning", 90, ["Acoustic guitar", "Bansuri flute", "Tabla groove", "Strings"], "lyrics", ["#160E1F", "#3A2347", "#E6A15C", "#FAF0E6"]),
        }
        ln = niche.lower()
        chosen = (
            "Echoes of Dawnlight",
            "Epic Cinematic",
            "Powerful, emotional, and triumphant",
            96,
            ["Piano", "Orchestral strings", "Cinematic drums", "Choir"],
            "cinematic",
            ["#0B1021", "#1E2F5B", "#D9A441", "#F2E9DC"],
        )
        for key, vals in style_map.items():
            if key in ln:
                chosen = vals
                break

        base_title, genre, mood, bpm, instruments, template, palette = chosen
        title = base_title
        if title in recent_titles:
            title = f"{base_title} II"
        language = "Hindi" if "hindi" in ln else ("English" if "english" in ln else "Instrumental")
        lyrics = (
            "[Verse 1]\nShadows fade along the quiet skyline\nEvery echo carries light across the stone\n"
            "[Chorus]\nRise through the storm, let the embers ignite\nCarry this melody into the night"
            if language == "English"
            else ""
        )
        return GeminiMusicConceptSchema(
            song_title=title,
            genre=genre,
            language=language,
            mood=mood,
            bpm=bpm,
            duration_seconds=180,
            lyrics=lyrics,
            instruments=instruments,
            music_prompt=(
                f"Original {genre.lower()} composition titled '{title}'. Mood: {mood}. "
                f"Tempo {bpm} BPM. Featuring {', '.join(instruments)}. "
                "Clean studio-grade mix, rich dynamics, gradual emotional build, satisfying outro."
            ),
            negative_music_prompt="clipping, distortion, silence, abrupt cut, low quality, muffled audio",
            poster_prompt=(
                f"Wide 16:9 original cinematic artwork inspired by {genre.lower()}, {mood.lower()}, "
                "dramatic volumetric light breaking over an expansive atmospheric landscape, "
                "highly detailed environment, deep contrast, filmic color grading, no text, no logos, no watermarks."
            ),
            negative_poster_prompt="watermark, logo, signature, random text, unwanted branding, blurry, low resolution, artifacts",
            color_palette=palette,
            video_effects=["slow_zoom", "particles", "fade_in_out", "minimal_title"],
            recommended_template=template,
            youtube_title=f"{title} | Original {genre} Music"[:95],
            youtube_description=(
                f"{title} is an original {genre.lower()} composition created with AI assistance for AutoTune AI Studio.\n\n"
                f"Mood: {mood}\nTempo: {bpm} BPM\n\n"
                "AI Disclosure: This music and visual artwork were created using AI tools."
            ),
            youtube_tags=[f"{genre.lower()} music", "original ai music", "instrumental soundtrack", "cinematic background music"],
            hashtags=[f"#{genre.replace(' ', '')}", "#OriginalMusic", "#AutoTuneAIStudio"],
            playlist_recommendation=f"{genre} Soundscapes",
            thumbnail_text=title.upper()[:22],
        )

    def _deterministic_poster_plan(self, song_title: str, genre: str, mood: str) -> GeminiPosterPlanSchema:
        lg = genre.lower()
        if "dark fantasy" in lg:
            scene = "gothic mountain citadel shrouded in misty twilight, distant glowing torchlight, stormy horizon"
            style = "Dark Fantasy"
            tmpl = "dark_fantasy"
            palette = ["#0A0D14", "#2B1E3E", "#C87D32", "#E8DEC8"]
        elif "lo-fi" in lg or "lofi" in lg:
            scene = "cozy attic studio overlooking a rainy night cityscape, warm desk lamp glow, reflections on wet window glass"
            style = "Cozy Lo-fi"
            tmpl = "lofi"
            palette = ["#101829", "#283E5E", "#F0A868", "#F7E7CE"]
        elif "cyberpunk" in lg or "electronic" in lg:
            scene = "futuristic neon skyline at midnight, rain-slick avenues reflecting cyan and magenta lights, atmospheric fog"
            style = "Cyberpunk Neon"
            tmpl = "visualizer"
            palette = ["#060914", "#182449", "#00E5FF", "#FF2E97"]
        elif "meditation" in lg or "ambient" in lg:
            scene = "serene misty pine valley and still mirror lake at sunrise, soft golden rays through morning fog"
            style = "Peaceful Ambient"
            tmpl = "cinematic"
            palette = ["#0C1C18", "#1F443A", "#89B6A5", "#EEF5F0"]
        elif "piano" in lg:
            scene = "solitary grand piano beside a tall moonlit window with gentle rain streaks and soft atmospheric haze"
            style = "Emotional Piano"
            tmpl = "cinematic"
            palette = ["#0E1420", "#2A3950", "#A9C5E2", "#F4F6F9"]
        elif "gaming" in lg:
            scene = "dramatic fantasy battlefield ridge at dusk with embers rising into swirling storm clouds"
            style = "Gaming Battle"
            tmpl = "visualizer"
            palette = ["#120B0E", "#4A1C24", "#FF7B2E", "#FFE7C2"]
        else:
            scene = "lone traveler standing above an expansive ancient mountain kingdom with golden sunbeams breaking storm clouds"
            style = "Epic Cinematic"
            tmpl = "cinematic"
            palette = ["#0B1021", "#1E2F5B", "#D9A441", "#F2E9DC"]

        return GeminiPosterPlanSchema(
            poster_prompt=(
                f"Widescreen 16:9 original cinematic artwork, {scene}, atmosphere reflecting {mood.lower()}, "
                "volumetric lighting, ultra detailed matte painting quality, balanced composition, no text, no logos, no watermarks."
            ),
            color_palette=palette,
            visual_style=style,
            recommended_template=tmpl,
            thumbnail_text=song_title.upper()[:20],
            rationale=f"Matched {style} scenery to {genre} mood '{mood}'.",
        )

    def _deterministic_seo(
        self,
        song_title: str,
        genre: str,
        mood: str,
        music_provider: str,
        commercial_use_allowed: bool,
        license_reference: str,
        artwork_provider: str,
        channel_name: str,
    ) -> GeminiSEOSchema:
        license_line = (
            f"License: {license_reference} (cleared for commercial use per provider terms)."
            if commercial_use_allowed and license_reference
            else "License: Non-commercial / verification pending. Not marketed as copyright-free."
        )
        disclosure = (
            f"AI Content Disclosure: Both the music ({music_provider}) and visual artwork ({artwork_provider}) "
            f"were created with AI assistance for {channel_name}."
        )
        desc = (
            f"Experience '{song_title}' — an original {genre.lower()} track crafted for deep listening, focus, and storytelling.\n\n"
            f"Mood: {mood}\n\n"
            f"Credits:\n- Music Generation: {music_provider}\n- Artwork: {artwork_provider}\n- Production: {channel_name}\n\n"
            f"{license_line}\n{disclosure}\n\n"
            f"#{genre.replace(' ', '')} #OriginalMusic #AutoTuneAIStudio"
        )
        return GeminiSEOSchema(
            youtube_title=f"{song_title} | Original {genre} Music"[:95],
            youtube_description=desc,
            youtube_tags=[f"{genre.lower()} music", "original music", "ai music studio", mood.split(",")[0].strip().lower()],
            hashtags=[f"#{genre.replace(' ', '')}", "#OriginalMusic", "#AutoTuneAIStudio"],
            playlist_recommendation=f"{genre} Collection",
            thumbnail_text=song_title.upper()[:20],
            ai_disclosure=disclosure,
        )
