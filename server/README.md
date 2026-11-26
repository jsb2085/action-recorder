# Action Recorder Server

Python FastAPI service that stores recordings, transcribes and summarizes them with OpenAI, and chats about them with a LangChain deep agent.

## Setup

```bash
cd server
cp .env.example .env
# Edit .env: set OPENAI_API_KEY and API_BEARER_TOKEN
uv sync
uv run action-recorder-server
```

Listens on `0.0.0.0:8000` by default so your phone can reach this Mac over Wi-Fi.

## Auth

Every request (except `/health`) needs:

```
Authorization: Bearer <API_BEARER_TOKEN>
```

## Endpoints

- `POST /recordings` — multipart upload (`file`, optional `duration_seconds`)
- `GET /recordings` / `GET /recordings/{id}` / `GET /recordings/{id}/audio`
- `GET /threads` / `POST /threads` / `GET /threads/{id}`
- `POST /chat` — `{ "thread_id": "...", "message": "..." }` streams SSE
