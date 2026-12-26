"""Idempotency-Key support. The record and the work commit together or not at all."""

import hashlib
import json
from datetime import timedelta

from django.core.files.uploadedfile import UploadedFile
from django.db import IntegrityError, transaction
from django.http import QueryDict
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.utils.encoders import JSONEncoder

from apps.core.errors import APIError
from apps.core.models import IdempotencyRecord

LIFETIME = timedelta(hours=24)
MAX_KEY_LENGTH = 200


def _payload(data):
    """The request body in a hashable form; an uploaded file counts by name and content."""
    if not isinstance(data, QueryDict):
        return data
    payload = {}
    for name, values in data.lists():
        payload[name] = [
            _fingerprint(value) if isinstance(value, UploadedFile) else value for value in values
        ]
    return payload


def _fingerprint(upload):
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    return [upload.name, digest.hexdigest()]


def idempotent(request, handler) -> Response:
    """Run `handler` once per user, endpoint and key; repeats get the stored response.

    Call it after the access checks, so a replay is never served to someone who lost access.
    """
    key = request.headers.get("Idempotency-Key")
    if key is None:
        return handler()
    if not 0 < len(key) <= MAX_KEY_LENGTH or not key.isprintable():
        raise APIError("validation_error", "Invalid Idempotency-Key header.")

    canonical = json.dumps(_payload(request.data), sort_keys=True, cls=JSONEncoder)
    request_hash = hashlib.sha256(canonical.encode()).hexdigest()
    scope = {"user": request.user, "endpoint": f"{request.method} {request.path}", "key": key}

    with transaction.atomic():
        IdempotencyRecord.objects.filter(**scope, created_at__lt=timezone.now() - LIFETIME).delete()
        try:
            # A concurrent request with the same key blocks here until the first one commits.
            with transaction.atomic():
                record = IdempotencyRecord.objects.create(**scope, request_hash=request_hash)
        except IntegrityError:
            record = IdempotencyRecord.objects.get(**scope)
            if record.request_hash != request_hash:
                raise APIError(
                    "idempotency_conflict",
                    "This Idempotency-Key was already used with a different request.",
                    status.HTTP_409_CONFLICT,
                ) from None
            return Response(record.response, status=record.status_code)
        response = handler()
        record.status_code = response.status_code
        record.response = json.loads(json.dumps(response.data, cls=JSONEncoder))
        record.save(update_fields=["status_code", "response", "updated_at"])
    return response
