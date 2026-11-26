from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse

from . import db
from .auth import require_auth
from .config import RECORDINGS_DIR, ensure_data_dirs, get_settings
from .schemas import (
    ChatRequest,
    InsightsDigestOut,
    MessageOut,
    RecordingOut,
    ThreadCreate,
    ThreadDetailOut,
    ThreadOut,
)
from .services.agent import stream_agent_reply
from .services.hybrid_search import start_backfill
from .services.process_recording import process_recording

logger = logging.getLogger(__name__)

settings = get_settings()

app = FastAPI(title="Action Recorder API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    ensure_data_dirs()
    db.init_db()
    # get_agent is cached; build it in this process so the new tools are loaded.
    from .services.agent import get_agent

    get_agent()
    start_backfill()


def _recording_focus(recording_id: str | None) -> str | None:
    if not recording_id:
        return None
    recording = db.get_recording(recording_id)
    if not recording:
        return None
    title = recording.get("title") or "(untitled)"
    return (
        "This conversation is about one specific recording. "
        f"recording_id={recording['id']}. title={title}. "
        "Call get_transcript with this recording_id before answering questions about it. "
        "Stay on this recording unless the user asks about others."
    )


def _recording_out(row: dict) -> RecordingOut:
    takeaways = row.get("takeaways")
    tasks = row.get("tasks")
    if takeaways is None or tasks is None:
        bundle = db.insights_for_recording(row["id"])
        takeaways = bundle["takeaways"]
        tasks = bundle["tasks"]
    return RecordingOut(
        id=row["id"],
        title=row.get("title"),
        status=row["status"],
        created_at=row["created_at"],
        duration_seconds=row.get("duration_seconds"),
        transcript=row.get("transcript"),
        summary=row.get("summary"),
        error=row.get("error"),
        takeaways=takeaways,
        tasks=tasks,
    )


@app.get("/")
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "action-recorder"}


@app.post(
    "/recordings",
    response_model=RecordingOut,
    dependencies=[Depends(require_auth)],
)
async def upload_recording(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    duration_seconds: Annotated[float | None, Form()] = None,
) -> RecordingOut:
    ensure_data_dirs()
    suffix = Path(file.filename or "recording.m4a").suffix or ".m4a"
    recording_id = str(uuid4())
    # create_recording generates its own id; keep filename aligned after insert.
    dest = RECORDINGS_DIR / f"pending{suffix}"

    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)

    row = db.create_recording(
        audio_path=str(dest),
        duration_seconds=duration_seconds,
    )
    recording_id = row["id"]
    final_path = RECORDINGS_DIR / f"{recording_id}{suffix}"
    dest.rename(final_path)
    row = db.update_recording(recording_id, audio_path=str(final_path)) or row

    background_tasks.add_task(process_recording, recording_id, str(final_path))
    return _recording_out(row)


@app.get(
    "/recordings",
    response_model=list[RecordingOut],
    dependencies=[Depends(require_auth)],
)
def list_recordings(
    q: Annotated[str | None, Query(description="Search title, transcript, and summary")] = None,
) -> list[RecordingOut]:
    return [_recording_out(row) for row in db.list_recordings(q)]


@app.delete(
    "/recordings/{recording_id}",
    status_code=204,
    dependencies=[Depends(require_auth)],
)
def delete_recording(recording_id: str) -> Response:
    if not db.delete_recording(recording_id):
        raise HTTPException(status_code=404, detail="Recording not found")
    return Response(status_code=204)


@app.get(
    "/recordings/{recording_id}",
    response_model=RecordingOut,
    dependencies=[Depends(require_auth)],
)
def get_recording(recording_id: str) -> RecordingOut:
    row = db.get_recording(recording_id)
    if not row:
        raise HTTPException(status_code=404, detail="Recording not found")
    return _recording_out(row)


@app.get(
    "/insights",
    response_model=InsightsDigestOut,
    dependencies=[Depends(require_auth)],
)
def get_insights(
    days: Annotated[int, Query(ge=1, le=31)] = 7,
    timezone_name: Annotated[
        str | None,
        Query(alias="timezone", description="IANA timezone, such as America/Denver"),
    ] = None,
) -> InsightsDigestOut:
    """Takeaways and tasks for today and the previous days, including empty days."""
    return InsightsDigestOut(
        **db.insights_digest(days=days, timezone_name=timezone_name)
    )


@app.get(
    "/recordings/{recording_id}/audio",
    dependencies=[Depends(require_auth)],
)
def get_recording_audio(recording_id: str) -> FileResponse:
    row = db.get_recording(recording_id)
    if not row:
        raise HTTPException(status_code=404, detail="Recording not found")
    path = Path(row["audio_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Audio file missing")
    media = "audio/mp4" if path.suffix.lower() in {".m4a", ".mp4"} else "application/octet-stream"
    return FileResponse(path, media_type=media, filename=path.name)


@app.get(
    "/threads",
    response_model=list[ThreadOut],
    dependencies=[Depends(require_auth)],
)
def list_threads() -> list[ThreadOut]:
    return [ThreadOut(**row) for row in db.list_threads()]


@app.post(
    "/threads",
    response_model=ThreadOut,
    dependencies=[Depends(require_auth)],
)
def create_thread(body: ThreadCreate | None = None) -> ThreadOut:
    payload = body or ThreadCreate()
    if payload.recording_id:
        recording = db.get_recording(payload.recording_id)
        if not recording:
            raise HTTPException(status_code=404, detail="Recording not found")
        existing = db.find_thread_for_recording(payload.recording_id)
        if existing:
            return ThreadOut(**existing)
        title = payload.title or f"Chat: {recording.get('title') or 'Untitled recording'}"
        return ThreadOut(
            **db.create_thread(title=title, recording_id=payload.recording_id)
        )
    return ThreadOut(**db.create_thread(title=payload.title))


@app.get(
    "/threads/{thread_id}",
    response_model=ThreadDetailOut,
    dependencies=[Depends(require_auth)],
)
def get_thread(thread_id: str) -> ThreadDetailOut:
    thread = db.get_thread(thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found")
    messages = [MessageOut(**m) for m in db.get_thread_messages(thread_id)]
    return ThreadDetailOut(**thread, messages=messages)


@app.delete(
    "/threads/{thread_id}",
    status_code=204,
    dependencies=[Depends(require_auth)],
)
def delete_thread(thread_id: str) -> Response:
    if not db.delete_thread(thread_id):
        raise HTTPException(status_code=404, detail="Thread not found")
    return Response(status_code=204)


@app.post("/chat", dependencies=[Depends(require_auth)])
async def chat(body: ChatRequest) -> StreamingResponse:
    if body.thread_id:
        thread = db.get_thread(body.thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found")
        thread_id = body.thread_id
    else:
        thread = db.create_thread()
        thread_id = thread["id"]

    focus = _recording_focus(thread.get("recording_id"))
    history = db.get_thread_messages(thread_id)
    db.add_message(thread_id, "user", body.message)

    async def event_stream():
        yield f"data: {json.dumps({'type': 'thread', 'thread_id': thread_id})}\n\n"
        parts: list[str] = []
        try:
            async for delta in stream_agent_reply(
                history=history,
                user_message=body.message,
                focus=focus,
            ):
                parts.append(delta)
                yield f"data: {json.dumps({'type': 'delta', 'text': delta})}\n\n"
            full = "".join(parts)
            db.add_message(thread_id, "assistant", full)
            yield f"data: {json.dumps({'type': 'done', 'text': full})}\n\n"
        except Exception as exc:  # noqa: BLE001
            logger.exception("Chat failed")
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
