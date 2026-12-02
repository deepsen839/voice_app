import asyncio
import json
import logging
import os
import re
import secrets
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Optional

import websockets
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from groq import AsyncGroq
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("voxai")

DEEPGRAM_API_KEY = os.getenv("DEEPGRAM_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
DG_STT_MODEL = os.getenv("DEEPGRAM_STT_MODEL", "nova-3")
DG_TTS_MODEL = os.getenv("DEEPGRAM_TTS_MODEL", "aura-2-thalia-en")
DG_LANGUAGE = os.getenv("DEEPGRAM_LANGUAGE", "en-US")
VOXAI_ACCESS_TOKEN = os.getenv("VOXAI_ACCESS_TOKEN", "").strip()
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
SYSTEM_PROMPT = os.getenv(
    "SYSTEM_PROMPT",
    "You are VoxAI, a friendly, concise, helpful voice assistant. Speak naturally. Keep spoken answers clear and reasonably brief. Reply in the language the user uses."
)


def transcript_from_message(message: dict) -> str:
    try:
        return message["channel"]["alternatives"][0].get("transcript", "").strip()
    except (KeyError, IndexError, TypeError):
        return ""


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not DEEPGRAM_API_KEY:
        log.warning("DEEPGRAM_API_KEY is not configured")
    if not GROQ_API_KEY:
        log.warning("GROQ_API_KEY is not configured")
    if not VOXAI_ACCESS_TOKEN:
        log.warning("VOXAI_ACCESS_TOKEN is not configured; public visitors can use your provider quota")
    yield


app = FastAPI(title="VoxAI Realtime Voice Assistant", version="2.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health():
    return {"status": "ok", "deepgram_configured": bool(DEEPGRAM_API_KEY), "groq_configured": bool(GROQ_API_KEY), "access_password_enabled": bool(VOXAI_ACCESS_TOKEN)}


@app.websocket("/ws/voice")
async def voice_socket(client_ws: WebSocket):
    await client_ws.accept()
    # Authenticate before opening paid provider connections. The browser sends
    # the shared access token as its first WebSocket message (not in the URL).
    try:
        auth_raw = await asyncio.wait_for(client_ws.receive_text(), timeout=15)
        auth_message = json.loads(auth_raw)
        supplied_token = str(auth_message.get("token", ""))
    except WebSocketDisconnect:
        return
    except (asyncio.TimeoutError, json.JSONDecodeError, TypeError):
        await client_ws.close(code=1008, reason="Authentication handshake required")
        return
    if VOXAI_ACCESS_TOKEN and not secrets.compare_digest(supplied_token, VOXAI_ACCESS_TOKEN):
        await client_ws.send_text(json.dumps({"type": "error", "message": "Access password is incorrect."}))
        await client_ws.close(code=1008, reason="Invalid access token")
        return
    await client_ws.send_text(json.dumps({"type": "authenticated"}))

    if not DEEPGRAM_API_KEY or not GROQ_API_KEY:
        await client_ws.send_text(json.dumps({"type": "error", "message": "Configure DEEPGRAM_API_KEY and GROQ_API_KEY in .env, then restart the server."}))
        await client_ws.close(code=1011)
        return

    selected_language = client_ws.query_params.get("language", DG_LANGUAGE)
    if selected_language not in {"en-US", "hi", "bn", "multi"}:
        selected_language = DG_LANGUAGE
    selected_voice = client_ws.query_params.get("voice", DG_TTS_MODEL)
    if selected_voice not in {"aura-2-thalia-en", "aura-2-asteria-en", "aura-2-luna-en", "aura-2-orion-en"}:
        selected_voice = DG_TTS_MODEL
    tts_supported = selected_language == "en-US"

    dg_url = (
        "wss://api.deepgram.com/v1/listen?"
        f"model={DG_STT_MODEL}&language={selected_language}&encoding=linear16&sample_rate=16000&channels=1"
        "&interim_results=true&smart_format=true&punctuate=true&vad_events=true&endpointing=350"
    )
    headers = {"Authorization": f"Token {DEEPGRAM_API_KEY}"}
    groq_client = AsyncGroq(api_key=GROQ_API_KEY)
    history = [{"role": "system", "content": SYSTEM_PROMPT}]
    response_task: Optional[asyncio.Task] = None
    utterance_parts: list[str] = []
    last_interim = ""
    closed = asyncio.Event()

    async def send_event(event: dict):
        if not closed.is_set():
            try:
                await client_ws.send_text(json.dumps(event, ensure_ascii=False))
            except Exception:
                closed.set()

    async def stream_answer(user_text: str):
        nonlocal history
        try:
            await send_event({"type": "user_final", "text": user_text})
            history.append({"role": "user", "content": user_text})
            # Keep the system instruction and a bounded conversation window.
            messages = [history[0]] + history[-12:]
            await send_event({"type": "assistant_start"})
            completion = await groq_client.chat.completions.create(
                model=GROQ_MODEL,
                messages=messages,
                temperature=0.6,
                max_completion_tokens=700,
                stream=True,
            )
            full_answer = ""
            tts_buffer = ""
            sentence_end = re.compile(r"(?<=[.!?।])\s+")
            async for chunk in completion:
                if closed.is_set():
                    return
                delta = chunk.choices[0].delta.content if chunk.choices else None
                if not delta:
                    continue
                full_answer += delta
                tts_buffer += delta
                await send_event({"type": "assistant_delta", "text": delta})
                # Send sentence-sized pieces to TTS as soon as practical.
                parts = sentence_end.split(tts_buffer, maxsplit=1)
                if len(parts) > 1:
                    speak_text = parts[0].strip()
                    tts_buffer = tts_buffer[len(parts[0]):].lstrip()
                    if speak_text:
                        await speak_chunk(speak_text)
            if tts_buffer.strip():
                await speak_chunk(tts_buffer.strip())
            if full_answer.strip():
                history.append({"role": "assistant", "content": full_answer.strip()})
            await send_event({"type": "assistant_done", "text": full_answer.strip()})
        except asyncio.CancelledError:
            await send_event({"type": "interrupted"})
            raise
        except Exception as exc:
            log.exception("Assistant response failed")
            await send_event({"type": "error", "message": f"Assistant error: {exc}"})

    async def speak_chunk(text: str):
        # Aura-2 WebSocket TTS: stream each response sentence to the browser.
        if not tts_supported:
            await send_event({"type": "tts_error", "message": "Aura-2 speech output is configured for English in this project. The response is available as text."})
            return
        tts_url = (
            "wss://api.deepgram.com/v1/speak?"
            f"model={selected_voice}&encoding=linear16&sample_rate=24000&container=none"
        )
        try:
            async with websockets.connect(
                tts_url,
                additional_headers=headers,
                ping_interval=20,
                close_timeout=2,
                max_size=8 * 1024 * 1024,
            ) as tts_ws:
                await tts_ws.send(json.dumps({"type": "Speak", "text": text}))
                await tts_ws.send(json.dumps({"type": "Flush"}))
                while True:
                    try:
                        frame = await asyncio.wait_for(tts_ws.recv(), timeout=15)
                    except asyncio.TimeoutError:
                        break
                    if isinstance(frame, bytes):
                        await client_ws.send_bytes(frame)
                    else:
                        try:
                            control = json.loads(frame)
                        except json.JSONDecodeError:
                            continue
                        if control.get("type") in {"Flushed", "Close"}:
                            break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("TTS chunk failed: %s", exc)
            await send_event({"type": "tts_error", "message": "Speech synthesis failed; the text response is still available."})

    try:
        async with websockets.connect(
            dg_url,
            additional_headers=headers,
            ping_interval=20,
            ping_timeout=20,
            close_timeout=3,
            max_size=8 * 1024 * 1024,
        ) as dg_ws:
            await send_event({"type": "ready", "message": "Connected to Deepgram streaming STT."})

            async def browser_to_deepgram():
                while not closed.is_set():
                    data = await client_ws.receive()
                    if data.get("type") == "websocket.disconnect":
                        closed.set()
                        break
                    if data.get("bytes") is not None:
                        await dg_ws.send(data["bytes"])
                    elif data.get("text"):
                        try:
                            control = json.loads(data["text"])
                        except json.JSONDecodeError:
                            continue
                        if control.get("type") == "interrupt":
                            if response_task and not response_task.done():
                                response_task.cancel()
                            utterance_parts.clear()
                            await send_event({"type": "interrupted"})

            async def deepgram_to_browser():
                nonlocal response_task, last_interim
                async for raw in dg_ws:
                    if closed.is_set():
                        break
                    if isinstance(raw, bytes):
                        continue
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    msg_type = msg.get("type")
                    if msg_type == "SpeechStarted":
                        await send_event({"type": "speech_started"})
                    if msg_type != "Results":
                        continue
                    text = transcript_from_message(msg)
                    is_final = bool(msg.get("is_final"))
                    speech_final = bool(msg.get("speech_final"))
                    if text and not is_final:
                        last_interim = text
                        await send_event({"type": "interim", "text": text})
                    if text and is_final:
                        utterance_parts.append(text)
                    if speech_final:
                        complete = " ".join(utterance_parts).strip() or text or last_interim
                        utterance_parts.clear()
                        last_interim = ""
                        if complete:
                            if response_task and not response_task.done():
                                response_task.cancel()
                            response_task = asyncio.create_task(stream_answer(complete))

            tasks = [asyncio.create_task(browser_to_deepgram()), asyncio.create_task(deepgram_to_browser())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            closed.set()
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        log.exception("Voice websocket failed")
        await send_event({"type": "error", "message": f"Connection error: {exc}"})
    finally:
        closed.set()
        if response_task and not response_task.done():
            response_task.cancel()
            await asyncio.gather(response_task, return_exceptions=True)
        try:
            await client_ws.close()
        except Exception:
            pass
