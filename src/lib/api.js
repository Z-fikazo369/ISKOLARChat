import { supabase } from "./supabaseClient";

let API_URL = import.meta.env.VITE_API_URL;
if (!API_URL) {
  if (import.meta.env.DEV) {
    API_URL = "http://localhost:8000";
  } else {
    console.error(
      "VITE_API_URL is not set — falling back to relative API paths (same-origin reverse proxy). Set VITE_API_URL in the production environment."
    );
    API_URL = "";
  }
}

// Generous cap — LLM answers are slow, but a fully hung backend must not
// leave the chat spinner (and its promise) pending forever.
const DEFAULT_TIMEOUT_MS = 120_000;

// Error for a non-2xx response. `detail` is usually a string; structured
// errors send {code, message} so callers can react to `error.code`.
async function responseError(res) {
  const body = await res.json().catch(() => ({}));
  const detail = body.detail;
  const error = new Error(
    (typeof detail === "string" ? detail : detail?.message) ||
      `Request failed (${res.status})`
  );
  error.status = res.status;
  error.code = detail && typeof detail === "object" ? detail.code : undefined;
  return error;
}

export async function apiFetch(path, options = {}) {
  const {
    data: { session },
  } = await supabase.auth.getSession();

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), DEFAULT_TIMEOUT_MS);
  try {
    const res = await fetch(`${API_URL}${path}`, {
      ...options,
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        ...(session ? { Authorization: `Bearer ${session.access_token}` } : {}),
        ...options.headers,
      },
    });

    if (!res.ok) throw await responseError(res);
    return res.json();
  } catch (err) {
    if (err.name === "AbortError") {
      throw new Error("The request timed out. Please try again.");
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
}

/**
 * Stream a POST request as Server-Sent Events and deliver parsed events
 * to caller-supplied callbacks.
 *
 * @param {string} path        – API path (e.g. "/api/chat/stream")
 * @param {object} body        – JSON-serializable request body
 * @param {object} callbacks
 *   onSources({sources, escalated, request_id}) – first event
 *   onDelta(text)                                – each answer token
 *   onDone({answer})                             – stream finished
 *   onError(errorMessage)                        – backend or network error
 *   signal                                       – optional AbortSignal; aborting
 *                                                  it (Stop button) ends the stream
 *                                                  quietly, without onError
 *
 * Returns a Promise that resolves when the stream ends.
 */
export async function apiStream(path, body, { onSources, onDelta, onDone, onError, signal }) {
  const {
    data: { session },
  } = await supabase.auth.getSession();

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), DEFAULT_TIMEOUT_MS);
  const stopFromCaller = () => controller.abort();
  if (signal?.aborted) controller.abort();
  else signal?.addEventListener("abort", stopFromCaller, { once: true });
  try {
    const res = await fetch(`${API_URL}${path}`, {
      method: "POST",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        ...(session ? { Authorization: `Bearer ${session.access_token}` } : {}),
      },
      body: JSON.stringify(body),
    });

    if (!res.ok) throw await responseError(res);

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      // SSE frames are separated by double newlines
      const parts = buffer.split("\n\n");
      buffer = parts.pop(); // keep incomplete frame in buffer

      for (const part of parts) {
        if (!part.trim()) continue;
        let eventType = "message";
        let dataStr = "";
        for (const line of part.split("\n")) {
          if (line.startsWith("event: ")) {
            eventType = line.slice(7);
          } else if (line.startsWith("data: ")) {
            dataStr += line.slice(6);
          }
        }
        if (!dataStr) continue;
        try {
          const data = JSON.parse(dataStr);
          if (eventType === "sources" && onSources) onSources(data);
          else if (eventType === "delta" && onDelta) onDelta(data);
          else if (eventType === "done" && onDone) onDone(data);
          else if (eventType === "error" && onError) onError(data.detail || "Stream error");
        } catch {
          // malformed JSON frame — skip
        }
      }
    }
  } catch (err) {
    if (err.name === "AbortError") {
      // Stopped by the user — the caller already knows; not an error.
      if (signal?.aborted) return;
      if (onError) onError("The request timed out. Please try again.");
    } else {
      throw err;
    }
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener("abort", stopFromCaller);
  }
}

// multipart upload — same auth, but the browser sets the Content-Type
// (with boundary) itself, so we must not set it manually
export async function apiUpload(path, formData) {
  const {
    data: { session },
  } = await supabase.auth.getSession();

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), DEFAULT_TIMEOUT_MS);
  try {
    const res = await fetch(`${API_URL}${path}`, {
      method: "POST",
      signal: controller.signal,
      headers: session ? { Authorization: `Bearer ${session.access_token}` } : {},
      body: formData,
    });

    if (!res.ok) throw await responseError(res);
    return res.json();
  } catch (err) {
    if (err.name === "AbortError") {
      throw new Error("The upload timed out. Please try again.");
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
}
