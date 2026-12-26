"""Images of posts: only real raster images, re-encoded so that nothing but pixels survives."""

import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps

from apps.core.errors import APIError

# Telegram's limits for a photo (see `telegram`).
MAX_BYTES = 10 * 1024 * 1024
MAX_SIDES_SUM = 10_000
MAX_RATIO = 20
FORMATS = ("PNG", "JPEG", "WEBP")


@dataclass(frozen=True)
class Picture:
    data: bytes
    suffix: str
    content_type: str
    width: int
    height: int


def _invalid(message="Upload a PNG, JPEG or WebP image."):
    return APIError("invalid_image", message)


def _too_large():
    return APIError("file_too_large", "The image may be at most 10 MB.", 413)


def read(upload) -> Picture:
    if upload.size > MAX_BYTES:
        raise _too_large()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            upload.seek(0)
            with Image.open(upload, formats=FORMATS) as image:
                # The size comes from the header, before any pixel is decoded.
                width, height = image.size
                if width + height > MAX_SIDES_SUM:
                    raise _invalid("Width and height may add up to at most 10000 pixels.")
                if max(width, height) > MAX_RATIO * min(width, height):
                    raise _invalid("The longer side may be at most 20 times the shorter one.")
                if getattr(image, "n_frames", 1) > 1:
                    raise _invalid("An animation is not supported.")
                image.load()
                turned = ImageOps.exif_transpose(image)
                transparent = turned.mode in ("RGBA", "LA", "PA") or "transparency" in turned.info
                pixels = turned.convert("RGBA" if transparent else "RGB")
                clean = Image.new(pixels.mode, pixels.size)
                clean.paste(pixels)
                output = io.BytesIO()
                if transparent:
                    clean.save(output, "PNG")
                else:
                    clean.save(output, "JPEG", quality=90)
    except APIError:
        raise
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise _invalid() from None
    data = output.getvalue()
    if len(data) > MAX_BYTES:
        raise _too_large()
    suffix, kind = (".png", "image/png") if transparent else (".jpg", "image/jpeg")
    return Picture(data, suffix, kind, clean.width, clean.height)
