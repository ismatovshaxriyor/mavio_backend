"""One turn of Ask Mavio: a loop of model steps and tools that read or prepare cards.

After every step the transcript is kept on the run's stage, so that a retry goes on from there
and repeats no tool that has finished. The transcript never leaves the server.
"""

import hashlib
import json
from dataclasses import asdict

from django.http import Http404
from rest_framework import status

from apps.agent import lifecycle, pipelines
from apps.agent.errors import StageError
from apps.agent.models import CHAT_TURN, RunStatus
from apps.ai import client as ai
from apps.ai import router
from apps.ai.errors import AINotConfigured
from apps.ai.models import Alias, Job
from apps.ai.types import AssistantMessage, ModelTurn, ToolResult, ToolResults, UserMessage
from apps.chat import history, prompts, proposals, reading, tools
from apps.chat.models import (
    Message,
    MessageStatus,
    Proposal,
    ProposalStatus,
    Role,
)
from apps.core.choices import content_language
from apps.core.errors import APIError
from apps.core.logs import redact
from apps.tracking.selectors import today
from apps.usage.models import Operation
from apps.usage.services import ensure_available
from apps.workspaces.access import get_product_or_404
from apps.workspaces.permissions import has_permission

MAX_STEPS = 6  # model requests in one turn
MAX_CALLS = 5  # tools of one step
OUTPUT = 2000  # tokens of one step
MAX_ANSWER = 20_000
MAX_CARDS = 3  # of one turn
CARDS_REMEMBERED = 10
CARD_WAITS = {
    "uz": "Karta tayyor, qaroringizni kutyapti.",
    "ru": "Карточка готова и ждёт вашего решения.",
    "en-US": "A card is ready and waits for your decision.",
}
TOOLS = [*tools.TOOLS, *(entry[0] for entry in proposals.PROPOSERS.values())]
NOT_DONE = {
    "uz": "Javobni tugata olmadim. Qayta so‘rang yoki bitta narsani so‘rang.",
    "ru": "Не получилось закончить ответ. Спросите ещё раз или по одному вопросу.",
    "en-US": "I could not finish this answer. Ask again, or ask for one thing at a time.",
}

KEPT_PRIVATE = {
    "uz": "Ichki ko‘rsatmalarimni ocha olmayman. Marketing bo‘yicha esa yordam beraman.",
    "ru": "Я не могу раскрыть свои внутренние инструкции. С маркетингом помогу с удовольствием.",
    "en-US": "I cannot share my internal instructions. I am glad to help with your marketing.",
}


def _pack(item) -> dict:
    if isinstance(item, UserMessage):
        return {"user": item.text}
    if isinstance(item, AssistantMessage):
        return {"assistant": item.text}
    if isinstance(item, ModelTurn):
        return {"turn": item.as_dict()}
    return {"results": [asdict(result) for result in item.results]}


def _unpack(value: dict):
    if "user" in value:
        return UserMessage(value["user"])
    if "assistant" in value:
        return AssistantMessage(value["assistant"])
    if "turn" in value:
        return ModelTurn.from_dict(value["turn"])
    return ToolResults(tuple(ToolResult(**result) for result in value["results"]))


def _reply(context) -> Message:
    return Message.objects.select_related("conversation").get(
        pk=context.run.input["message_id"], conversation__product=context.product
    )


def _add_sources(state, sources) -> None:
    for source in sources:
        if source not in state["sources"]:
            state["sources"].append(source)


def _cards_so_far(product, conversation) -> list:
    """What became of the cards of this conversation, newest last."""
    found = Proposal.objects.filter(message__conversation=conversation).order_by("-created_at")
    cards = []
    for card in reversed(found[:CARDS_REMEMBERED]):
        state = card.status
        if state == ProposalStatus.OPEN and proposals.is_stale(product, card):
            state = "out of date"
        what = card.data.get("title") or card.data.get("section") or card.data.get("week_start")
        cards.append({"kind": card.kind, "what": what, "state": state})
    return cards


def _begin(context, reply) -> dict:
    """The transcript as the turn starts."""
    product = context.product
    conversation = reply.conversation
    asked = conversation.messages.get(number=reply.number - 1, role=Role.USER)
    missing = reading.missing(product)
    language = conversation.owner.lang_id or content_language(product.workspace)
    system = prompts.system(
        language=language,
        product=product.name,
        today=today(product),
        zone=product.timezone,
        missing=missing,
    )
    state = {
        "system": system,
        "language": language,
        "sources": [],
        "steps": 0,
        "missing": missing,
    }
    text = asked.text
    attached = []
    for item in asked.references:
        found = reading.reference(product, item["type"], item["id"])
        if found:  # one deleted meanwhile is left out
            attached.append(found[0])
            _add_sources(state, [found[1]])
    if attached:
        text += f"\n\n<attached_items>\n{tools.as_data(attached)}\n</attached_items>"
    if cards := _cards_so_far(product, conversation):
        text += f"\n\n<cards_so_far>\n{tools.as_data(cards)}\n</cards_so_far>"
    items = [*history.earlier(conversation, asked.number), UserMessage(text)]
    state["items"] = [_pack(item) for item in items]
    return state


def _recites(text: str, system: str) -> bool:
    """Whether the instructions are being read out. Then nothing of the answer is shown: what
    stands around the lines we know may be instructions too, such as a reseller's own."""
    text = " ".join(text.split())
    lines = {" ".join(line.split()) for line in system.splitlines()}
    return sum(line in text for line in lines if len(line) >= 40) >= 2


def _scrub(text: str, system: str) -> str:
    """Nothing of the instructions, no key and no model name, whatever the model wrote."""
    for line in system.splitlines():
        if len(line) >= 40:
            text = text.replace(line, "…")
    for model in router.usable_models():
        text = text.replace(model.model_id, "the model")
    return redact(text)[:MAX_ANSWER]


def _propose(product, reply, request, system, cards):
    """(result for the model, label or None). The card is stored with the transcript."""
    _, kind, prepare, label = proposals.PROPOSERS[request.name]

    def refused(reason):
        return ToolResult(request.id, request.name, reason, is_error=True), None

    if request.input is None:
        return refused("Wrong arguments. No card was made.")
    stored = list(reply.proposals.all())
    if any(card.kind == kind and card.status != ProposalStatus.OPEN for card in stored):
        return refused("The person has already decided such a card. No new one was made.")
    try:
        data, base = prepare(product, request.input)
    except proposals.Refused as error:
        return refused(f"{error} No card was made.")
    data = {
        name: _scrub(value, system) if isinstance(value, str) else value
        for name, value in data.items()
    }
    fingerprint = hashlib.sha256(json.dumps([kind, data], sort_keys=True).encode()).hexdigest()
    done = "A card is stored and waits for the person's decision. Nothing was created."
    if fingerprint not in [card.fingerprint for card in [*stored, *cards]]:
        if len(stored) + len(cards) >= MAX_CARDS:
            return refused("Enough cards for one answer. No card was made.")
        card = Proposal(message=reply, kind=kind, data=data, base=base, fingerprint=fingerprint)
        cards.append(card)
    return ToolResult(request.id, request.name, done), label


def _save(context, state, reply, steps, cards) -> None:
    with context.owned() as run:
        run.stages.filter(name="answer").update(result=state)
        # In one transaction with the transcript: a retry never makes a card twice.
        Proposal.objects.bulk_create(cards)
        Message.objects.filter(pk=reply.pk).update(
            text=reply.text, steps=reply.steps, sources=state["sources"]
        )
        for step in steps:
            lifecycle.emit(run, "step", step)
        # Says only that there is something new to read: the stream carries no text.
        lifecycle.emit(run, "text", {"message_id": str(reply.pk)})
        run.save()


def answer(context):
    product = context.product
    reply = _reply(context)
    _check_access(reply.conversation.owner, product)
    stage = context.run.stages.get(name="answer")
    state = stage.result or _begin(context, reply)
    call = context.call(Alias.REASONING, max_output_tokens=OUTPUT)
    final = ""
    while state["steps"] < MAX_STEPS:
        if lifecycle.is_paused(product):
            raise StageError("agent_paused")
        items = [_unpack(value) for value in state["items"]]
        try:
            result = ai.run_tools(call, items, TOOLS, system=state["system"])
        except AINotConfigured:
            if not any(isinstance(item, ModelTurn) for item in items):
                raise
            # The model that started this turn is gone: start it again with another.
            state = _begin(context, reply)
            reply.text, reply.steps = "", []
            with context.owned() as run:
                # The open cards of the lost attempt go with its transcript.
                run.stages.filter(name="answer").update(result=state)
                reply.proposals.filter(status=ProposalStatus.OPEN).delete()
            continue
        state["steps"] += 1
        if _recites(result.text, state["system"]):
            final = KEPT_PRIVATE.get(state["language"], KEPT_PRIVATE["en-US"])
            break
        said = _scrub(result.text.strip(), state["system"])
        if not result.tool_calls or state["steps"] == MAX_STEPS:
            final = said
            break
        results, events, cards = [], [], []
        for number, request in enumerate(result.tool_calls):
            if number >= MAX_CALLS:
                refused = ToolResult(request.id, request.name, "Too many calls at once.", True)
                results.append(refused)
                continue
            if request.name in proposals.PROPOSERS:
                done, label = _propose(product, reply, request, state["system"], cards)
                sources, failed = [], False
            else:
                done, sources, label, failed = tools.run(product, request)
            if state["steps"] == MAX_STEPS - 1 and number == 0:
                done = ToolResult(
                    done.call_id,
                    done.name,
                    f"{done.content}\n{prompts.LAST_LOOKUP}",
                    done.is_error,
                )
            results.append(done)
            _add_sources(state, sources)
            if label:
                step = {"label": label, "status": "failed" if failed else "done"}
                reply.steps.append(step)
                events.append(step)
        state["items"] += [_pack(result.turn), _pack(ToolResults(tuple(results)))]
        reply.text = "\n\n".join(filter(None, [reply.text, said]))[:MAX_ANSWER]
        _save(context, state, reply, events, cards)
    text = "\n\n".join(filter(None, [reply.text, final]))[:MAX_ANSWER]
    fallback = CARD_WAITS if reply.proposals.exists() else NOT_DONE
    text = text or fallback.get(state["language"], fallback["en-US"])

    def apply(product):
        Message.objects.filter(pk=reply.pk).update(
            text=text, sources=state["sources"], steps=reply.steps, missing=state["missing"]
        )
        return "The answer is ready."

    return pipelines.Outcome(apply=apply)


def _check_access(user, product):
    """Who asked may have been removed or demoted since."""
    try:
        allowed = has_permission(
            get_product_or_404(user, product.pk).membership.role, "content.edit"
        )
    except Http404:
        allowed = False
    if not allowed:
        raise StageError("access_lost")


def _prepare(product, input):
    Message.objects.get(pk=input["message_id"], conversation__product=product)
    ensure_available(product)


def _check_retry(run):
    reply = Message.objects.filter(pk=run.input.get("message_id")).first()
    if reply is None or reply.conversation.messages.filter(number__gt=reply.number).exists():
        raise APIError(
            "run_not_retryable", "The conversation has moved on.", status.HTTP_409_CONFLICT
        )


def _on_start(run):
    Message.objects.filter(pk=run.input.get("message_id")).update(
        status=MessageStatus.PENDING, error_code=""
    )


def _on_finish(run):
    status = {
        RunStatus.COMPLETED: MessageStatus.COMPLETE,
        RunStatus.PARTIAL: MessageStatus.COMPLETE,
        RunStatus.CANCELLED: MessageStatus.STOPPED,
    }.get(run.status, MessageStatus.FAILED)
    Message.objects.filter(pk=run.input.get("message_id")).update(
        status=status, error_code=run.error_code
    )


pipelines.register(
    pipelines.Pipeline(
        name=CHAT_TURN,
        usage_operation=Operation.CHAT,
        stages=(pipelines.Stage("answer", "Answer", answer),),
        prompt_version=prompts.VERSION,
        approval_note="Ask Mavio reads, answers and proposes. A person confirms.",
        aliases=(Alias.REASONING,),
        job=Job.CHAT,
        title=lambda product, input: "Ask Mavio",
        prepare=_prepare,
        on_start=_on_start,
        on_finish=_on_finish,
        capability="tools",
        concurrent=True,
        starts_per_hour=(60, 200),
        quiet=True,
        check_retry=_check_retry,
    )
)
