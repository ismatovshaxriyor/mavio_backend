"""One turn of Ask Mavio: a loop of model steps and read-only tools.

After every step the transcript is kept on the run's stage, so that a retry goes on from there
and repeats no tool that has finished. The transcript never leaves the server.
"""

from dataclasses import asdict

from django.http import Http404
from rest_framework import status

from apps.agent import lifecycle, pipelines
from apps.agent.errors import StageError
from apps.agent.models import CHAT_TURN, RunStatus
from apps.ai import client as ai
from apps.ai import router
from apps.ai.errors import AINotConfigured
from apps.ai.models import Alias
from apps.ai.types import AssistantMessage, ModelTurn, ToolResult, ToolResults, UserMessage
from apps.chat import history, prompts, reading, tools
from apps.chat.models import Message, MessageStatus, Role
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
NOT_DONE = {
    "uz": "Javobni tugata olmadim. Qayta so‘rang yoki bitta narsani so‘rang.",
    "ru": "Не получилось закончить ответ. Спросите ещё раз или по одному вопросу.",
    "en-US": "I could not finish this answer. Ask again, or ask for one thing at a time.",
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
    items = [*history.earlier(conversation, asked.number), UserMessage(text)]
    state["items"] = [_pack(item) for item in items]
    return state


def _scrub(text: str, system: str) -> str:
    """Nothing of the instructions, no key and no model name, whatever the model wrote."""
    for line in system.splitlines():
        if len(line) >= 40:
            text = text.replace(line, "…")
    for model in router.usable_models():
        text = text.replace(model.model_id, "the model")
    return redact(text)[:MAX_ANSWER]


def _save(context, state, reply, steps) -> None:
    with context.owned() as run:
        run.stages.filter(name="answer").update(result=state)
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
            result = ai.run_tools(call, items, tools.TOOLS, system=state["system"])
        except AINotConfigured:
            if not any(isinstance(item, ModelTurn) for item in items):
                raise
            # The model that started this turn is gone: start it again with another.
            state = _begin(context, reply)
            reply.text, reply.steps = "", []
            continue
        state["steps"] += 1
        said = _scrub(result.text.strip(), state["system"])
        if not result.tool_calls or state["steps"] == MAX_STEPS:
            final = said
            break
        results, events = [], []
        for number, request in enumerate(result.tool_calls):
            if number >= MAX_CALLS:
                refused = ToolResult(request.id, request.name, "Too many calls at once.", True)
                results.append(refused)
                continue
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
        _save(context, state, reply, events)
    text = "\n\n".join(filter(None, [reply.text, final]))[:MAX_ANSWER]
    text = text or NOT_DONE.get(state["language"], NOT_DONE["en-US"])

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
        approval_note="Ask Mavio reads and answers. It changes nothing.",
        aliases=(Alias.REASONING,),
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
