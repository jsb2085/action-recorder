import { loadSettings } from "./settings";
import type { ChatEvent } from "./api";

/**
 * React Native-friendly SSE reader using XHR progress events.
 * ReadableStream from fetch is unreliable on native.
 */
export async function* streamChatEvents(options: {
  message: string;
  threadId?: string | null;
  signal?: AbortSignal;
}): AsyncGenerator<ChatEvent> {
  const settings = await loadSettings();
  if (!settings.bearerToken) {
    throw new Error("Set your API bearer token in Settings.");
  }

  const queue: ChatEvent[] = [];
  let done = false;
  let error: Error | null = null;
  let wake: (() => void) | null = null;
  let buffer = "";
  let lastIndex = 0;

  const notify = () => {
    wake?.();
    wake = null;
  };

  const xhr = new XMLHttpRequest();
  xhr.open("POST", `${settings.baseUrl}/chat`);
  xhr.setRequestHeader("Authorization", `Bearer ${settings.bearerToken}`);
  xhr.setRequestHeader("Content-Type", "application/json");
  xhr.setRequestHeader("Accept", "text/event-stream");

  const onAbort = () => xhr.abort();
  options.signal?.addEventListener("abort", onAbort);

  xhr.onprogress = () => {
    const text = xhr.responseText || "";
    const chunk = text.slice(lastIndex);
    lastIndex = text.length;
    buffer += chunk;
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";
    for (const part of parts) {
      const line = part
        .split("\n")
        .map((l) => l.trim())
        .find((l) => l.startsWith("data:"));
      if (!line) continue;
      const payload = line.slice(5).trim();
      if (!payload) continue;
      try {
        queue.push(JSON.parse(payload) as ChatEvent);
        notify();
      } catch {
        // ignore malformed chunks
      }
    }
  };

  xhr.onerror = () => {
    error = new Error("Network error while chatting");
    done = true;
    notify();
  };

  xhr.onload = () => {
    if (xhr.status >= 400) {
      error = new Error(xhr.responseText || `Chat failed (${xhr.status})`);
    }
    done = true;
    notify();
  };

  xhr.onabort = () => {
    done = true;
    notify();
  };

  xhr.send(
    JSON.stringify({
      message: options.message,
      thread_id: options.threadId || null,
    }),
  );

  try {
    while (!done || queue.length > 0) {
      if (queue.length === 0) {
        await new Promise<void>((resolve) => {
          wake = resolve;
        });
        continue;
      }
      yield queue.shift()!;
    }
    if (error) throw error;
  } finally {
    options.signal?.removeEventListener("abort", onAbort);
  }
}
