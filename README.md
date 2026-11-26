# Action Recorder

iPhone Action Button voice recorder with a PC-hosted backend. Recordings are transcribed and summarized with OpenAI. Chat about past conversations through [assistant-ui](https://www.assistant-ui.com/docs) on Expo, backed by a LangChain deep agent.

## Layout

- `mobile/` — Expo React Native app (assistant-ui chat, library, settings)
- `server/` — FastAPI + deep agent on your Mac/PC

## Server

```bash
cd server
cp .env.example .env
# Set OPENAI_API_KEY and API_BEARER_TOKEN
uv sync
uv run action-recorder-server
```

The API listens on `0.0.0.0:8000`. Note your Mac’s LAN IP (e.g. `192.168.1.20`) for the phone.

## Mobile

Requires a **development build** (not Expo Go) so the Action Button control and microphone module are included.

```bash
cd mobile
npm install
# Plug in your iPhone, enable Developer Mode, then:
npx expo run:ios --device
```

Or open the generated `ios/` project in Xcode and press Run.

In the app **Settings** tab:

1. Set the server URL to `http://<your-mac-lan-ip>:8000`
2. Paste the same `API_BEARER_TOKEN` from `server/.env`

### Action Button

1. Install the development build on your iPhone 16
2. Open **Settings → Action Button → Controls**
3. Choose **Action Recorder** / Record
4. Press the Action Button to start recording; press again to stop

The first press opens the app (required for microphone permission and Live Activity). Recording continues in the background. When you stop, the file uploads to your PC for transcription and summary.

## Smoke checks

```bash
# Health
curl http://127.0.0.1:8000/health

# Upload (replace TOKEN)
curl -X POST http://127.0.0.1:8000/recordings \
  -H "Authorization: Bearer TOKEN" \
  -F "file=@/path/to/sample.m4a"
```

Then open the Library tab on the phone, play a recording, and ask Chat something like “What did I say in my latest recording?”
