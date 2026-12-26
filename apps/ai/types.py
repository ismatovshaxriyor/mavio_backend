"""What the rest of the code exchanges with the AI layer. No provider type appears here.

Every field that can hold prompt or model text is left out of `repr`, so that an object printed
into a log or a traceback says nothing about its content.
"""

from dataclasses import astuple, dataclass, field
from typing import Any

from pydantic import BaseModel


@dataclass(frozen=True)
class Usage:
    """Tokens by price. `input` excludes the cached ones; thinking counts as output. `image` is
    the output tokens of images, which have a price of their own; `images` counts them."""

    input: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0
    image: int = 0
    images: int = 0

    @property
    def prompt(self) -> int:
        return self.input + self.cache_read + self.cache_write

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(*(a + b for a, b in zip(astuple(self), astuple(other), strict=True)))


@dataclass(frozen=True)
class UserMessage:
    text: str = field(repr=False)


@dataclass(frozen=True)
class AssistantMessage:
    """Text the assistant said earlier, when there is no `ModelTurn` to replay."""

    text: str = field(repr=False)


@dataclass(frozen=True)
class ModelTurn:
    """One answer of `run_tools`, kept exactly as the model produced it, reasoning included.

    It can only be replayed to the model that produced it. Store it with `as_dict`, never
    show or log it. Everything before it (system text, tools, messages) must be sent unchanged.
    """

    model_ref: str
    data: list = field(repr=False)

    def as_dict(self) -> dict:
        return {"model_ref": self.model_ref, "data": self.data}

    @classmethod
    def from_dict(cls, value: dict) -> "ModelTurn":
        return cls(value["model_ref"], value["data"])


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    name: str
    content: str = field(repr=False)
    is_error: bool = False


@dataclass(frozen=True)
class ToolResults:
    """The answers to all tool calls of the preceding `ModelTurn`."""

    results: tuple[ToolResult, ...]


Item = UserMessage | AssistantMessage | ModelTurn | ToolResults


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: type[BaseModel]


@dataclass(frozen=True)
class ToolCall:
    """`input` is the validated arguments; None when the model got the name or arguments wrong,
    in which case answer with an error result."""

    id: str
    name: str
    input: BaseModel | None = field(repr=False)


@dataclass(frozen=True)
class ImageResult:
    model: str
    usage: Usage
    data: bytes = field(repr=False)  # as the provider sent it: decode before trusting it


@dataclass(frozen=True)
class Result:
    stop_reason: str  # "end" or "tool_calls"
    model: str  # the provider's model id that was asked
    usage: Usage
    text: str = field(default="", repr=False)
    data: Any = field(default=None, repr=False)
    tool_calls: tuple[ToolCall, ...] = ()
    turn: ModelTurn | None = None
