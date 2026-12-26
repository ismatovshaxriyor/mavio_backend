"""Builders for products and their knowledge."""

import io
import secrets
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from apps.agent.models import AgentRun
from apps.chat.models import Conversation, Message, Proposal
from apps.content import drafts as content_drafts
from apps.content.models import Approval, ContentImage, ContentImageProposal, ContentSuggestion
from apps.core import crypto, files
from apps.integrations.models import TelegramConnection
from apps.intelligence.models import (
    Audience,
    Competitor,
    Fact,
    FactConflict,
    KnowledgeSource,
)
from apps.publishing.models import Publication
from apps.reports.models import (
    Goal,
    KpiEntry,
    Recommendation,
    ReportSummary,
    WeeklyReport,
)
from apps.strategy import drafts, plan_content, plan_drafts
from apps.strategy.models import SectionSuggestion
from apps.tasks.models import Task
from apps.tracking.models import TrackedLink

P = "api/v1/products/<uuid:product_id>"

GOAL = {
    "objective": "grow_signups",
    "kpi": "tracked_clicks",
    "target": 250,
    "cadence": "weekly",
    "timeframe": "90_days",
}


def image_bytes(size=(64, 64), format="PNG") -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, "navy").save(output, format)
    return output.getvalue()


def png_upload(size=(64, 64), name="icon.png"):
    return SimpleUploadedFile(name, image_bytes(size), content_type="image/png")


def text_upload(content=b"Release notes made from pull requests.", name="notes.txt"):
    return SimpleUploadedFile(name, content, content_type="text/plain")


def pdf_bytes(text="Hello from a document") -> bytes:
    """A one-page PDF with real text."""
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (
        len(objects) + 1,
        start,
    )
    return bytes(output)


def make_source(product, **fields) -> KnowledgeSource:
    values = {"type": "note", "label": "Notes", "text": "Some notes", "status": "ready"}
    return KnowledgeSource.objects.create(product=product, **{**values, **fields})


BOT_TOKEN = "123456789:AAHfakeTOKENfakeTOKENfakeTOKEN-abc_1"
CHANNEL_ID = -1001234567890


def connect_channel(product, **fields) -> TelegramConnection:
    """A connected channel, written directly: for tests that are not about connecting."""
    values = {
        "status": "connected",
        "token_encrypted": crypto.encrypt(BOT_TOKEN),
        "token_hint": crypto.mask(BOT_TOKEN),
        "bot_id": 123456789,
        "bot_username": "mavio_test_bot",
        "bot_name": "Test bot",
        "channel_id": CHANNEL_ID,
        "channel_title": "Test channel",
        "channel_username": "test_channel",
        **fields,
    }
    return TelegramConnection.objects.get_or_create(product=product, defaults=values)[0]


def make_fact(product, **fields) -> Fact:
    values = {
        "key": "product_summary",
        "label": "Product summary",
        "value": "A toolkit",
        "origin": "user",
        "status": "confirmed",
    }
    return Fact.objects.create(product=product, **{**values, **fields})


def stored_document() -> str:
    with files.discard_on_rollback():
        return files.save("documents", ".txt", b"Some notes")


def make_run(product, **fields) -> AgentRun:
    """A stored run, without stages or a worker."""
    now = timezone.now()
    number = AgentRun.objects.filter(product=product).count() + 1
    values = {
        "operation": "analyze_product",
        "title": f"Analyze {product.name}",
        "trigger": "manual",
        "status": "queued",
        "number": number,
        "ref": f"run_lk_{number:04d}",
        "prompt_version": 1,
        "queued_at": now,
        "dispatched_at": now,
    }
    return AgentRun.objects.create(
        workspace=product.workspace, product=product, **{**values, **fields}
    )


def fill_product(product) -> dict:
    """One object of every kind; returns the ids the routes of a product need."""
    source = make_source(
        product,
        type="document",
        file=stored_document(),
        file_name="notes.txt",
        file_size=10,
    )
    fact = make_fact(product, source=source)
    conflict = FactConflict.objects.create(
        product=product, fact=fact, detected_value="Another toolkit", origin="source"
    )
    audience = Audience.objects.create(
        product=product, kind="primary", name="Founders", origin="user", status="confirmed"
    )
    competitor = Competitor.objects.create(product=product, name="Beamer")
    goal = Goal.objects.create(product=product, **GOAL)
    entry = KpiEntry.objects.create(
        goal=goal, value=1, day=date(2026, 1, 5), recorded_by_name="Owner"
    )
    report = WeeklyReport.objects.create(
        product=product,
        week_start=date(2026, 1, 5),
        version=1,
        data={
            "week_start": "2026-01-05",
            "week_end": "2026-01-11",
            "time_zone": "UTC",
            "plan": None,
            "overview": {"metrics": []},
            "content": {"posts": []},
            "execution": {"bottlenecks": []},
            "goals": [],
            "definitions": [],
        },
        created_by_name="Owner",
    )
    run = make_run(product, status="completed")
    version = drafts.create(
        product,
        content={},
        author="person",
        created_by_name="Owner",
        change_summary="Written by hand",
    )
    suggestion = SectionSuggestion.objects.create(
        product=product, version=version, section="direction", instructions="Shorter", base={}
    )
    plan = plan_drafts.create(
        product,
        drafts.create(
            product,
            content={"period": {"starts_on": "2027-01-04", "ends_on": "2027-02-02"}},
            author="person",
            created_by_name="Owner",
        ),
        date(2027, 1, 4),
        plan_content.clean({"title": "Week 1"}),
        author="person",
        created_by_name="Owner",
    )
    task = Task.objects.create(
        product=product,
        number=1,
        title="A task",
        type="research",
        assignee_type="user",
        created_by_name="Owner",
    )
    content = content_drafts.create(
        product,
        title="A post",
        body="Read the changelog.",
        language="en-US",
        author="person",
        created_by_name="Owner",
        source="manual",
    )
    with files.discard_on_rollback():
        stored = files.save("content", ".png", image_bytes((8, 8)))
    image = ContentImage.objects.create(
        content=content,
        file=stored,
        sha256="0" * 64,
        content_type="image/png",
        width=8,
        height=8,
        size=1,
    )
    content_drafts.add(
        content,
        content.versions.get(),
        author="person",
        created_by_name="Owner",
        source="image",
        image=image,
    )
    picture = ContentImageProposal.objects.create(
        content=content,
        base_version=2,
        language="en-US",
        status="ready",
        image=image,
        requested_by_name="Owner",
    )
    revision = ContentSuggestion.objects.create(
        content=content, base_version=2, instructions="Shorter"
    )
    post_version = content.versions.order_by("-number").first()
    approval = Approval.objects.create(
        content=content,
        version=post_version,
        content_hash="0" * 64,
        channel="telegram",
        channel_id=CHANNEL_ID,
        scheduled_at=timezone.now(),
        approver_id=content.pk,
        approved_by_name="Owner",
    )
    publication = Publication.objects.create(
        product=product,
        content=content,
        version=post_version,
        approval=approval,
        status="cancelled",
        channel_id=CHANNEL_ID,
        scheduled_at=approval.scheduled_at,
    )
    link = TrackedLink.objects.create(
        product=product,
        content=content,
        slug=secrets.token_urlsafe(8),
        destination="https://example.com/?utm_source=telegram",
        source_url="https://example.com/",
        created_by_name="Owner",
    )
    owner = product.workspace.memberships.get(role="owner").user
    conversation = Conversation.objects.create(product=product, owner=owner, title="Plans")
    message = Message.objects.create(
        conversation=conversation, number=1, role="user", text="Plans?"
    )
    card = Proposal.objects.create(
        message=message, kind="task", data={"title": "A task"}, fingerprint="0" * 64
    )
    return {
        "proposal_id": card.pk,
        "conversation_id": conversation.pk,
        "content_id": content.pk,
        "publication_id": publication.pk,
        "link_id": link.pk,
        "revision_id": revision.pk,
        "picture_id": picture.pk,
        "number": 2,
        "other_number": 1,
        "source_id": source.pk,
        "fact_id": fact.pk,
        "conflict_id": conflict.pk,
        "audience_id": audience.pk,
        "competitor_id": competitor.pk,
        "goal_id": goal.pk,
        "entry_id": entry.pk,
        "report_id": report.pk,
        "recommendation_id": Recommendation.objects.create(
            summary=ReportSummary.objects.create(
                report=report, product=report.product, status="ready", language="en-US"
            ),
            product=report.product,
            text="Publish on Friday",
            action="task",
            details={"title": "A post", "description": "Write it", "type": "research"},
            grounds=["published_posts"],
        ).pk,
        "run_id": run.pk,
        "version_id": version.pk,
        "other_id": version.pk,
        "suggestion_id": suggestion.pk,
        "plan_id": plan.pk,
        "task_id": task.pk,
        "section": "direction",
    }
