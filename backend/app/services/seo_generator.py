from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from app.models.entities import MusicConcept, MusicTrack, PosterAsset
from app.providers.gemini import GeminiProvider
from app.schemas.domain import GeminiSEOSchema
from app.services.settings_service import get_setting


class SEOGeneratorService:
    """Generates policy-compliant YouTube SEO metadata with accurate disclosures."""

    def __init__(self, gemini: Optional[GeminiProvider] = None) -> None:
        self.gemini = gemini or GeminiProvider()

    def generate(
        self,
        db: Session,
        *,
        concept: MusicConcept,
        track: MusicTrack,
        poster: Optional[PosterAsset],
        workflow_run_id: Optional[int] = None,
        dry_run: bool = False,
    ) -> GeminiSEOSchema:
        channel_name = get_setting(db, "CHANNEL_NAME", "AutoTune AI Studio")
        artwork_provider = poster.model_name if poster else "Local Artwork"
        seo, _model = self.gemini.generate_seo(
            db,
            song_title=concept.song_title,
            genre=concept.genre,
            language=concept.language,
            mood=concept.mood,
            duration_seconds=int(track.duration_seconds or concept.duration_seconds),
            bpm=concept.bpm,
            instruments=list(concept.instruments_json or []),
            music_provider=track.provider,
            commercial_use_allowed=bool(track.commercial_use_allowed),
            license_reference=track.license_reference,
            artwork_provider=artwork_provider,
            channel_name=channel_name,
            workflow_run_id=workflow_run_id,
            dry_run=dry_run,
        )

        # Compliance guardrail: strip misleading "copyright free" claims when rights don't back it
        desc = seo.youtube_description
        if not track.commercial_use_allowed:
            for phrase in ("copyright-free", "copyright free", "no copyright", "royalty-free", "royalty free"):
                desc = desc.replace(phrase, "non-commercial licensed").replace(phrase.title(), "Non-Commercial Licensed")
        if "ai" not in desc.lower() or "disclosure" not in desc.lower():
            desc = f"{desc.rstrip()}\n\n{seo.ai_disclosure}"

        seo.youtube_description = desc[:5000]
        seo.youtube_title = seo.youtube_title[:100]
        return seo
