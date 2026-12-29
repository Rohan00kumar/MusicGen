from __future__ import annotations

from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from app.config import get_settings
from app.security import sanitize_filename

SYSTEM_FONT_CANDIDATES = [
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/calibrib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def _load_font(size: int, custom_dir: Optional[Path] = None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if custom_dir and custom_dir.is_dir():
        for ttf in sorted(custom_dir.glob("*.ttf")):
            try:
                return ImageFont.truetype(str(ttf), size=size)
            except Exception:
                continue
    for candidate in SYSTEM_FONT_CANDIDATES:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


class ThumbnailGeneratorService:
    """Generates YouTube-ready 1280x720 high-contrast thumbnails using Pillow."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def generate(
        self,
        poster_path: Path,
        *,
        title_text: str,
        channel_name: str = "AutoTune AI Studio",
        genre_badge: str = "",
        output_name: Optional[str] = None,
    ) -> Path:
        if not poster_path.is_file():
            raise FileNotFoundError(f"Poster image not found: {poster_path}")

        target_w, target_h = 1280, 720
        with Image.open(poster_path) as raw:
            img = raw.convert("RGB")
            src_w, src_h = img.size
            scale = max(target_w / src_w, target_h / src_h)
            img = img.resize((int(src_w * scale), int(src_h * scale)), Image.Resampling.LANCZOS)
            left = max(0, (img.size[0] - target_w) // 2)
            top = max(0, (img.size[1] - target_h) // 2)
            img = img.crop((left, top, left + target_w, top + target_h))

        # Slight punchy contrast/color boost for mobile readability
        img = ImageEnhance.Contrast(img).enhance(1.16)
        img = ImageEnhance.Color(img).enhance(1.12)

        # Bottom-weighted cinematic gradient scrim for crisp text legibility
        overlay = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        start_y = int(target_h * 0.42)
        span_y = max(1, target_h - start_y)
        for y in range(start_y, target_h):
            t = max(0.0, (y - start_y) / span_y)
            alpha = int(195 * (t ** 1.3))
            odraw.line([(0, y), (target_w, y)], fill=(5, 8, 18, min(220, alpha)))
        img = Image.alpha_composite(img.convert("RGBA"), overlay)
        draw = ImageDraw.Draw(img)

        fonts_dir = self.settings.assets_path / "fonts"
        title_font = _load_font(84, fonts_dir)
        sub_font = _load_font(28, fonts_dir)

        display_text = (title_text or "ORIGINAL MUSIC").strip().upper()[:30]
        margin_x = 64

        # Subtle genre pill badge
        if genre_badge:
            badge = genre_badge.strip().upper()[:24]
            bbox = draw.textbbox((0, 0), badge, font=sub_font)
            bw = bbox[2] - bbox[0] + 32
            bh = bbox[3] - bbox[1] + 18
            bx, by = margin_x, 52
            draw.rounded_rectangle((bx, by, bx + bw, by + bh), radius=10, fill=(217, 164, 65, 225))
            draw.text((bx + 16, by + 7), badge, font=sub_font, fill=(10, 14, 24, 255))

        # Wrap title text onto up to 2 lines cleanly
        words = display_text.split()
        lines = []
        current = ""
        for w in words:
            trial = f"{current} {w}".strip()
            tb = draw.textbbox((0, 0), trial, font=title_font)
            if tb[2] - tb[0] <= target_w - margin_x * 2 or not current:
                current = trial
            else:
                lines.append(current)
                current = w
        if current:
            lines.append(current)
        lines = lines[:2]

        y_cursor = target_h - 108 - (len(lines) - 1) * 94
        for line in lines:
            # Drop shadow
            draw.text((margin_x + 4, y_cursor + 4), line, font=title_font, fill=(0, 0, 0, 210))
            draw.text((margin_x, y_cursor), line, font=title_font, fill=(248, 245, 238, 255))
            y_cursor += 94

        # Subtle channel brand footer
        draw.text((margin_x, target_h - 58), channel_name.upper(), font=sub_font, fill=(217, 185, 110, 230))

        self.settings.ensure_directories()
        fname = f"{sanitize_filename(output_name or title_text)}_thumb.jpg"
        dest = self.settings.thumbnails_dir / fname
        rgb_final = img.convert("RGB")
        rgb_final.save(dest, "JPEG", quality=92, optimize=True)
        # Ensure YouTube 2 MB thumbnail limit
        if dest.stat().st_size > 2 * 1024 * 1024:
            rgb_final.save(dest, "JPEG", quality=80, optimize=True)
        return dest
