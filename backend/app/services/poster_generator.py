from __future__ import annotations

import math
import random
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter
from sqlalchemy.orm import Session

from app.config import get_settings
from app.logging_utils import log_execution
from app.models.entities import MusicTrack, PosterAsset
from app.providers.comfyui import ComfyUIProvider, ComfyUIUnavailableError
from app.security import sanitize_filename, sha256_file
from app.services.image_validator import ImageValidatorService
from app.services.license_validator import LicenseValidatorService
from app.services.settings_service import get_setting


def _hex_to_rgb(hex_color: str, fallback: Tuple[int, int, int] = (20, 32, 60)) -> Tuple[int, int, int]:
    h = hex_color.strip().lstrip("#")
    if len(h) == 6:
        try:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        except ValueError:
            pass
    return fallback


def generate_procedural_fixture_poster(
    dest: Path,
    *,
    palette: Optional[List[str]] = None,
    width: int = 1920,
    height: int = 1080,
    seed: int = 42,
) -> Path:
    """
    Create a crisp, text-free 16:9 atmospheric gradient landscape strictly for
    dry-run testing or local preview when ComfyUI is offline. Always flagged as
    is_dry_run_fixture=True so it is never passed off as AI-generated artwork.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    colors = palette or ["#0B1021", "#1E2F5B", "#D9A441", "#F2E9DC"]
    c0 = _hex_to_rgb(colors[0], (11, 16, 33))
    c1 = _hex_to_rgb(colors[1] if len(colors) > 1 else colors[0], (30, 47, 91))
    c2 = _hex_to_rgb(colors[2] if len(colors) > 2 else colors[-1], (217, 164, 65))
    c3 = _hex_to_rgb(colors[3] if len(colors) > 3 else "#F2E9DC", (242, 233, 220))

    img = Image.new("RGB", (width, height), c0)
    draw = ImageDraw.Draw(img)

    # Vertical sky gradient
    for y in range(height):
        t = y / max(1, height - 1)
        if t < 0.6:
            u = t / 0.6
            col = tuple(int(c0[i] + (c1[i] - c0[i]) * u) for i in range(3))
        else:
            u = (t - 0.6) / 0.4
            col = tuple(int(c1[i] + (c2[i] - c1[i]) * u * 0.55) for i in range(3))
        draw.line([(0, y), (width, y)], fill=col)

    # Volumetric sun / light orb
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    cx = int(width * rng.uniform(0.38, 0.62))
    cy = int(height * rng.uniform(0.42, 0.56))
    for r in range(520, 40, -24):
        alpha = int(14 * (1.0 - r / 540.0) + 4)
        col = c2 if r > 220 else c3
        gdraw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(col[0], col[1], col[2], alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=18))
    img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
    draw = ImageDraw.Draw(img)

    # Subtle stars in upper sky
    for _ in range(160):
        sx = rng.randint(0, width - 1)
        sy = rng.randint(0, int(height * 0.55))
        sr = rng.choice([1, 1, 1, 2])
        draw.ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=(235, 240, 255))

    # Layered atmospheric mountain silhouettes for depth & sharpness
    for layer_idx in range(4):
        base_y = int(height * (0.58 + layer_idx * 0.095))
        amp = int(height * (0.14 - layer_idx * 0.02))
        freq = 0.0022 + layer_idx * 0.0011
        phase = rng.uniform(0, math.pi * 2)
        shade_factor = 0.85 - layer_idx * 0.22
        ridge_col = tuple(max(4, int(c0[i] * (0.4 + shade_factor) + c1[i] * shade_factor * 0.45)) for i in range(3))
        points = [(0, height)]
        for x in range(0, width + 16, 16):
            noise = (
                math.sin(x * freq + phase) * amp
                + math.sin(x * freq * 2.3 + phase * 1.7) * (amp * 0.35)
                + math.cos(x * freq * 5.1 + phase * 0.6) * (amp * 0.14)
            )
            points.append((x, int(base_y - abs(noise) * 0.85)))
        points.append((width, height))
        draw.polygon(points, fill=ridge_col)

    # Subtle mist horizon band
    mist = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    mdraw = ImageDraw.Draw(mist)
    for y in range(int(height * 0.54), int(height * 0.78)):
        alpha = int(28 * math.sin(math.pi * (y - height * 0.54) / (height * 0.24)))
        mdraw.line([(0, y), (width, y)], fill=(c3[0], c3[1], c3[2], max(0, alpha)))
    img = Image.alpha_composite(img.convert("RGBA"), mist).convert("RGB")

    # Crisp edge accent highlights along horizon
    img.save(dest, "PNG", optimize=True)
    return dest


class PosterGeneratorService:
    """Generates and validates 1920x1080 cinematic posters via ComfyUI (FLUX.1 Schnell -> SDXL fallback)."""

    def __init__(
        self,
        comfyui: Optional[ComfyUIProvider] = None,
        validator: Optional[ImageValidatorService] = None,
        license_validator: Optional[LicenseValidatorService] = None,
    ) -> None:
        self.settings = get_settings()
        self.comfyui = comfyui or ComfyUIProvider()
        self.validator = validator or ImageValidatorService()
        self.license_validator = license_validator or LicenseValidatorService()

    def generate_poster(
        self,
        db: Session,
        *,
        song_title: str,
        prompt: str,
        negative_prompt: str,
        visual_style: str = "Epic Cinematic",
        palette: Optional[List[str]] = None,
        track: Optional[MusicTrack] = None,
        workflow_run_id: Optional[int] = None,
        dry_run: bool = False,
        max_attempts: int = 2,
    ) -> PosterAsset:
        self.settings.ensure_directories()

        if dry_run:
            dest = self.settings.posters_dir / f"DRYRUN_{sanitize_filename(song_title)}_poster.png"
            generate_procedural_fixture_poster(dest, palette=palette, width=1920, height=1080)
            val = self.validator.validate(dest, check_ocr=False)
            asset = PosterAsset(
                workflow_run_id=workflow_run_id,
                track_id=track.id if track else None,
                provider="local_fixture",
                model_name="Procedural Dry-Run Fixture",
                prompt=prompt,
                negative_prompt=negative_prompt,
                visual_style=visual_style,
                image_path=str(dest),
                width=val["width"],
                height=val["height"],
                file_size_bytes=dest.stat().st_size,
                content_hash=sha256_file(dest),
                quality_score=val["score"],
                validation_passed=val["passed"],
                validation_issues_json=val["issues"],
                ocr_detected_text="",
                is_dry_run_fixture=True,
                license_reference="internal://dry-run-fixture",
                commercial_use_allowed=False,
            )
            db.add(asset)
            db.flush()
            self.license_validator.record_poster_license(db, asset, notes="Dry-run procedural poster fixture.")
            log_execution(db, "poster_generator", f"Generated DRY-RUN fixture poster '{dest.name}' ({val['width']}x{val['height']}, score={val['score']}).", workflow_run_id=workflow_run_id)
            return asset

        primary_wf = get_setting(db, "COMFYUI_DEFAULT_WORKFLOW", "flux1_schnell")
        fallback_wf = get_setting(db, "COMFYUI_FALLBACK_WORKFLOW", "sd_xl_base")
        workflows = [primary_wf]
        if fallback_wf and fallback_wf != primary_wf:
            workflows.append(fallback_wf)

        last_err: Optional[str] = None
        for wf in workflows:
            for attempt in range(1, max_attempts + 1):
                try:
                    res = self.comfyui.generate(
                        db,
                        song_title=song_title,
                        prompt=prompt,
                        negative_prompt=negative_prompt,
                        workflow_type=wf,
                        workflow_run_id=workflow_run_id,
                    )
                    raw_path = Path(res["image_path"])
                    upscaled = self._upscale_to_1080p(raw_path)
                    val = self.validator.validate(upscaled, check_ocr=True)
                    asset = PosterAsset(
                        workflow_run_id=workflow_run_id,
                        track_id=track.id if track else None,
                        provider=res["provider"],
                        model_name=res["model_name"],
                        prompt=prompt,
                        negative_prompt=negative_prompt,
                        visual_style=visual_style,
                        image_path=str(upscaled),
                        width=val["width"],
                        height=val["height"],
                        file_size_bytes=upscaled.stat().st_size,
                        content_hash=sha256_file(upscaled),
                        quality_score=val["score"],
                        validation_passed=val["passed"],
                        validation_issues_json=val["issues"],
                        ocr_detected_text=val["ocr_text"],
                        is_dry_run_fixture=False,
                        license_reference=res["license_reference"],
                        commercial_use_allowed=res["commercial_use_allowed"],
                    )
                    db.add(asset)
                    db.flush()
                    self.license_validator.record_poster_license(db, asset, notes=f"Attempt {attempt} with {wf}")
                    if val["passed"]:
                        log_execution(db, "poster_generator", f"Poster validated ({res['model_name']}, score={val['score']}).", workflow_run_id=workflow_run_id)
                        return asset
                    log_execution(
                        db,
                        "poster_generator",
                        f"Poster attempt {attempt} rejected ({'; '.join(val['issues'])}); regenerating.",
                        level="WARNING",
                        workflow_run_id=workflow_run_id,
                    )
                    last_err = "; ".join(val["issues"])
                except ComfyUIUnavailableError as exc:
                    last_err = str(exc)
                    log_execution(db, "poster_generator", f"ComfyUI ({wf}) unavailable: {exc}", level="WARNING", workflow_run_id=workflow_run_id)
                    break

        raise RuntimeError(
            f"ComfyUI poster generation unavailable or failed validation: {last_err}. "
            "Start local ComfyUI with FLUX.1-schnell (Apache 2.0) or SDXL, or run in dry_run mode for testing."
        )

    def _upscale_to_1080p(self, image_path: Path) -> Path:
        with Image.open(image_path) as img:
            if img.size[0] >= 1920 and img.size[1] >= 1080:
                return image_path
            target_w, target_h = 1920, 1080
            src_w, src_h = img.size
            scale = max(target_w / src_w, target_h / src_h)
            resized = img.convert("RGB").resize((int(src_w * scale), int(src_h * scale)), Image.Resampling.LANCZOS)
            left = max(0, (resized.size[0] - target_w) // 2)
            top = max(0, (resized.size[1] - target_h) // 2)
            cropped = resized.crop((left, top, left + target_w, top + target_h))
            cropped.save(image_path, "PNG", optimize=True)
        return image_path
