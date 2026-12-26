"""Every change to product knowledge. All of them lock the product row (products.locking)."""

import hashlib
import unicodedata
import uuid
from contextlib import suppress
from datetime import timedelta

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.audit.models import Action
from apps.audit.services import record
from apps.core import files, ratelimit, safe_http
from apps.core.errors import APIError
from apps.intelligence import extract
from apps.intelligence.models import (
    Audience,
    AudienceKind,
    BrandGuideline,
    Competitor,
    ConflictStatus,
    Dismissal,
    Fact,
    FactConflict,
    FactKey,
    KnowledgeSource,
    Origin,
    Resolution,
    ReviewStatus,
    SourceStatus,
    SourceType,
)
from apps.intelligence.values import (
    MAX_ITEMS,
    clean_value,
    is_rejected,
    new_items,
    reject,
    same,
)
from apps.products.locking import lock_product, product_write

MAX_SOURCES = 50
MAX_NOTE = 50_000
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_FACTS = 200
MAX_AUDIENCES = 20
MAX_COMPETITORS = 30
SYNC_LIMIT_PER_HOUR = 30  # per product
USER_SYNC_LIMIT_PER_HOUR = 60  # across products and workspaces
STALE_SYNC = timedelta(minutes=15)


def _conflict(code, message):
    return APIError(code, message, status.HTTP_409_CONFLICT)


def _get(model, product, pk):
    row = model.objects.filter(pk=pk, product=product).first()
    if row is None:
        raise Http404
    return row


def _audit(product, action, target, label, summary, *, user, ip, metadata=None):
    record(
        product.workspace,
        action,
        actor=user,
        ip=ip,
        target=target,
        target_label=label,
        summary=summary,
        metadata=metadata,
        product=product,
    )


def _check_limit(model, product, limit, code, noun):
    if model.objects.filter(product=product).count() >= limit:
        raise _conflict(code, f"A product can have at most {limit} {noun}.")


# Sources


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def safe_file_name(name: str) -> str:
    """The uploaded name, fit to show and to put in a download header."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    kept = "".join(c for c in name if unicodedata.category(c)[0] != "C" and c not in '"<>:|?*;')
    return kept.strip(" .")[-200:] or "document"


def begin_sync(source):
    """Mark a new attempt, which replaces any running one. Call under the product lock."""
    source.status = SourceStatus.PROCESSING
    source.error_code = ""
    source.sync_id = uuid.uuid4()
    source.sync_started_at = timezone.now()


def _queue_sync(source, user):
    """Start a new attempt. Call under the product lock; the task runs after the commit."""
    from apps.intelligence.tasks import sync_source

    # Anyone can make more workspaces and products, so the person is limited too.
    ratelimit.hit("source-sync-user", str(user.pk), USER_SYNC_LIMIT_PER_HOUR, 60 * 60)
    ratelimit.hit("source-sync", str(source.product_id), SYNC_LIMIT_PER_HOUR, 60 * 60)
    begin_sync(source)
    arguments = str(source.pk), str(source.sync_id)
    # If the broker is down the attempt is failed later by fail_stale_syncs.
    transaction.on_commit(lambda: sync_source.delay(*arguments), robust=True)


def _check_url(url) -> str:
    try:
        return safe_http.parse_url(url).url
    except safe_http.FetchError as error:
        raise ValidationError({"url": [safe_http.MESSAGES[error.code]]}) from None


def _read_upload(upload) -> tuple[str, bytes]:
    content = upload.read(MAX_DOCUMENT_BYTES + 1)
    if len(content) > MAX_DOCUMENT_BYTES:
        raise APIError("file_too_large", "The file is too large.", 413)
    if extract.is_pdf(content[:5]):
        return ".pdf", content
    if content and extract.is_plain_text(content):
        return ".txt", content
    raise APIError("unsupported_file", "Upload a PDF, plain text or Markdown file.")


@files.discard_on_rollback()
def create_source(
    user, product_id, *, ip, type, label="", url="", text="", upload=None
) -> KnowledgeSource:
    with product_write(user, product_id, "content.edit") as product:
        _check_limit(KnowledgeSource, product, MAX_SOURCES, "source_limit_reached", "sources")
        source = KnowledgeSource(product=product, type=type, label=label)
        if type == SourceType.NOTE:
            source.text = text
            source.content_hash = _hash(text)
            source.status = SourceStatus.READY
            source.last_synced_at = timezone.now()
            source.label = label or text.strip().splitlines()[0][:80]
        elif type == SourceType.DOCUMENT:
            suffix, content = _read_upload(upload)
            source.file_name = safe_file_name(upload.name)
            source.file_size = len(content)
            source.label = label or source.file_name[:200]
            _queue_sync(source, user)
            source.file = files.save("documents", suffix, content)
        else:
            source.url = _check_url(url)
            source.label = label or source.url.partition("://")[2].rstrip("/")[:200]
            _queue_sync(source, user)
        source.save()
        _audit(
            product,
            Action.SOURCE_ADDED,
            source,
            source.label,
            f"Added a {type} source to {product.name}",
            user=user,
            ip=ip,
            metadata={"type": type},
        )
    return source


def update_source(user, product_id, source_id, *, label=None, text=None) -> KnowledgeSource:
    with product_write(user, product_id, "content.edit") as product:
        source = _get(KnowledgeSource, product, source_id)
        if text is not None and source.type != SourceType.NOTE:
            raise ValidationError({"text": ["Only the text of a note can be edited."]})
        if label is not None:
            source.label = label
        if text is not None and text != source.text:
            source.text = text
            source.content_hash = _hash(text)
            source.last_synced_at = timezone.now()
        source.save()
    return source


def resync_source(user, product_id, source_id) -> KnowledgeSource:
    with product_write(user, product_id, "content.edit") as product:
        source = _get(KnowledgeSource, product, source_id)
        if source.type == SourceType.NOTE:
            raise _conflict("not_syncable", "A note has nothing to read again.")
        if source.status == SourceStatus.PROCESSING:
            raise _conflict("sync_in_progress", "This source is being read already.")
        _queue_sync(source, user)
        source.save()
    return source


def delete_source(user, product_id, source_id, *, ip):
    with product_write(user, product_id, "content.edit") as product:
        source = _get(KnowledgeSource, product, source_id)
        FactConflict.objects.filter(source=source, status=ConflictStatus.OPEN).delete()
        # Confirmed facts stay; their source becomes null.
        Fact.objects.filter(source=source, status=ReviewStatus.NEEDS_REVIEW).delete()
        _audit(
            product,
            Action.SOURCE_REMOVED,
            source,
            source.label,
            f"Removed a {source.type} source from {product.name}",
            user=user,
            ip=ip,
            metadata={"type": source.type},
        )
        files.delete_on_commit(source.file)
        source.delete()


def stored_files(product) -> list[str]:
    return list(
        KnowledgeSource.objects.filter(product=product)
        .exclude(file="")
        .values_list("file", flat=True)
    )


def _fail(queryset, error_code):
    """End running attempts without touching the text they already have."""
    queryset.filter(status=SourceStatus.PROCESSING).update(
        status=SourceStatus.FAILED,
        error_code=error_code,
        sync_id=None,
        updated_at=timezone.now(),
    )


def cancel_syncs(product):
    """Call under the product lock."""
    _fail(KnowledgeSource.objects.filter(product=product), "product_archived")


def apply_sync(source_id, sync_id, result):
    """Write the outcome of an attempt, unless a newer one or a deletion has replaced it."""
    product_id = (
        KnowledgeSource.objects.filter(pk=source_id).values_list("product_id", flat=True).first()
    )
    if product_id is None:
        return
    with transaction.atomic():
        try:
            lock_product(product_id)
        except (Http404, APIError):
            return  # deleted or archived meanwhile; archiving ended the attempt itself
        source = KnowledgeSource.objects.filter(
            pk=source_id, sync_id=sync_id, status=SourceStatus.PROCESSING
        ).first()
        if source is None:
            return
        source.status = result.status
        source.error_code = result.error_code
        source.pages = result.pages
        source.sync_id = None
        if result.status != SourceStatus.FAILED:
            content_hash = _hash(result.text)
            if content_hash != source.content_hash:
                source.text = result.text
                source.content_hash = content_hash
            source.last_synced_at = timezone.now()
        source.save()


def fail_stale_syncs():
    """A worker that died must not leave a source processing for ever."""
    stale = KnowledgeSource.objects.filter(
        status=SourceStatus.PROCESSING, sync_started_at__lt=timezone.now() - STALE_SYNC
    )
    for product_id in set(stale.values_list("product_id", flat=True)):
        with suppress(Http404), transaction.atomic():  # deleted meanwhile
            lock_product(product_id, allow_archived=True)
            _fail(stale.filter(product_id=product_id), "sync_timeout")


# Facts


def _audit_confirmed(product, fact, *, user, ip):
    _audit(
        product,
        Action.FACT_CONFIRMED,
        fact,
        fact.label,
        f"Confirmed the fact {fact.label} of {product.name}",
        user=user,
        ip=ip,
        metadata={"fact": fact.key},
    )


def _confirm(fact, user):
    fact.status = ReviewStatus.CONFIRMED
    fact.confirmed_by = user
    fact.confirmed_at = timezone.now()


def _check_version(fact, version):
    if fact.version != version:
        raise _conflict("version_conflict", "This fact changed meanwhile. Reload it.")


def _close_if_agreeing(fact):
    """An open conflict whose value the fact now has is no longer a question."""
    for conflict in FactConflict.objects.filter(fact=fact, status=ConflictStatus.OPEN):
        if same(conflict.detected_value, fact.value):
            conflict.delete()


def create_fact(user, product_id, *, ip, key, value, label="") -> Fact:
    with product_write(user, product_id, "content.edit") as product:
        _check_limit(Fact, product, MAX_FACTS, "fact_limit_reached", "facts")
        if key != FactKey.OTHER and Fact.objects.filter(product=product, key=key).exists():
            raise _conflict("fact_exists", "This product already has that fact. Edit it instead.")
        fact = Fact(
            product=product,
            key=key,
            label=label or FactKey(key).label,
            value=clean_value(key, value),
            origin=Origin.USER,
        )
        _confirm(fact, user)
        fact.save()
        _audit_confirmed(product, fact, user=user, ip=ip)
    return fact


def update_fact(user, product_id, fact_id, *, ip, version, value=None, label=None) -> Fact:
    with product_write(user, product_id, "content.edit") as product:
        fact = _get(Fact, product, fact_id)
        _check_version(fact, version)
        if value is None and label is None:
            return fact
        changed = False
        if value is not None:
            value = clean_value(fact.key, value)
            if not same(value, fact.value):
                reject(fact, fact.value)
                # The evidence spoke for the old value.
                fact.source = None
                fact.evidence_url = fact.evidence_quote = ""
            changed = value != fact.value
            fact.value = value
        if label is not None and label != fact.label:
            fact.label = label
            changed = True
        newly_confirmed = changed or fact.status != ReviewStatus.CONFIRMED
        if newly_confirmed:
            fact.version += 1
            fact.origin = Origin.USER
            _confirm(fact, user)
            fact.save()
            _close_if_agreeing(fact)
            _audit_confirmed(product, fact, user=user, ip=ip)
    return fact


def confirm_fact(user, product_id, fact_id, *, ip, version) -> Fact:
    """Confirm the value the person saw. Confirming twice changes nothing."""
    with product_write(user, product_id, "content.edit") as product:
        fact = _get(Fact, product, fact_id)
        _check_version(fact, version)
        if fact.status != ReviewStatus.CONFIRMED:
            _confirm(fact, user)
            fact.save()
            _audit_confirmed(product, fact, user=user, ip=ip)
    return fact


def delete_fact(user, product_id, fact_id):
    with product_write(user, product_id, "content.edit") as product:
        fact = _get(Fact, product, fact_id)
        # Refusing a detected value: it is not proposed again.
        if fact.status != ReviewStatus.CONFIRMED and fact.origin != Origin.USER:
            dismiss(product, fact.key, fact.value)
        fact.delete()


def _digest(value) -> str:
    text = " ".join(" ".join(value) if isinstance(value, list) else value.split())
    return _hash(" ".join(text.split()).casefold())


def dismiss(product, kind, value) -> None:
    """Remember a detected suggestion that a person dropped."""
    Dismissal.objects.get_or_create(product=product, kind=kind, digest=_digest(value))


def is_dismissed(product, kind, value) -> bool:
    return Dismissal.objects.filter(product=product, kind=kind, digest=_digest(value)).exists()


@transaction.atomic
def propose_fact(
    product, key, value, origin, source=None, evidence_url="", *, label="", evidence_quote=""
) -> Fact | None:
    """The only way a detected value enters the knowledge base.

    It never changes a confirmed fact: a different value becomes a conflict for a person to
    resolve. `label` identifies facts of the key "other". A value a person dropped is ignored.
    """
    product = lock_product(product.pk)
    if key not in FactKey.values:
        raise ValidationError({"key": ["Unknown fact."]})
    if origin not in (Origin.SOURCE, Origin.AI):
        raise ValueError("A detected value comes from a source or from AI.")
    if source is not None and source.product_id != product.pk:
        raise ValueError("The source belongs to another product.")
    if key == FactKey.OTHER and not label:
        raise ValidationError({"label": ["This field is required."]})
    value = clean_value(key, value)
    label = (label or FactKey(key).label)[:120]
    evidence_url = evidence_url[:2000]

    matches = Fact.objects.filter(product=product, key=key)
    if key == FactKey.OTHER:
        matches = matches.filter(label=label)
    fact = matches.order_by("created_at").first()
    evidence_quote = evidence_quote[:300]
    if (fact is None or fact.status != ReviewStatus.CONFIRMED) and is_dismissed(
        product, key, value
    ):
        return fact
    if fact is None:
        _check_limit(Fact, product, MAX_FACTS, "fact_limit_reached", "facts")
        return Fact.objects.create(
            product=product,
            key=key,
            label=label,
            value=value,
            origin=origin,
            status=ReviewStatus.NEEDS_REVIEW,
            source=source,
            evidence_url=evidence_url,
            evidence_quote=evidence_quote,
        )
    if fact.status != ReviewStatus.CONFIRMED:
        if is_rejected(fact, value):
            return fact
        if not same(value, fact.value):
            fact.value = value
            fact.version += 1
        fact.origin = origin
        fact.source = source
        fact.evidence_url = evidence_url
        fact.evidence_quote = evidence_quote
        fact.save()
        _close_if_agreeing(fact)
        return fact

    if key == FactKey.LIMITATIONS:
        # A caution is never dropped by accepting what was detected: the new ones are added.
        added = new_items(fact, value)
        value = [*fact.value, *added][:MAX_ITEMS] if added else fact.value
    open_conflict = FactConflict.objects.filter(fact=fact, status=ConflictStatus.OPEN).first()
    if same(value, fact.value) or is_rejected(fact, value):
        # The source that disagreed no longer says what the conflict asks about.
        if open_conflict and source and open_conflict.source_id == source.pk:
            open_conflict.delete()
    else:
        conflict = open_conflict or FactConflict(product=product, fact=fact)
        if open_conflict is None or not same(value, conflict.detected_value):
            conflict.detected_value = value
            conflict.detected_at = timezone.now()
            conflict.origin = origin
            conflict.source = source
            conflict.evidence_url = evidence_url
            conflict.evidence_quote = evidence_quote
            conflict.save()
    return fact


@transaction.atomic
def propose_alternative(product, fact, value, source, evidence_url="", evidence_quote="") -> bool:
    """Another value that a source states for `fact`, shown to the reviewer beside the chosen one.
    Returns whether it waits for them. A fact holds one open conflict; an earlier one stays."""
    lock_product(product.pk)
    value = clean_value(fact.key, value)
    if same(value, fact.value) or is_rejected(fact, value):
        return False
    if FactConflict.objects.filter(fact=fact, status=ConflictStatus.OPEN).exists():
        return False
    FactConflict.objects.create(
        product=fact.product,
        fact=fact,
        detected_value=value,
        origin=Origin.SOURCE,
        source=source,
        evidence_url=evidence_url[:2000],
        evidence_quote=evidence_quote[:300],
    )
    return True


def resolve_conflict(
    user, product_id, conflict_id, *, ip, resolution, version=None
) -> FactConflict:
    with product_write(user, product_id, "content.edit") as product:
        conflict = _get(FactConflict, product, conflict_id)
        if conflict.status != ConflictStatus.OPEN:
            raise _conflict("conflict_resolved", "This conflict is already resolved.")
        fact = conflict.fact
        if resolution == Resolution.ACCEPT:
            if version is None:
                raise ValidationError({"version": ["This field is required to accept."]})
            _check_version(fact, version)
            reject(fact, fact.value)
            fact.value = conflict.detected_value
            fact.origin = conflict.origin
            fact.source = conflict.source
            fact.evidence_url = conflict.evidence_url
            fact.evidence_quote = conflict.evidence_quote
            fact.version += 1
            _confirm(fact, user)
        else:
            reject(fact, conflict.detected_value)
        fact.save()
        conflict.status = ConflictStatus.RESOLVED
        conflict.resolution = resolution
        conflict.resolved_by = user
        conflict.resolved_at = timezone.now()
        conflict.save()
        _audit(
            product,
            Action.CONFLICT_RESOLVED,
            conflict,
            fact.label,
            f"Resolved a conflict on {fact.label}: "
            + ("accepted the new value" if resolution == Resolution.ACCEPT else "kept the old"),
            user=user,
            ip=ip,
            metadata={"fact": fact.key, "resolution": resolution},
        )
    return conflict


# Audience and competitors


def _take_primary(product, audience):
    """Call before a person's segment is saved. A suggestion nobody has accepted does not hold
    the place; a confirmed primary segment does."""
    if audience.kind != AudienceKind.PRIMARY:
        return
    primary = Audience.objects.filter(product=product, kind=AudienceKind.PRIMARY).exclude(
        pk=audience.pk
    )
    primary.filter(origin=Origin.AI, status=ReviewStatus.NEEDS_REVIEW).update(
        kind=AudienceKind.SECONDARY, updated_at=timezone.now()
    )
    if primary.exists():
        raise _conflict("primary_audience_exists", "There is a primary segment already.")


def create_audience(user, product_id, **fields) -> Audience:
    with product_write(user, product_id, "content.edit") as product:
        _check_limit(Audience, product, MAX_AUDIENCES, "audience_limit_reached", "segments")
        audience = Audience(
            product=product, origin=Origin.USER, status=ReviewStatus.CONFIRMED, **fields
        )
        _take_primary(product, audience)
        audience.save()
    return audience


def update_audience(user, product_id, audience_id, **fields) -> Audience:
    with product_write(user, product_id, "content.edit") as product:
        audience = _get(Audience, product, audience_id)
        for name, value in fields.items():
            setattr(audience, name, value)
        _take_primary(product, audience)
        # A person has looked at it now.
        audience.origin = Origin.USER
        audience.status = ReviewStatus.CONFIRMED
        audience.save()
    return audience


def delete_audience(user, product_id, audience_id):
    with product_write(user, product_id, "content.edit") as product:
        audience = _get(Audience, product, audience_id)
        if audience.origin == Origin.AI and audience.status != ReviewStatus.CONFIRMED:
            dismiss(product, "audience", audience.name)
        audience.delete()


def create_competitor(user, product_id, **fields) -> Competitor:
    with product_write(user, product_id, "content.edit") as product:
        _check_limit(
            Competitor, product, MAX_COMPETITORS, "competitor_limit_reached", "competitors"
        )
        return Competitor.objects.create(product=product, **fields)


def update_competitor(user, product_id, competitor_id, **fields) -> Competitor:
    with product_write(user, product_id, "content.edit") as product:
        competitor = _get(Competitor, product, competitor_id)
        for name, value in fields.items():
            setattr(competitor, name, value)
        competitor.save()
    return competitor


def delete_competitor(user, product_id, competitor_id):
    with product_write(user, product_id, "content.edit") as product:
        competitor = _get(Competitor, product, competitor_id)
        if competitor.origin == Origin.AI:
            dismiss(product, "competitor", competitor.name)
        competitor.delete()


# Brand


def set_brand(user, product_id, *, ip, **fields) -> BrandGuideline:
    with product_write(user, product_id, "content.edit") as product:
        brand = BrandGuideline.objects.filter(product=product).first()
        brand = brand or BrandGuideline(product=product)
        changed = sorted(name for name, value in fields.items() if getattr(brand, name) != value)
        if changed:
            for name in changed:
                setattr(brand, name, fields[name])
            brand.save()
            _audit(
                product,
                Action.BRAND_CHANGED,
                brand,
                product.name,
                f"Changed the brand guidelines of {product.name}",
                user=user,
                ip=ip,
                metadata={"fields": changed},
            )
    return brand
