"""LLM access via any OpenAI-compatible endpoint (OpenRouter, Gemini, Groq, ...).

DeepSeek R1 emits chain-of-thought either in a `reasoning` field or inside
<think>...</think> tags; helpers below separate reasoning from the answer.
"""

import json
import logging
import re
import threading
from contextlib import contextmanager
from functools import lru_cache

from openai import OpenAI

from ..config import get_settings

logger = logging.getLogger(__name__)

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


class LLMCapacityError(RuntimeError):
    """Raised when the local provider-call queue remains saturated."""


@lru_cache
def _capacity_gate() -> threading.BoundedSemaphore:
    limit = min(64, max(1, get_settings().llm_max_concurrent_requests))
    return threading.BoundedSemaphore(limit)


@contextmanager
def _provider_slot():
    timeout = max(0.0, get_settings().llm_queue_timeout_seconds)
    gate = _capacity_gate()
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


def _extra_body(effort: str | None = None) -> dict:
    base_url = get_settings().llm_base_url.lower()
    extra: dict = {}
    # OpenRouter routes each request to one of several upstream providers,
    # whose speed varies wildly; prefer the highest-throughput one.
    # (Param is OpenRouter-specific — Groq etc. would reject it.)
    if "openrouter" in base_url:
        extra["provider"] = {"sort": "throughput"}
        if effort:
            extra["reasoning"] = {"effort": effort}
    elif effort and "generativelanguage.googleapis.com" in base_url:
        # Only send reasoning_effort to the Gemini endpoint known to support
        # it. Custom OpenAI-compatible providers may reject unknown fields.
        extra["reasoning_effort"] = effort
    return extra


def _create_completion(
    model: str | None, messages: list[dict], temperature: float, extra: dict
):
    """Call the one configured model; provider failures are handled by callers."""
    return _client().chat.completions.create(
        model=model or get_settings().llm_model,
        messages=messages,
        temperature=temperature,
        extra_body=extra,
    )


def chat(
    messages: list[dict],
    model: str | None = None,
    temperature: float = 0.2,
    effort: str | None = None,
) -> tuple[str, str]:
    """Returns (answer, reasoning). `effort` ('low'/'medium'/'high') controls
    how much the model thinks before answering when the provider supports it."""
    extra = _extra_body(effort)
    with _provider_slot():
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
    gate = _capacity_gate()
    timeout = max(0.0, get_settings().llm_queue_timeout_seconds)
    if not gate.acquire(timeout=timeout):
        raise LLMCapacityError(
            "AI provider capacity is busy; please retry shortly."
        )
    try:
        stream = _client().chat.completions.create(
            model=model or get_settings().llm_model,
            messages=messages,
            temperature=temperature,
            extra_body=extra,
            stream=True,
        )

        # Filter out <think>...</think> blocks that arrive across chunks.
        in_think = False
        for chunk in stream:
            delta = chunk.choices[0].delta if chunk.choices else None
            if not delta:
                continue
            text = delta.content or ""
            if not text:
                continue
            # Handle <think> tags that may span multiple chunks
            # BUG: only handles the *content* of a think block spanning chunks.
            # If the TAG itself is split across two chunks ("<thi" + "nk>" or
            # "</thi" + "nk>"), find() misses it, so the half-tag is yielded to
            # the student and the reasoning leaks into the visible answer. Needs
            # a small carry-over buffer for a partial tag at the end of a chunk.
            buf = ""
            i = 0
            while i < len(text):
                if in_think:
                    close = text.find("</think>", i)
                    if close == -1:
                        break  # rest of chunk is inside think
                    i = close + len("</think>")
                    in_think = False
                else:
                    open_tag = text.find("<think>", i)
                    if open_tag == -1:
                        buf += text[i:]
                        break
                    buf += text[i:open_tag]
                    in_think = True
                    i = open_tag + len("<think>")
            if buf:
                yield buf
    finally:
        gate.release()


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
) -> dict | list | None:
    """Chat call whose reply is expected to be JSON; tolerates code fences
    and R1 thinking tags. Retries once on a malformed reply (a single grader
    hiccup must not cascade into a wrong routing decision). Returns None if
    parsing still fails."""
    for _ in range(retries + 1):
        content, _ = chat(messages, model=model, temperature=0.0, effort=effort)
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
