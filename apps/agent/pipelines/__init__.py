"""A pipeline is an ordered list of named stages. To add one, add a module to this package that
calls `register`; nothing else has to change.

A stage's `run` is called without a transaction or a lock, so it may call providers and fetch
pages. What it changes in the database it does inside `context.writing()`, and what must be
written together with its completion it returns as `Outcome.apply`.
"""

import importlib
import pkgutil
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Outcome:
    summary: str = ""
    result: dict | None = None  # kept for later stages; never shown
    flags: dict = field(default_factory=dict)  # shown: fixed words only
    # Runs in the transaction that completes the stage, with the locked product.
    # May return the summary.
    apply: Callable | None = None
    warnings: list = field(default_factory=list)  # make the run `partial`


@dataclass(frozen=True)
class Stage:
    name: str
    label: str
    run: Callable  # (engine.Context) -> Outcome


@dataclass(frozen=True)
class Pipeline:
    name: str  # the run's operation
    usage_operation: str
    stages: tuple[Stage, ...]
    prompt_version: int
    approval_note: str
    aliases: tuple[str, ...]  # model classes it needs, checked before a run starts
    title: Callable  # (product, input) -> str
    prepare: Callable  # (product, input): raise APIError if there is nothing to do
    on_start: Callable = lambda run: None  # in the transaction that creates the run
    on_finish: Callable = lambda run: None  # in the transaction that ends it
    capability: str = "structured_output"  # what the models must be able to do
    also_needs: tuple[tuple[str, str], ...] = ()  # further (alias, capability)
    # Several may be active for one product, and it brings its own limit on starts.
    concurrent: bool = False
    starts_per_hour: tuple[int, int] | None = None  # (of a person, of a product)
    quiet: bool = False  # its end is not announced
    check_retry: Callable = lambda run: None  # raises when this run must not be retried
    job: str = field(kw_only=True)  # the `apps.ai.models.Job` of every AI call it makes


_registry: dict[str, Pipeline] = {}
_loaded = False


def register(pipeline: Pipeline) -> Pipeline:
    _registry[pipeline.name] = pipeline
    return pipeline


def find(name: str) -> Pipeline | None:
    global _loaded
    if not _loaded:
        for module in pkgutil.iter_modules(__path__):
            importlib.import_module(f"{__name__}.{module.name}")
        _loaded = True
    return _registry.get(name)
