"""LLM access via any OpenAI-compatible endpoint (OpenRouter, Gemini, Groq, ...).

Reasoning models emit chain-of-thought either in a `reasoning` field or inside
<think>...</think> tags; helpers below separate reasoning from the answer.

Calls are split into two capacity lanes so short preparation calls (classify,
grade) never wait behind long streaming answers:
  "main" — answer generation, file/image questions (LLM_MAX_CONCURRENT_REQUESTS)
  "fast" — classify/decompose and grading (LLM_FAST_MAX_CONCURRENT_REQUESTS)
"""

import json
import logging
import re
import threading
import time
from contextlib import contextmanager
from functools import lru_cache

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI, RateLimitError

from ..config import get_settings

logger = logging.getLogger(__name__)

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
_THINK_OPEN = "<think>"
_THINK_CLOSE = "</think>"


class LLMCapacityError(RuntimeError):
    """Raised when the local provider-call queue remains saturated."""


@lru_cache
def _capacity_gate(lane: str = "main") -> threading.BoundedSemaphore:
    s = get_settings()
    configured = (
        s.llm_fast_max_concurrent_requests if lane == "fast" else s.llm_max_concurrent_requests
    )
    return threading.BoundedSemaphore(min(256, max(1, configured)))


@contextmanager
def _provider_slot(lane: str = "main"):
    timeout = max(0.0, get_settings().llm_queue_timeout_seconds)
    gate = _capacity_gate(lane)
    if not gate.acquire(timeout=timeout):
        raise LLMCapacityError(
            "AI provider capacity is busy; please retry shortly."
        )
    try:
        yield
    finally:
        gate.release()


@lru_cache
def _client() -> OpenAI:
    s = get_settings()
    # Explicit timeout — the SDK default is 600s, which would let one hanging
    # upstream request pin a threadpool worker for 10 minutes.
    timeout = max(1.0, s.llm_request_timeout_seconds)
    # A provider may return a long retry delay for exhausted daily quotas.
    # Retrying inside the SDK cannot help in that case and only delays the
    # error reaching the caller.
    return OpenAI(
        base_url=s.llm_base_url,
        api_key=s.llm_api_key,
        timeout=timeout,
        max_retries=0,
    )

def _extra_body(effort: str | None = None, model: str | None = None) -> dict:
    settings = get_settings()
    base_url = settings.llm_base_url.lower()
    active_model = (model or settings.llm_model or "").lower()
    extra: dict = {}

    if "openrouter" in base_url:
        extra["provider"] = {"sort": "throughput"}
        if effort == "none":
            # Models with mandatory reasoning reject {"enabled": False};
            # fall back to minimal/low reasoning effort instead.
            if "muse-ember" in active_model:
                extra["reasoning"] = {"effort": "low"}
            else:
                extra["reasoning"] = {"enabled": False}
        elif effort:
            extra["reasoning"] = {"effort": effort}
    elif effort and "generativelanguage.googleapis.com" in base_url:
        extra["reasoning_effort"] = effort
    return extra


# def _extra_body(effort: str | None = None) -> dict:
#     base_url = get_settings().llm_base_url.lower()
#     extra: dict = {}
#     # OpenRouter routes each request to one of several upstream providers,
#     # whose speed varies wildly; prefer the highest-throughput one.
#     # (Param is OpenRouter-specific — Groq etc. would reject it.)
#     if "openrouter" in base_url:
#         extra["provider"] = {"sort": "throughput"}
#         if effort == "none":
#             # Thinking models can spend 10-60s reasoning before the first
#             # visible token; "none" turns reasoning off entirely.
#             extra["reasoning"] = {"enabled": False}
#         elif effort:
#             extra["reasoning"] = {"effort": effort}
#     elif effort and "generativelanguage.googleapis.com" in base_url:
#         # Only send reasoning_effort to the Gemini endpoint known to support
#         # it. Custom OpenAI-compatible providers may reject unknown fields.
#         extra["reasoning_effort"] = effort
#     return extra


_OVERLOAD_RETRY_DELAY_SECONDS = 2.0


def _model_chain(model: str | None) -> list[str]:
    """The requested model first, then each LLM_FALLBACK_MODELS entry."""
    s = get_settings()
    chain = [model or s.llm_model]
    for fallback in s.llm_fallback_models:
        if fallback not in chain:
            chain.append(fallback)
    return chain


def _is_overloaded(exc: Exception) -> bool:
    """A busy or briefly unreachable provider (free tiers report "high demand"
    as 503). Timeouts are excluded: retrying them would double a long wait."""
    if isinstance(exc, APITimeoutError):
        return False
    if isinstance(exc, APIConnectionError):
        return True
    return isinstance(exc, APIStatusError) and exc.status_code in (500, 502, 503, 504)


def _create_completion(
    model: str | None, messages: list[dict], temperature: float, extra: dict, **kwargs
):
    """Call the model, riding out a busy provider.

    An overloaded model (5xx) gets one retry after a short pause; if it is
    still busy, or its quota is spent (429), each LLM_FALLBACK_MODELS entry is
    tried in turn. Other errors (bad request, permission) are raised at once.
    The last error is raised when every model fails."""
    chain = _model_chain(model)
    last_error: Exception | None = None
    for index, name in enumerate(chain):
        for attempt in (1, 2):
            try:
                return _client().chat.completions.create(
                    model=name,
                    messages=messages,
                    temperature=temperature,
                    extra_body=extra,
                    **kwargs,
                )
            except RateLimitError as exc:
                last_error = exc
                break  # this model's quota is spent; retrying it cannot help
            except (APIStatusError, APIConnectionError) as exc:
                if not _is_overloaded(exc):
                    raise
                last_error = exc
                if attempt == 1:
                    time.sleep(_OVERLOAD_RETRY_DELAY_SECONDS)
        if index + 1 < len(chain):
            logger.warning(
                "LLM model %s unavailable (%s); trying fallback model %s",
                name,
                type(last_error).__name__,
                chain[index + 1],
            )
    raise last_error


def chat(
    messages: list[dict],
    model: str | None = None,
    temperature: float = 0.2,
    effort: str | None = None,
    lane: str = "main",
) -> tuple[str, str]:
    """Returns (answer, reasoning). `effort` ('low'/'medium'/'high') controls
    how much the model thinks before answering when the provider supports it."""
    extra = _extra_body(effort)
    with _provider_slot(lane):
        resp = _create_completion(model, messages, temperature, extra)
    msg = resp.choices[0].message
    content = msg.content or ""
    reasoning = getattr(msg, "reasoning", None) or ""
    thinks = _THINK_RE.findall(content)
    if thinks:
        reasoning = reasoning or "\n".join(t[7:-8].strip() for t in thinks)
        content = _THINK_RE.sub("", content).strip()
    return content.strip(), reasoning.strip()


def ask_about_image(question: str, image_data_url: str, system: str | None = None) -> tuple[str, str]:
    """Ask the configured vision model about an image. Returns (answer, reasoning)."""
    s = get_settings()
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append(
        {
            "role": "user",
            "content": [
                {"type": "text", "text": question},
                {"type": "image_url", "image_url": {"url": image_data_url}},
            ],
        }
    )
    with _provider_slot():
        resp = _create_completion(s.vision_model, messages, 0.2, _extra_body())
    msg = resp.choices[0].message
    content = _THINK_RE.sub("", msg.content or "").strip()
    return content, (getattr(msg, "reasoning", None) or "").strip()


def _partial_tag_suffix(text: str, tag: str) -> int:
    """Length of the longest suffix of `text` that could be the start of `tag`."""
    for size in range(min(len(tag) - 1, len(text)), 0, -1):
        if text.endswith(tag[:size]):
            return size
    return 0


class _ThinkTagFilter:
    """Removes <think>...</think> from a token stream, including tags that are
    split across chunks ("<thi" + "nk>"): a possible partial tag at the end of
    a chunk is held back until the next chunk shows whether it is one."""

    def __init__(self) -> None:
        self._in_think = False
        self._pending = ""

    def feed(self, text: str) -> str:
        data = self._pending + text
        self._pending = ""
        visible: list[str] = []
        i = 0
        while i < len(data):
            tag = _THINK_CLOSE if self._in_think else _THINK_OPEN
            found = data.find(tag, i)
            if found == -1:
                rest = data[i:]
                held = _partial_tag_suffix(rest, tag)
                if not self._in_think:
                    visible.append(rest[: len(rest) - held])
                self._pending = rest[len(rest) - held:] if held else ""
                break
            if not self._in_think:
                visible.append(data[i:found])
            i = found + len(tag)
            self._in_think = not self._in_think
        return "".join(visible)

    def flush(self) -> str:
        pending, self._pending = self._pending, ""
        return "" if self._in_think else pending


def chat_stream(
    messages: list[dict],
    model: str | None = None,
    temperature: float = 0.2,
    effort: str | None = None,
):
    """Streaming variant of chat(). Yields content-delta strings as they arrive
    from the provider. Thinking-model <think> tags are silently consumed so
    callers only see the visible answer tokens.

    Must be called from a synchronous thread (FastAPI threadpool is fine).
    The capacity slot is held for the entire stream duration."""
    extra = _extra_body(effort)
    with _provider_slot("main"):
        # Context manager closes the provider connection even when the client
        # disconnects mid-answer and this generator is closed early. Retries
        # and fallbacks apply while the stream is being opened, before any
        # word reaches the student.
        with _create_completion(model, messages, temperature, extra, stream=True) as stream:
            think_filter = _ThinkTagFilter()
            for chunk in stream:
                delta = chunk.choices[0].delta if chunk.choices else None
                text = (delta.content or "") if delta else ""
                if not text:
                    continue
                visible = think_filter.feed(text)
                if visible:
                    yield visible
            tail = think_filter.flush()
            if tail:
                yield tail


def _first_json_span(text: str) -> str | None:
    """Outermost JSON value embedded in prose: from the first [ or { to the
    last matching closer of that bracket type."""
    starts = [i for i in (text.find("["), text.find("{")) if i != -1]
    if not starts:
        return None
    start = min(starts)
    closer = "]" if text[start] == "[" else "}"
    end = text.rfind(closer)
    if end > start:
        return text[start : end + 1]
    return None


def chat_json(
    messages: list[dict],
    model: str | None = None,
    retries: int = 1,
    effort: str | None = None,
    lane: str = "main",
) -> dict | list | None:
    """Chat call whose reply is expected to be JSON; tolerates code fences
    and R1 thinking tags. Retries once on a malformed reply (a single grader
    hiccup must not cascade into a wrong routing decision). Returns None if
    parsing still fails."""
    for _ in range(retries + 1):
        content, _ = chat(messages, model=model, temperature=0.0, effort=effort, lane=lane)
        text = content.strip()
        # Strip ONE fence pair anchored to the WHOLE reply. Per-line stripping
        # (re.MULTILINE) corrupted valid JSON whose string values contained
        # ``` lines — e.g. document chunks being graded.
        fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL)
        if fenced:
            text = fenced.group(1)
        # Direct parse first; fall back to the embedded span for prose-wrapped
        # replies.
        for candidate in (text, _first_json_span(text)):
            if candidate is None:
                continue
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue
    return None
