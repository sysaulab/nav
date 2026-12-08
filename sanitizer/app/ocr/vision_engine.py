# app/ocr/vision_engine.py
"""app/ocr/vision_engine.py — Apple Vision (.accurate) OCR wrapper for macOS."""
from __future__ import annotations

import logging
import sys
from typing import Any

from app.ocr.engine import OcrDecodeError, OcrEngineError

log = logging.getLogger("sanitizer.ocr.vision")


def is_vision_available() -> bool:
    """True when running on macOS with Vision and Quartz PyObjC bindings."""
    if sys.platform != "darwin":
        return False
    try:
        import Quartz  # noqa: F401
        import Vision  # noqa: F401
        from Foundation import NSAutoreleasePool  # noqa: F401
        return True
    except ImportError:
        return False


class VisionOcrEngine:
    """Apple Vision text recognizer configured for VNRequestTextRecognitionLevelAccurate."""

    def __init__(self, *, uses_language_correction: bool = True) -> None:
        self.uses_language_correction = uses_language_correction

    def recognize(self, image_bytes: bytes) -> list[dict]:
        """Run Vision OCR on `image_bytes`.

        Returns list of dicts matching reconcile_ocr_lines():
          {"text": str, "confidence": float, "bbox": [x_min, y_min, x_max, y_max]}

        PyObjC can raise `objc.error`/`TypeError` from calls that are not
        documented to return an error tuple. Those are normalized to
        OcrEngineError so handlers quarantine the document instead of
        letting the exception escape as an HTTP 500.
        """
        if not image_bytes:
            raise OcrDecodeError("empty image payload")
        if not is_vision_available():
            raise OcrEngineError("Apple Vision bindings unavailable on this platform")

        try:
            return self._recognize(image_bytes)
        except (OcrDecodeError, OcrEngineError):
            raise
        except Exception as e:
            raise OcrEngineError(f"Vision OCR failed: {e}") from e

    def _recognize(self, image_bytes: bytes) -> list[dict]:
        from Foundation import NSAutoreleasePool, NSData
        import Quartz
        import Vision

        pool = NSAutoreleasePool.alloc().init()
        try:
            ns_data = NSData.dataWithBytes_length_(image_bytes, len(image_bytes))
            ci_image = Quartz.CIImage.imageWithData_(ns_data)
            if ci_image is None:
                raise OcrDecodeError("Vision/CIImage could not decode image bytes")

            extent = ci_image.extent()
            img_w = float(extent.size.width)
            img_h = float(extent.size.height)
            if img_w <= 0.0 or img_h <= 0.0:
                raise OcrDecodeError(f"invalid image dimensions: {img_w}x{img_h}")

            observations: list[Any] = []
            errors: list[Any] = []

            def _handler(request: Any, error: Any) -> None:
                if error is not None:
                    errors.append(error)
                    return
                results = request.results()
                if results:
                    observations.extend(results)

            request = Vision.VNRecognizeTextRequest.alloc().initWithCompletionHandler_(
                _handler
            )
            request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            request.setUsesLanguageCorrection_(self.uses_language_correction)

            handler = Vision.VNImageRequestHandler.alloc().initWithCIImage_options_(
                ci_image, None
            )
            ok, err = handler.performRequests_error_([request], None)
            if not ok or err is not None or errors:
                raise OcrEngineError(
                    f"Vision performRequests failed: err={err or errors}"
                )

            lines: list[dict] = []
            for obs in observations:
                candidates = obs.topCandidates_(1)
                if not candidates or len(candidates) == 0:
                    continue
                top = candidates[0]
                text = str(top.string() or "").strip()
                if not text:
                    continue

                conf = float(top.confidence())
                box = obs.boundingBox()  # normalized [0..1], origin bottom-left
                x_min = float(box.origin.x) * img_w
                x_max = float(box.origin.x + box.size.width) * img_w
                # Flip Y from bottom-left normalized to top-left pixel space
                y_min = (1.0 - float(box.origin.y + box.size.height)) * img_h
                y_max = (1.0 - float(box.origin.y)) * img_h

                lines.append({
                    "text": text,
                    "confidence": conf,
                    "bbox": [x_min, y_min, x_max, y_max],
                })

            log.debug("vision.recognized lines=%d size=%sx%s", len(lines), img_w, img_h)
            return lines
        finally:
            del pool


vision_ocr_engine = VisionOcrEngine()