import {
  useLocalRuntime,
  type ChatModelAdapter,
} from "@assistant-ui/react-native";
import { streamChatEvents } from "@/lib/sse";
import { loadThreadId, saveThreadId } from "@/lib/settings";

function extractText(
  messages: Parameters<ChatModelAdapter["run"]>[0]["messages"],
) {
  const lastUser = [...messages].reverse().find((m) => m.role === "user");
  if (!lastUser) return "";
  const content = lastUser.content;
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .map((part) => {
      if (typeof part === "string") return part;
      if (
        part &&
        typeof part === "object" &&
        "type" in part &&
        part.type === "text"
      ) {
        return String((part as { text?: string }).text ?? "");
      }
      return "";
    })
    .join("");
}

const adapter: ChatModelAdapter = {
  async *run({ messages, abortSignal }) {
    const text = extractText(messages).trim();
    if (!text) {
      yield { content: [{ type: "text", text: "Send a message to begin." }] };
      return;
    }

    const threadId = await loadThreadId();
    let accumulated = "";

    try {
      for await (const event of streamChatEvents({
        message: text,
        threadId,
        signal: abortSignal,
      })) {
        if (event.type === "thread") {
          await saveThreadId(event.thread_id);
        } else if (event.type === "delta") {
          accumulated += event.text;
          yield { content: [{ type: "text", text: accumulated }] };
        } else if (event.type === "done") {
          accumulated = event.text || accumulated;
          yield { content: [{ type: "text", text: accumulated }] };
        } else if (event.type === "error") {
          throw new Error(event.message);
        }
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Chat failed";
      yield {
        content: [{ type: "text", text: `Error: ${message}` }],
      };
    }
  },
};

export function useChatRuntime() {
  return useLocalRuntime(adapter);
}
