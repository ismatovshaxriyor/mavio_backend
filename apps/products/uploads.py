"""Common checks of multipart uploads."""

from rest_framework.exceptions import ValidationError

from apps.core.errors import APIError

# Room for the multipart envelope and the other fields around the file.
ENVELOPE = 64 * 1024


def optional_file(request, max_bytes: int):
    """The `file` part or None, refused by size before parsing where the length is known."""
    too_large = APIError("file_too_large", "The file is too large.", 413)
    length = request.META.get("CONTENT_LENGTH") or "0"
    if length.isdigit() and int(length) > max_bytes + ENVELOPE:
        raise too_large
    upload = request.FILES.get("file")
    if upload is not None and upload.size > max_bytes:
        raise too_large
    return upload


def uploaded_file(request, max_bytes: int):
    upload = optional_file(request, max_bytes)
    if upload is None:
        raise ValidationError({"file": ["This field is required."]})
    return upload
