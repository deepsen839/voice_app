# VoxAI — Realtime Deepgram + Groq Voice Assistant

A browser-based, continuous voice assistant built with FastAPI WebSockets. This deployment package preserves the uploaded project's real-time architecture rather than converting it to Streamlit.

## Features

- Continuous browser microphone capture over a secure WebSocket when hosted with HTTPS.
- Deepgram Nova-3 streaming speech-to-text with interim results and endpointing.
- Groq chat completion streaming (`openai/gpt-oss-20b` by default).
- Deepgram Aura-2 text-to-speech streamed back to the browser.
- Browser-side voice activity detection for barge-in; speaking while VoxAI is talking stops playback and cancels the active answer.
- English, Hindi, Bengali and multilingual speech-recognition selections.
- Optional shared access password. The password is sent in the first WebSocket message, not in the URL. Configure it before making the app public.
- `/health` endpoint for hosting-platform health checks.
- Docker and Render deployment configuration.

## Architecture

1. The browser captures mono microphone audio and converts it to 16 kHz PCM16.
2. FastAPI relays audio through `/ws/voice` to Deepgram Nova-3.
3. Deepgram interim/final transcripts update the browser. A completed utterance is sent to Groq.
4. Groq streams answer text back to the UI.
5. Sentence-sized answer chunks are sent to Deepgram Aura-2 and streamed as PCM audio to the browser.
6. Browser VAD detects speech during playback and sends an interrupt event. The backend cancels the current generation/TTS task.

## Provider requirements

- Deepgram API key with Speech-to-Text and Text-to-Speech access.
- Groq API key with access to the configured chat model.
- A modern browser with microphone access.

Deepgram and Groq credentials are stored on the server, never in browser JavaScript. API usage is billed/limited by the provider accounts associated with those keys.

## Run locally

Python 3.11 or newer is recommended.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
```

Edit `.env` and set `DEEPGRAM_API_KEY`, `GROQ_API_KEY`, and a long random `VOXAI_ACCESS_TOKEN`.

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Open <http://localhost:8000>, enter the access password, allow microphone access, and start the conversation. The health endpoint is <http://localhost:8000/health>.

## Deploy online with Render (recommended path)

This repository includes `render.yaml` for Render Blueprint deployment. Render supports WebSocket connections on Web Services, terminates TLS for HTTPS/WSS, and uses the `PORT` environment variable. See the official [Render Web Services documentation](https://render.com/docs/web-services), [FastAPI deployment guide](https://render.com/docs/deploy-fastapi), and [Blueprint health-check documentation](https://render.com/docs/health-checks).

### A. Push this project to GitHub

1. Extract the ZIP archive.
2. Create a new empty GitHub repository, for example `voxai-realtime`.
3. From the extracted `voxai_groq_deepgram` directory, run:

```bash
git init
git add .
git commit -m "Prepare VoxAI realtime deployment"
git branch -M main
git remote add origin https://github.com/YOUR_GITHUB_USERNAME/voxai-realtime.git
git push -u origin main
```

Do not commit `.env` or paste API keys into source files. `.gitignore` excludes `.env`.

### B. Deploy using the Blueprint file

1. Sign in at <https://render.com/> and connect your GitHub account.
2. In the Render dashboard, choose **New → Blueprint**.
3. Select the `voxai-realtime` repository and branch `main`.
4. Render reads `render.yaml`. Confirm the service settings and create/deploy it.
5. Open the created service's **Environment** page and set these secret values:
   - `DEEPGRAM_API_KEY`: your Deepgram key.
   - `GROQ_API_KEY`: your Groq key.
   - `VOXAI_ACCESS_TOKEN`: a long, unique password that you will enter in the VoxAI page.
6. Save the environment variables and redeploy if Render requests it.
7. Wait for the deploy to become **Live**. Open the generated `https://YOUR-SERVICE.onrender.com` URL.
8. Enter the same `VOXAI_ACCESS_TOKEN` in the Access password field, allow microphone permission, and start a conversation.

The Blueprint uses Render's free plan as a starting point. Free web services can spin down after 15 minutes without inbound traffic and may take time to wake. This can interrupt or delay a live voice session. For frequent/production use, select an always-on paid instance. Check Render's current plan limits and pricing before choosing a plan.

### C. Manual Render setup (if you do not use Blueprint)

Create **New → Web Service**, connect the GitHub repository, choose the **Python** runtime, and set:

- Root Directory: `.` (or leave blank)
- Build Command: `pip install -r requirements.txt`
- Start Command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Health Check Path: `/health`

Add the same environment variables listed above. Keep the service's public URL on HTTPS; the browser automatically uses `wss://` when the page is loaded over HTTPS.

## Deploy with Docker on another host

The Dockerfile uses the platform-provided `PORT` variable (defaulting to 8000 locally) and runs as a non-root user.

```bash
cp .env.example .env
# Edit .env with the provider keys and VOXAI_ACCESS_TOKEN
docker compose up --build -d
```

Open <http://localhost:8000>. Stop with:

```bash
docker compose down
```

For a cloud host, use a platform that supports ASGI applications and persistent WebSocket connections, expose the container's `$PORT`, and terminate TLS at the platform/reverse proxy. Do not expose the app over plain HTTP on the public internet because browsers require a secure context for microphone access.

## Environment variables

| Variable | Purpose | Default |
|---|---|---|
| `DEEPGRAM_API_KEY` | Deepgram API key | Required |
| `GROQ_API_KEY` | Groq API key | Required |
| `VOXAI_ACCESS_TOKEN` | Optional shared page access password; strongly recommended for public hosting | Empty |
| `GROQ_MODEL` | Groq chat model | `openai/gpt-oss-20b` |
| `DEEPGRAM_STT_MODEL` | Streaming STT model | `nova-3` |
| `DEEPGRAM_TTS_MODEL` | Aura-2 voice | `aura-2-thalia-en` |
| `DEEPGRAM_LANGUAGE` | Default STT language | `en-US` |
| `SYSTEM_PROMPT` | Assistant behavior | VoxAI default |
| `LOG_LEVEL` | Python logging level | `INFO` |
| `PORT` | HTTP server port supplied by host | `8000` locally; Render supplies its own |

## Language and TTS notes

The UI offers English (`en-US`), Hindi (`hi`), Bengali (`bn`) and multilingual (`multi`) recognition. The configured Aura-2 voices in this project are English voices. Hindi/Bengali recognition can work, but the current code disables Aura-2 speech output for those language selections; the response remains visible as text. Select English to hear Aura-2 output.

## Troubleshooting

- **Microphone permission error:** use `localhost` locally or an HTTPS URL in production; allow microphone access in the browser.
- **WebSocket connection fails:** verify the service is Live, the public page uses HTTPS, the host supports WebSockets, and the browser console/server logs show no upstream connection errors.
- **Incorrect access password:** set `VOXAI_ACCESS_TOKEN` in the host's environment and enter the exact same value in the page. If you change it, restart/redeploy the service.
- **Deepgram/Groq configuration error:** confirm the environment variables are set in the hosting dashboard, without quotes or extra spaces, then redeploy/restart.
- **No speech output in Hindi/Bengali:** this package currently uses English Aura-2 voices; text answers are still shown.
- **Free service wakes slowly:** free Render services spin down when idle. Use an always-on paid instance for low-latency, ongoing voice sessions.

## Security and production notes

- Set `VOXAI_ACCESS_TOKEN` before exposing the service publicly. Without it, anyone who reaches the page can use your configured provider quota.
- Use a long, unique access password and keep provider keys in the hosting dashboard's secret/environment settings.
- Restrict access further (for example, add per-user authentication and rate limiting) before offering the service to many users.
- Do not commit `.env`, API keys, or access passwords to Git.
- Review Deepgram and Groq usage limits, billing, privacy and data-retention settings for your use case.
- This is a single-process prototype deployment. For multi-instance production scaling, add shared session management, authentication, usage controls and observability.

## Project structure

```text
voxai_groq_deepgram/
├── app/
│   ├── main.py                 # FastAPI + Deepgram + Groq WebSocket pipeline
│   └── static/
│       ├── index.html          # Browser UI, microphone, playback and barge-in
│       └── pcm-worklet.js      # PCM16 capture/resampling + RMS meter
├── .dockerignore
├── .env.example
├── .gitignore
├── Dockerfile
├── docker-compose.yml
├── render.yaml                 # Render Blueprint deployment
├── requirements.txt
└── README.md
```
