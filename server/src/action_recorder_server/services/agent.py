from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any, AsyncIterator

from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from ..config import AGENT_DIR, ensure_data_dirs, get_settings
from .. import db
from .hybrid_search import format_hits
from .hybrid_search import hybrid_search as run_hybrid_search

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are Action Recorder's assistant. You help the user recall and reason about \
their past voice recordings and chat conversations.

When the user asks what was said in a recording, call hybrid_search. Semantic \
vector search covers recordings only. Chat messages are not in the vector \
database. hybrid_search can still keyword-match chat text with BM25, and it \
merges that with vector and BM25 search over recording titles, summaries, and \
transcripts. Pass start_date and end_date as YYYY-MM-DD when the user mentions \
a day or a range, such as yesterday or last week. Those dates limit the vector \
search to recordings created in that window. Use get_transcript to read a full \
recording once you have its recording_id. Use list_recordings to browse recent \
recordings. search_transcripts is hybrid search limited to recordings and \
accepts the same dates. Cite the recording or chat thread you used.
"""


def list_recordings() -> str:
    """List recent recordings with id, title, status, created_at, and summary."""
    rows = db.list_recordings()
    if not rows:
        return "No recordings yet."
    lines: list[str] = []
    for row in rows[:30]:
        lines.append(
            f"- id={row['id']} | status={row['status']} | "
            f"created={row['created_at']} | title={row.get('title') or '(untitled)'} | "
            f"summary={(row.get('summary') or '')[:160]}"
        )
    return "\n".join(lines)


def get_transcript(recording_id: str) -> str:
    """Get the full transcript and summary for a recording by id."""
    row = db.get_recording(recording_id)
    if not row:
        return f"No recording found for id={recording_id}"
    return (
        f"Title: {row.get('title') or '(untitled)'}\n"
        f"Status: {row['status']}\n"
        f"Created: {row['created_at']}\n"
        f"Summary: {row.get('summary') or '(none)'}\n\n"
        f"Transcript:\n{row.get('transcript') or '(empty)'}"
    )


def search_transcripts(
    query: str,
    start_date: str = "",
    end_date: str = "",
) -> str:
    """Search recordings by meaning and keywords.

    Hybrid search limited to recording titles, summaries, and transcripts.
    start_date and end_date are optional inclusive YYYY-MM-DD bounds.
    Prefer hybrid_search when past chat messages might also matter.
    """
    hits = run_hybrid_search(
        query,
        source="recording",
        start_date=start_date or None,
        end_date=end_date or None,
    )
    return format_hits(hits, empty=f"No matching recordings for {query!r}.")


def hybrid_search(query: str, start_date: str = "", end_date: str = "") -> str:
    """Search recordings by meaning and by keywords, and chats by keywords only.

    Call this when the user asks about earlier conversations or what was said
    in a recording. Vector search covers recordings only. Chat messages are
    not embedded. Keyword (BM25) search still includes chat text.
    start_date and end_date are optional inclusive YYYY-MM-DD dates. When set,
    vector results include only recordings created in that window.
    Returns one ranked list of snippets with source type, ids, titles, and dates.
    """
    return format_hits(
        run_hybrid_search(query, start_date=start_date or None, end_date=end_date or None),
        empty="No matching chats or recordings.",
    )


@lru_cache
def get_agent():
    settings = get_settings()
    ensure_data_dirs()
    model = ChatOpenAI(
        model=settings.openai_model,
        api_key=settings.openai_api_key,
    )
    backend = FilesystemBackend(root_dir=str(AGENT_DIR), virtual_mode=True)
    tool_fns = [list_recordings, get_transcript, search_transcripts, hybrid_search]
    logger.info(
        "Registered agent tools: %s",
        ", ".join(fn.__name__ for fn in tool_fns),
    )
    print(
        "Registered agent tools: " + ", ".join(fn.__name__ for fn in tool_fns),
        flush=True,
    )
    return create_deep_agent(
        model=model,
        tools=tool_fns,
        system_prompt=SYSTEM_PROMPT,
        backend=backend,
    )


def _history_to_messages(messages: list[dict[str, Any]]) -> list[Any]:
    converted: list[Any] = []
    for msg in messages:
        role = msg["role"]
        content = msg["content"]
        if role == "user":
            converted.append(HumanMessage(content=content))
        elif role == "assistant":
            converted.append(AIMessage(content=content))
        elif role == "system":
            converted.append(SystemMessage(content=content))
    return converted


def _message_text(message: Any) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
            else:
                text = getattr(block, "text", None)
                if text:
                    parts.append(str(text))
        return "".join(parts)
    return str(content or "")


async def stream_agent_reply(
    *,
    history: list[dict[str, Any]],
    user_message: str,
    focus: str | None = None,
) -> AsyncIterator[str]:
    agent = get_agent()
    messages: list[Any] = []
    if focus:
        messages.append(SystemMessage(content=focus))
    messages.extend(_history_to_messages(history))
    messages.append(HumanMessage(content=user_message))
    accumulated = ""

    async for chunk in agent.astream(
        {"messages": messages},
        stream_mode="messages",
    ):
        # LangGraph may yield (message, metadata) tuples in messages mode.
        message = chunk[0] if isinstance(chunk, tuple) else chunk
        if not isinstance(message, AIMessage):
            continue
        text = _message_text(message)
        if not text:
            continue
        # Prefer token deltas when available; otherwise emit newly appended text.
        if text.startswith(accumulated):
            delta = text[len(accumulated) :]
            accumulated = text
        else:
            delta = text
            accumulated += text
        if delta:
            yield delta

    if not accumulated:
        # Non-streaming fallback if the graph only returned a final state.
        result = await agent.ainvoke({"messages": messages})
        final_messages = result.get("messages") or []
        for message in reversed(final_messages):
            if isinstance(message, AIMessage):
                text = _message_text(message)
                if text:
                    yield text
                    return
        yield "I couldn't generate a reply."
