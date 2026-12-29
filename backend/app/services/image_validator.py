from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

import cv2
import numpy as np
from PIL import Image

SUSPICIOUS_WATERMARK_TERMS = (
    "shutterstock",
    "getty",
    "istock",
    "adobe stock",
    "dreamstime",
    "alamy",
    "watermark",
    "sample",
    "preview",
    "depositphotos",
    "123rf",
)


class ImageValidatorService:
    """Validates poster resolution, 16:9 aspect ratio, sharpness, exposure, and OCR watermark text."""

    def validate(
        self,
        image_path: Path,
        *,
        min_width: int = 1280,
        min_height: int = 720,
        check_ocr: bool = True,
    ) -> Dict[str, Any]:
        issues: List[str] = []
        if not image_path.is_file() or image_path.stat().st_size == 0:
            return {
                "passed": False,
                "score": 0.0,
                "width": 0,
                "height": 0,
                "issues": ["Image file missing or empty."],
                "ocr_text": "",
            }

        with Image.open(image_path) as img:
            width, height = img.size
            rgb = img.convert("RGB")
            arr = np.array(rgb)

        if width < min_width or height < min_height:
            issues.append(f"Resolution {width}x{height} below minimum {min_width}x{min_height}.")

        aspect = width / max(1, height)
        if abs(aspect - (16.0 / 9.0)) > 0.12:
            issues.append(f"Aspect ratio {aspect:.2f} deviates from 16:9 (1.78).")

        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        brightness = float(np.mean(gray))
        contrast = float(np.std(gray))

        if sharpness < 12.0:
            issues.append(f"Image may be overly blurry (Laplacian variance={sharpness:.1f}).")
        if brightness < 12.0:
            issues.append(f"Image is nearly black (mean brightness={brightness:.1f}).")
        elif brightness > 245.0:
            issues.append(f"Image is overexposed/white (mean brightness={brightness:.1f}).")
        if contrast < 10.0:
            issues.append(f"Image has very low contrast (std={contrast:.1f}).")

        ocr_text = ""
        if check_ocr:
            ocr_text = self._run_ocr_check(rgb)
            lower_ocr = ocr_text.lower()
            found_terms = [t for t in SUSPICIOUS_WATERMARK_TERMS if t in lower_ocr]
            if found_terms:
                issues.append(f"Possible watermark text detected via OCR: {', '.join(found_terms)}.")
            # Reject heavy unwanted random text in raw artwork
            alpha_words = re.findall(r"[A-Za-z]{4,}", ocr_text)
            if len(alpha_words) >= 6:
                issues.append(f"Unexpected visible text clutter detected ({len(alpha_words)} words).")

        score = 100.0
        score -= len(issues) * 20.0
        score = max(0.0, min(100.0, score + min(10.0, contrast / 8.0) - 5.0))

        return {
            "passed": len(issues) == 0,
            "score": round(score, 1),
            "width": width,
            "height": height,
            "aspect_ratio": round(aspect, 3),
            "sharpness": round(sharpness, 1),
            "brightness": round(brightness, 1),
            "contrast": round(contrast, 1),
            "ocr_text": ocr_text[:300],
            "issues": issues,
        }

    def _run_ocr_check(self, img: Image.Image) -> str:
        try:
            import pytesseract  # type: ignore

            return pytesseract.image_to_string(img, timeout=8) or ""
        except Exception:
            # Tesseract binary may not be installed on Windows PATH; skip cleanly without blocking
            return ""
