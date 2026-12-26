"""Product icons: only real raster images, re-encoded so nothing else of the upload survives."""

import io
import warnings

from PIL import Image, ImageOps

from apps.core.errors import APIError

MAX_BYTES = 1024 * 1024
MAX_SIDE = 2048
ICON_SIDE = 256
FORMATS = ("PNG", "JPEG", "WEBP")


def to_icon(upload) -> bytes:
    """A PNG of at most 256x256 made from the upload's pixels."""
    if upload.size > MAX_BYTES:
        raise APIError("file_too_large", "The icon may be at most 1 MB.", 413)
    invalid = APIError("invalid_image", "Upload a PNG, JPEG or WebP image.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            upload.seek(0)
            with Image.open(upload, formats=FORMATS) as image:
                # The size comes from the header, before any pixel is decoded.
                if max(image.size) > MAX_SIDE:
                    raise APIError("invalid_image", "The image may be at most 2048x2048 pixels.")
                image.load()
                icon = ImageOps.exif_transpose(image).convert("RGBA")
                icon.thumbnail((ICON_SIDE, ICON_SIDE))
                clean = Image.new("RGBA", icon.size)
                clean.paste(icon)
                output = io.BytesIO()
                clean.save(output, "PNG")
    except APIError:
        raise
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise invalid from None
    return output.getvalue()
