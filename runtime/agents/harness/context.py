"""Opt-in, request-local budget accounting for rendered text prompts."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from backends.tool_calling import NativeToolRequest


class ContextBudgetExceeded(ValueError):
    """The full request cannot be admitted under the active text budget."""


@dataclass(frozen=True)
class ContextBudget:
    context_window_tokens: int
    reserved_output_tokens: int = 2048
    overhead_tokens: int = 1024
    image_reserve_tokens: int = 0

    def __post_init__(self) -> None:
        for name in ("context_window_tokens", "reserved_output_tokens", "overhead_tokens"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        if self.context_window_tokens <= self.reserved_output_tokens + self.overhead_tokens:
            raise ValueError("Context budget must leave room for input text")
        if type(self.image_reserve_tokens) is not int or self.image_reserve_tokens < 0:
            raise ValueError("image_reserve_tokens must be a nonnegative integer")


_REQUEST_BUDGET: ContextVar[ContextBudget | None] = ContextVar(
    "harness_request_budget", default=None,
)


@contextmanager
def harness_request_budget(budget: ContextBudget) -> Iterator[None]:
    """Apply a budget in this context, restoring the previous policy on exit."""
    token = _REQUEST_BUDGET.set(budget)
    try:
        yield
    finally:
        _REQUEST_BUDGET.reset(token)


def request_usage(
    budget: ContextBudget,
    system_prompt: str,
    user_prompt: str,
    *,
    images: list | None,
    tool_request: NativeToolRequest | None,
) -> tuple[int, int, int]:
    """Count the same exact text, schema, labels and image reservations at plan and send time."""
    image_tokens = label_bytes = 0
    if images:
        from backends.llm_backend import LLMImageInput, MAX_LLM_IMAGE_BYTES
        if (not budget.image_reserve_tokens or len(images) > 2
                or any(not isinstance(img, LLMImageInput) or type(img.data) is not bytes or
                       len(img.data) > MAX_LLM_IMAGE_BYTES for img in images)):
            raise ContextBudgetExceeded("Images exceed the configured harness image budget")
        # An explicit per-image reservation, not a tokenization of base64 data.
        image_tokens = len(images) * budget.image_reserve_tokens
        label_bytes = len(("\n\n" + "\n".join(f"Image {i}: {img.label or 'visual evidence'}"
                          for i, img in enumerate(images, 1))).encode("utf-8"))

    text_bytes = len(system_prompt.encode("utf-8")) + len(user_prompt.encode("utf-8"))
    if tool_request is not None:
        text_bytes += tool_request.size_bytes()
    input_capacity = (
        budget.context_window_tokens - budget.overhead_tokens - budget.reserved_output_tokens
    )
    text_bytes += label_bytes
    return text_bytes, image_tokens, input_capacity


def prepare_harness_request(
    system_prompt: str,
    user_prompt: str,
    *,
    images: list | None,
    metadata: dict | None,
    tool_request: NativeToolRequest | None = None,
) -> dict | None:
    """Check full text, reserve output, and return bounded request metadata.

    UTF-8 bytes plus configured overhead are a conservative accounting proxy,
    not a tokenizer measurement or provider-side context guarantee.
    """
    budget = _REQUEST_BUDGET.get()
    if budget is None:
        return metadata
    text_bytes, image_tokens, input_capacity = request_usage(
        budget, system_prompt, user_prompt, images=images, tool_request=tool_request,
    )
    if text_bytes + image_tokens > input_capacity:
        raise ContextBudgetExceeded("Rendered prompts exceed the harness input budget")

    prepared = dict(metadata or {})
    cap = budget.reserved_output_tokens
    for key in ("max_tokens", "max_completion_tokens"):
        requested = prepared.get(key)
        if requested is not None:
            if type(requested) is not int or requested <= 0:
                raise ValueError(f"{key} must be a positive integer")
            cap = min(cap, requested)
    prepared["max_tokens"] = cap
    if "max_completion_tokens" in prepared:
        prepared["max_completion_tokens"] = cap
    prepared["harness_budget"] = {
        **({"reserved_image_tokens": image_tokens, "image_count": len(images)} if images else {}),
        "accounting": "utf8_bytes_plus_overhead",
        "prompt_utf8_bytes": text_bytes,
        "overhead_tokens": budget.overhead_tokens,
        "context_window_tokens": budget.context_window_tokens,
        "reserved_output_tokens": budget.reserved_output_tokens,
        "output_cap_tokens": cap,
    }
    return prepared
