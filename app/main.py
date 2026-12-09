from __future__ import annotations

import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import VoiceResponse

from . import llm
from .triage import IntakeSession, deterministic_reply

load_dotenv()
ROOT = Path(__file__).resolve().parent
SESSIONS: dict[str, IntakeSession] = {}
HANDOFF_SUMMARIES: dict[str, dict[str, Any]] = {}
SESSION_LOCK = asyncio.Lock()


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    SESSIONS.clear()
    HANDOFF_SUMMARIES.clear()


app = FastAPI(title="AutoCall Assist", version="0.1.0", lifespan=lifespan)


def validate_twilio_signature(request: Request, body: bytes, signature: str | None) -> bool:
    token = os.getenv("TWILIO_AUTH_TOKEN")
    if not token:
        return not os.getenv("PUBLIC_BASE_URL")  # Permit local text demos, reject unsigned public webhooks.
    if not signature:
        return False
    validator = RequestValidator(token)
    public_base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    url = f"{public_base}{request.url.path}" if public_base else str(request.url)
    if request.url.query:
        url = f"{url}?{request.url.query}"
    form = {}
    try:
        from urllib.parse import parse_qsl

        form = dict(parse_qsl(body.decode("utf-8"), keep_blank_values=True))
    except UnicodeDecodeError:
        return False
    return validator.validate(url, form, signature)


def validate_twilio_websocket(websocket: WebSocket) -> bool:
    token = os.getenv("TWILIO_AUTH_TOKEN")
    if not token:
        return not os.getenv("PUBLIC_BASE_URL")  # Permit local text demos, reject unsigned public sockets.
    signature = websocket.headers.get("x-twilio-signature")
    public_base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not signature or not public_base.startswith("https://"):
        return False
    validator = RequestValidator(token)
    url = f"{public_base}{websocket.url.path}"
    # Twilio's WebSocket handshake uses the same signature scheme as webhooks.
    # The trailing-slash retry follows Twilio's documented handshake guidance.
    return validator.validate(url, {}, signature) or validator.validate(f"{url}/", {}, signature)


@app.get("/", response_class=HTMLResponse)
async def home() -> str:
    return (ROOT / "static" / "index.html").read_text(encoding="utf-8")


@app.get("/health", response_class=PlainTextResponse)
async def health() -> str:
    return "ok"


@app.get("/api/status")
async def status() -> dict[str, Any]:
    return {
        "llm_configured": llm.configured(),
        "public_url_configured": bool(os.getenv("PUBLIC_BASE_URL")),
        "active_cases": len(SESSIONS),
        "mode": "AI endpoint" if llm.configured() else "local demo fallback",
    }


@app.post("/api/demo/chat")
async def demo_chat(payload: dict[str, Any]) -> dict[str, Any]:
    session_id = str(payload.get("session_id") or f"demo-{secrets.token_hex(6)}")
    caller_text = str(payload.get("text", "")).strip()
    if not caller_text:
        return {"session_id": session_id, "reply": "Tell me what is happening with the vehicle.", "case": None}
    async with SESSION_LOCK:
        session = SESSIONS.setdefault(session_id, IntakeSession(session_id=session_id))
    if llm.configured():
        try:
            answer = await llm.reply(session, caller_text)
        except Exception:
            answer = deterministic_reply(session, caller_text)
    else:
        answer = deterministic_reply(session, caller_text)
    session.transcript.append({"role": "assistant", "text": answer[:1000]})
    return {"session_id": session_id, "reply": answer, "case": session.to_dict()}


@app.post("/api/demo/reset")
async def demo_reset(payload: dict[str, Any]) -> dict[str, str]:
    session_id = str(payload.get("session_id", ""))
    SESSIONS.pop(session_id, None)
    return {"status": "reset"}


@app.post("/twiml")
async def twiml(request: Request) -> Response:
    raw_body = await request.body()
    if not validate_twilio_signature(request, raw_body, request.headers.get("X-Twilio-Signature")):
        return PlainTextResponse("Invalid Twilio signature", status_code=403)

    base_url = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not base_url.startswith("https://"):
        return PlainTextResponse("Set PUBLIC_BASE_URL to the public HTTPS app URL first.", status_code=503)

    voice = VoiceResponse()
    connect = voice.connect(action=f"{base_url}/handoff", method="POST")
    relay_options: dict[str, str] = {
        "url": base_url.replace("https://", "wss://", 1) + "/ws",
        "welcome_greeting": (
            "Welcome to AutoCall Assist. I can capture a vehicle service issue for a human technician. "
            "If there is smoke, fire, a fuel leak, brake or steering failure, move to safety if possible "
            "and contact local emergency or roadside help. What is happening?"
        ),
        "tts_provider": os.getenv("TWILIO_TTS_PROVIDER", "ElevenLabs"),
        "transcription_provider": os.getenv("TWILIO_TRANSCRIPTION_PROVIDER", "Deepgram"),
        "transcription_language": os.getenv("TWILIO_TRANSCRIPTION_LANGUAGE", "multi"),
        "interruptible": "any",
        "hints": "vehicle, engine, warning light, diagnostic code, DTC, brake, steering, smoke, roadside assistance",
        "speech_timeout": "1200",
        "application_reconnect": "true",
    }
    configured_voice = os.getenv("TWILIO_VOICE", "").strip()
    if configured_voice:
        relay_options["voice"] = configured_voice
    relay = connect.conversation_relay(
        **relay_options,
    )
    relay.parameter(name="product", value="vehicle-service-intake")
    return Response(content=str(voice), media_type="text/xml")


@app.post("/handoff")
async def handoff(request: Request) -> Response:
    raw_body = await request.body()
    if not validate_twilio_signature(request, raw_body, request.headers.get("X-Twilio-Signature")):
        return PlainTextResponse("Invalid Twilio signature", status_code=403)
    from urllib.parse import parse_qsl

    form = dict(parse_qsl(raw_body.decode("utf-8"), keep_blank_values=True))
    handoff_payload: dict[str, Any] = {}
    try:
        handoff_payload = json.loads(form.get("HandoffData", "{}"))
    except (TypeError, json.JSONDecodeError):
        pass

    voice = VoiceResponse()
    target_number = os.getenv("HUMAN_HANDOFF_NUMBER", "").strip()
    if target_number and handoff_payload.get("reason") in {"urgent-safety", "human-request"}:
        token = secrets.token_urlsafe(18)
        HANDOFF_SUMMARIES[token] = {
            "priority": "URGENT SAFETY HANDOFF" if handoff_payload.get("reason") == "urgent-safety" else "HUMAN ADVISOR REQUEST",
            "vehicle": str(handoff_payload.get("vehicle", "Not captured"))[:140],
            "symptom": str(handoff_payload.get("symptom", "Not captured"))[:280],
            "dtc_codes": [str(code)[:8] for code in handoff_payload.get("dtc_codes", [])[:8]],
            "safety_flags": [str(flag)[:80] for flag in handoff_payload.get("safety_flags", [])[:8]],
        }
        dial = voice.dial(timeout=25)
        dial.number(target_number, url=f"{os.getenv('PUBLIC_BASE_URL').rstrip('/')}/handoff/whisper?token={token}", method="POST")
        voice.say("The service advisor could not be reached. Please contact local roadside assistance or your service center.")
        voice.hangup()
    else:
        voice.say("I could not connect you to a service advisor. Please contact your service center or local roadside assistance.")
        voice.hangup()
    return Response(content=str(voice), media_type="text/xml")


@app.post("/handoff/whisper")
async def handoff_whisper(request: Request) -> Response:
    raw_body = await request.body()
    if not validate_twilio_signature(request, raw_body, request.headers.get("X-Twilio-Signature")):
        return PlainTextResponse("Invalid Twilio signature", status_code=403)
    token = request.query_params.get("token", "")
    summary = HANDOFF_SUMMARIES.pop(token, None) if token else None
    voice = VoiceResponse()
    if summary:
        codes = ", ".join(summary["dtc_codes"]) if summary["dtc_codes"] else "none captured"
        flags = ", ".join(summary["safety_flags"]) if summary["safety_flags"] else "none reported"
        whisper = (
            f"{summary['priority']}. Vehicle: {summary['vehicle']}. "
            f"Reported symptom: {summary['symptom']}. Diagnostic codes: {codes}. "
            f"Safety flags: {flags}."
        )
    else:
        whisper = "The caller requested a human service advisor. No diagnostic summary is available."
    voice.say(whisper)
    return Response(content=str(voice), media_type="text/xml")


async def send_text(websocket: WebSocket, text: str, *, last: bool = True) -> None:
    await websocket.send_text(json.dumps({"type": "text", "token": text, "last": last, "interruptible": True}))


async def stream_to_twilio(websocket: WebSocket, session: IntakeSession, caller_text: str) -> str:
    pending: str | None = None
    sent_any = False
    parts: list[str] = []
    try:
        async for token in llm.stream_reply(session, caller_text):
            parts.append(token)
            if pending is not None:
                await send_text(websocket, pending, last=False)
                sent_any = True
            pending = token
        if pending is not None:
            await send_text(websocket, pending, last=True)
            sent_any = True
        answer = "".join(parts).strip() or "I did not catch that. Could you repeat the symptom?"
        if not sent_any:
            await send_text(websocket, answer, last=True)
    except Exception:
        if sent_any:
            # Finish the caller-facing turn cleanly if the provider disconnects mid-stream.
            await send_text(websocket, " I am having trouble finishing that response. A service advisor can help.", last=True)
            answer = "".join(parts).strip() + " I am having trouble finishing that response. A service advisor can help."
        else:
            answer = deterministic_reply(session, caller_text)
            await send_text(websocket, answer, last=True)
    session.transcript.append({"role": "assistant", "text": answer[:1000]})
    return answer


async def send_handoff(websocket: WebSocket, session: IntakeSession, reason: str) -> None:
    payload = {
        "reason": reason,
        "session_id": session.session_id,
        "vehicle": session.vehicle,
        "symptom": session.urgent_report or session.symptom,
        "dtc_codes": session.dtc_codes,
        "safety_flags": session.safety_flags,
        "urgency": session.urgency,
    }
    await websocket.send_text(json.dumps({"type": "end", "handoffData": json.dumps(payload)}))


@app.websocket("/ws")
async def relay_socket(websocket: WebSocket) -> None:
    if not validate_twilio_websocket(websocket):
        await websocket.close(code=1008, reason="Invalid Twilio signature")
        return
    await websocket.accept()
    session_id = ""
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                continue
            kind = message.get("type")
            if kind == "setup":
                session_id = str(message.get("sessionId") or f"call-{secrets.token_hex(6)}")
                async with SESSION_LOCK:
                    SESSIONS.setdefault(session_id, IntakeSession(session_id=session_id))
            elif kind == "prompt" and message.get("last", True):
                prompt = str(message.get("voicePrompt", "")).strip()
                if not prompt:
                    continue
                async with SESSION_LOCK:
                    if not session_id:
                        session_id = f"call-{secrets.token_hex(6)}"
                    session = SESSIONS.setdefault(session_id, IntakeSession(session_id=session_id))
                if llm.configured():
                    answer = await stream_to_twilio(websocket, session, prompt)
                else:
                    answer = deterministic_reply(session, prompt)
                    session.transcript.append({"role": "assistant", "text": answer[:1000]})
                    await send_text(websocket, answer)
                if session.human_handoff:
                    await asyncio.sleep(2.0)
                    await send_handoff(websocket, session, session.handoff_reason or "human-request")
            elif kind == "interrupt":
                # Twilio has already stopped speech playback; the next prompt resumes intake.
                continue
            elif kind in {"error", "end"}:
                break
    except WebSocketDisconnect:
        pass

