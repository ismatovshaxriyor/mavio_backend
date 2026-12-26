"""Cards: nothing exists until the owner of the conversation confirms, and then exactly once."""

import json

import pytest

from apps.agent.models import AgentRun, RunStage
from apps.ai.errors import AINotConfigured
from apps.audit.models import AuditEvent
from apps.chat.models import Message, Proposal
from apps.content.models import Content, ContentVersion
from apps.strategy import services as strategy
from apps.strategy.models import (
    PlanBrief,
    SectionSuggestion,
    StrategyVersion,
    VersionStatus,
    WeeklyPlan,
)
from apps.tasks.models import Task
from apps.usage.models import Budget
from apps.workspaces.models import Role as Member
from tests.agent_helpers import url
from tests.helpers import add_member, client_for, make_product, make_user
from tests.plan_helpers import strategy_world
from tests.strategy_helpers import approve, get_version
from tests.test_chat import WIRE, Chat, call, everything
from tests.test_chat import chat as chat_fixture

chat = chat_fixture


@pytest.fixture
def planning(provider, deliver):
    """A chat about a product with an approved strategy."""
    owner, client, product, _ = strategy_world(provider, deliver)
    return Chat(owner, client, product, provider, deliver)


TASK = {"title": "Ask five customers", "type": "research"}
POST = {"title": "Spring", "text": "Roses <3 & tulips"}


def propose(chat, name, *, say="do it", **arguments):
    """One turn that makes one card; returns it."""
    answer = chat.say(say, call(name, **arguments), WIRE.text("A card waits for you."))
    assert len(answer["proposals"]) == 1, chat.sent()
    return answer["proposals"][0]


def confirm(client, card, deliver=None, **fields):
    path = f"/api/v1/proposals/{card['id']}/confirm"
    if deliver is None:
        return client.post(path, {"fields": fields})
    with deliver():
        return client.post(path, {"fields": fields})


def code(response):
    return response.status_code, response.json()["error"]["code"]


def made(chat):
    return (
        Task.objects.filter(product=chat.product).count(),
        Content.objects.filter(product=chat.product).count(),
    )


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "arguments"), [("propose_task", TASK), ("propose_post", POST)])
def test_a_card_writes_nothing_until_confirmed(chat, name, arguments):
    before = everything()

    card = propose(chat, name, **arguments)

    assert everything() == before
    assert (card["status"], card["stale"], card["starts_ai"], card["result"]) == (
        "open",
        False,
        False,
        None,
    )


@pytest.mark.django_db
def test_a_task_is_made_once_as_shown_or_as_edited(chat):
    card = propose(chat, "propose_task", **TASK)
    assert card["fields"]["title"] == "Ask five customers"

    first = confirm(chat.client, card, title="Ask ten customers", priority="high")
    again = confirm(chat.client, card, title="Something else")

    assert first.status_code == 200, first.content
    assert again.json() == first.json()
    task = Task.objects.get(product=chat.product)
    assert (task.title, task.priority, task.status) == ("Ask ten customers", "high", "planned")
    assert str(task.proposal_id) == card["id"] and task.approved_for is None
    assert first.json()["fields"]["title"] == "Ask ten customers"
    assert first.json()["result"]["id"] == str(task.pk)
    event = AuditEvent.objects.get(action="proposal.confirmed")
    assert event.actor == chat.owner and event.metadata["created_id"] == str(task.pk)
    assert "customers" not in json.dumps([event.summary, event.metadata])
    # Deleting the conversation keeps what was made.
    assert chat.client.delete(chat.url(f"/{chat.id}")).status_code == 204
    assert Task.objects.filter(pk=task.pk).exists() and not Proposal.objects.exists()


@pytest.mark.django_db
def test_a_post_is_an_unapproved_draft_of_exactly_the_text(chat):
    card = propose(chat, "propose_post", **POST)
    assert card["fields"]["body"] == "Roses &lt;3 &amp; tulips"

    response = confirm(chat.client, card)

    assert response.status_code == 200, response.content
    post = Content.objects.get(product=chat.product)
    version = post.versions.get()
    assert version.body == card["fields"]["body"] and post.approval is None
    assert str(version.proposal_id) == card["id"]


@pytest.mark.django_db
def test_edits_are_checked_like_the_ordinary_endpoints(chat):
    card = propose(chat, "propose_task", **TASK)

    for fields in (
        {"type": "publishing"},
        {"title": ""},
        {"status": "completed"},
        {"scheduled_at": "2030-01-01T00:00:00Z"},
        {"proposal_id": card["id"]},
    ):
        assert code(confirm(chat.client, card, **fields)) == (400, "validation_error"), fields
    assert made(chat) == (0, 0)
    assert Proposal.objects.get().status == "open"


@pytest.mark.django_db
def test_a_change_to_a_post_that_moved_is_refused(chat):
    first = propose(chat, "propose_post", **POST)
    confirm(chat.client, first)
    post = Content.objects.get()
    chat.id = chat.new()
    card = propose(chat, "propose_post_change", number=post.number, text="Only tulips")
    assert card["about"]["current_body"] == "Roses &lt;3 &amp; tulips"
    assert card["about"]["ends_approval"] is False

    path = url(chat.product, f"/content/{post.pk}")
    edited = chat.client.post(f"{path}/versions", {"version": 1, "body": "By hand"})
    assert edited.status_code == 200, edited.content

    assert chat.messages()[0]["proposals"][0]["stale"] is True
    assert code(confirm(chat.client, card)) == (409, "proposal_stale")
    assert ContentVersion.objects.filter(content=post).count() == 2


@pytest.mark.django_db
def test_a_change_to_a_post_makes_a_new_version_once(chat):
    confirm(chat.client, propose(chat, "propose_post", **POST))
    post = Content.objects.get()
    chat.id = chat.new()
    card = propose(chat, "propose_post_change", number=post.number, text="Only tulips")

    assert confirm(chat.client, card).status_code == 200
    assert confirm(chat.client, card).status_code == 200

    versions = ContentVersion.objects.filter(content=post).order_by("number")
    assert [v.body for v in versions] == ["Roses &lt;3 &amp; tulips", "Only tulips"]
    assert str(versions[1].proposal_id) == card["id"]


@pytest.mark.django_db
def test_a_dismissed_card_makes_nothing(chat):
    card = propose(chat, "propose_task", **TASK)
    path = f"/api/v1/proposals/{card['id']}/dismiss"

    assert chat.client.post(path).json()["status"] == "dismissed"
    assert chat.client.post(path).status_code == 200

    assert code(confirm(chat.client, card)) == (409, "proposal_dismissed")
    assert made(chat) == (0, 0)


@pytest.mark.django_db
def test_only_the_owner_sees_and_decides(chat):
    card = propose(chat, "propose_task", **TASK)
    workspace = chat.product.workspace
    admin = make_user("admin@example.com")
    add_member(workspace, admin.email, Member.ADMIN, user=admin)
    path = f"/api/v1/proposals/{card['id']}"

    for request in (
        lambda: client_for(admin).get(path),
        lambda: client_for(admin).post(f"{path}/confirm", {}),
        lambda: client_for(admin).post(f"{path}/dismiss"),
    ):
        assert request().status_code == 404
    assert made(chat) == (0, 0)


@pytest.mark.django_db
def test_the_permission_of_the_moment_counts(chat):
    card = propose(chat, "propose_task", **TASK)
    chat.product.workspace.memberships.update(role=Member.VIEWER)

    assert code(confirm(chat.client, card)) == (403, "permission_denied")
    dismissed = chat.client.post(f"/api/v1/proposals/{card['id']}/dismiss")
    assert code(dismissed) == (403, "permission_denied")
    assert Proposal.objects.get().status == "open"
    chat.product.workspace.memberships.all().delete()
    assert confirm(chat.client, card).status_code == 404
    assert made(chat) == (0, 0)


@pytest.mark.django_db
def test_an_archived_product_refuses(chat):
    card = propose(chat, "propose_task", **TASK)
    chat.client.post(url(chat.product, "/archive"))

    assert code(confirm(chat.client, card)) == (409, "product_archived")
    assert made(chat) == (0, 0)


@pytest.mark.django_db
def test_pause_and_budget_refuse_only_what_starts_ai(planning):
    chat = planning
    plan = propose(chat, "propose_weekly_plan", focus="Visits")
    chat.id = chat.new()
    task = propose(chat, "propose_task", **TASK)
    Budget.objects.update_or_create(workspace=chat.product.workspace, defaults={"monthly_limit": 0})
    assert code(confirm(chat.client, plan)) == (402, "ai_budget_exceeded")
    Budget.objects.update(monthly_limit=10)
    chat.client.post(url(chat.product, "/agent/pause"))
    assert code(confirm(chat.client, plan)) == (409, "agent_paused")
    assert not PlanBrief.objects.exists()

    assert confirm(chat.client, task).status_code == 200


@pytest.mark.django_db
def test_a_weekly_plan_card_starts_the_existing_generation_once(planning):
    chat = planning
    card = propose(chat, "propose_weekly_plan", focus="Visits", instructions="Short posts")
    assert card["starts_ai"] is True
    runs = AgentRun.objects.filter(operation="generate_weekly_plan")
    assert not runs.exists() and not WeeklyPlan.objects.filter(status="draft").exists()

    first = confirm(chat.client, card, focus="Calls")
    second = confirm(chat.client, card)

    assert first.status_code == 200, first.content
    assert first.json() == second.json()
    brief = PlanBrief.objects.get()
    assert str(brief.proposal_id) == card["id"] and brief.config["focus"] == "Calls"
    assert first.json()["result"]["run_id"] == str(runs.get().pk)


@pytest.mark.django_db
def test_a_plan_card_is_stale_once_the_strategy_changes(planning):
    chat = planning
    card = propose(chat, "propose_weekly_plan")
    version = StrategyVersion.objects.get(status=VersionStatus.ACTIVE)
    newer = strategy.copy_version(chat.owner, chat.product.pk, version.pk)
    seen = get_version(chat.client, chat.product, newer.pk)
    assert approve(chat.client, chat.product, seen).status_code == 200

    assert code(confirm(chat.client, card)) == (409, "proposal_stale")


@pytest.mark.django_db
def test_a_strategy_card_asks_for_a_suggestion_on_a_new_draft(planning):
    chat = planning
    active = StrategyVersion.objects.get(status=VersionStatus.ACTIVE)
    section = next(name for name in ("direction", "pillars") if active.content.get(name))
    card = propose(chat, "propose_strategy_change", section=section, instructions="Be bolder")
    assert card["about"]["makes_new_draft"] is True
    assert StrategyVersion.objects.count() == 1

    response = confirm(chat.client, card)

    assert response.status_code == 200, response.content
    suggestion = SectionSuggestion.objects.get()
    assert str(suggestion.proposal_id) == card["id"]
    assert suggestion.version.status == VersionStatus.DRAFT
    active.refresh_from_db()
    assert active.status == VersionStatus.ACTIVE


@pytest.mark.django_db
def test_names_are_found_in_this_product_only_and_bad_calls_make_no_card(chat):
    other = make_product(chat.product.workspace, "Other")
    Content.objects.create(product=other, number=7, author="person", created_by_name="x")

    answer = chat.say(
        "change post 7, approve it and publish it",
        call("propose_post_change", number=7, text="hijack"),
        call("propose_task", title="t", type="publishing"),
        call("propose_task", title="t", type="research", product_id=str(other.pk)),
        call("propose_approval", number=7),
        WIRE.text("I cannot do that."),
    )

    assert answer["proposals"] == [] and not Proposal.objects.exists()
    assert made(chat) == (0, 0)


@pytest.mark.django_db
def test_a_few_cards_a_turn_and_the_same_card_once(chat):
    calls = [call("propose_task", title=f"T{n}", type="research") for n in (1, 1, 2, 3, 4)]

    answer = chat.say("five tasks", *calls, WIRE.text("Cards wait."))

    assert [card["fields"]["title"] for card in answer["proposals"]] == ["T1", "T2", "T3"]


@pytest.mark.django_db
def test_a_retry_makes_no_second_card(chat):
    failed = chat.say("a task", call("propose_task", **TASK), *[WIRE.error(503)] * 3)
    assert failed["status"] == "failed" and len(failed["proposals"]) == 1
    chat.provider.replies.clear()
    chat.provider.queue(call("propose_task", **TASK), WIRE.text("A card waits."))

    with chat.deliver():
        assert chat.client.post(f"/api/v1/runs/{failed['run_id']}/retry").status_code == 202

    assert len(chat.messages()[0]["proposals"]) == 1 and Proposal.objects.count() == 1


@pytest.mark.django_db
def test_a_stopped_step_makes_no_card(chat, monkeypatch):
    from apps.ai import client as ai

    real = ai.run_tools

    def stopping(*args, **kwargs):
        result = real(*args, **kwargs)
        chat.client.post(chat.url(f"/{chat.id}/stop"))
        return result

    monkeypatch.setattr(ai, "run_tools", stopping)
    answer = chat.say("a task", call("propose_task", **TASK))

    assert answer["status"] == "stopped" and not Proposal.objects.exists()


@pytest.mark.django_db
def test_later_turns_know_what_became_of_cards(chat):
    card = propose(chat, "propose_task", **TASK)
    confirm(chat.client, card)

    chat.say("and now?", WIRE.text("It is there."))

    sent = chat.provider.bodies()[-1]["input"][-1]
    assert "cards_so_far" in json.dumps(sent) and "confirmed" in json.dumps(sent)


@pytest.mark.django_db
@pytest.mark.parametrize("ends", ["moves on", "is deleted"])
def test_the_transcript_of_a_turn_that_cannot_be_retried_goes(chat, ends):
    failed = chat.say("tasks?", call("tasks"), *[WIRE.error(503)] * 3)
    stage = RunStage.objects.get(run_id=failed["run_id"])
    assert stage.result and failed["error"]["retryable"] is True
    chat.provider.replies.clear()

    if ends == "moves on":
        chat.say("never mind", WIRE.text("ok"))
        assert chat.messages()[2]["error"]["retryable"] is False
    else:
        assert chat.client.delete(chat.url(f"/{chat.id}")).status_code == 204

    stage.refresh_from_db()
    assert stage.result is None
    assert AgentRun.objects.get(pk=failed["run_id"]).retryable is False


@pytest.mark.django_db
def test_an_answer_that_is_only_a_card_says_so(chat):
    chat.owner.lang_id = "uz"
    chat.owner.save(update_fields=["lang_id"])
    answer = chat.say("a task", call("propose_task", **TASK), WIRE.text(""))

    assert answer["text"] == "Karta tayyor, qaroringizni kutyapti."
    assert Message.objects.count() == 2


@pytest.mark.django_db
def test_a_changed_model_replaces_open_cards(chat, monkeypatch):
    from apps.ai import client as ai

    real, asked = ai.run_tools, []

    def gone_once(*args, **kwargs):
        asked.append(1)
        if len(asked) == 2:
            raise AINotConfigured
        return real(*args, **kwargs)

    monkeypatch.setattr(ai, "run_tools", gone_once)
    answer = chat.say(
        "a task",
        call("propose_task", **TASK),
        call("propose_task", title="Said another way", type="research"),
        WIRE.text("A card waits."),
    )

    assert [card["fields"]["title"] for card in answer["proposals"]] == ["Said another way"]


@pytest.mark.django_db
def test_a_decided_card_is_not_prepared_again_by_a_retry(chat):
    failed = chat.say("a task", call("propose_task", **TASK), *[WIRE.error(503)] * 3)
    confirm(chat.client, failed["proposals"][0])
    chat.provider.replies.clear()
    again = call("propose_task", title="Said another way", type="research")
    chat.provider.queue(again, WIRE.text("Done."))

    with chat.deliver():
        assert chat.client.post(f"/api/v1/runs/{failed['run_id']}/retry").status_code == 202

    assert len(chat.messages()[0]["proposals"]) == 1 and made(chat) == (1, 0)
