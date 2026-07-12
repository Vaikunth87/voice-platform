"""
Voice AI Platform — FastAPI Server

Endpoints:
  POST /start-call        Create a Daily room and start the Pipecat agent
  GET  /events/{session}  SSE stream for live transcript + field updates
  GET  /session/{session} Get full session log (transcript + outcome)
  GET  /                  Serve the demo frontend

Usage:
  cp .env.example .env   # fill in your API keys
  python -m venv venv && source venv/bin/activate
  pip install -r requirements.txt
  uvicorn main:app --reload --port 8000
  open http://localhost:8000
"""
import asyncio
import json
import os
import uuid
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from src.core.session_logger import SessionLogger
from src.core.voice_agent import run_voice_agent

load_dotenv()

app = FastAPI(title="Voice AI Platform", version="0.1.0-demo")

# ── In-memory session store ───────────────────────────────────────────────────
# Maps session_id → SessionLogger
# In production: use Redis or a database
_sessions: dict[str, SessionLogger] = {}

# Event queues for SSE — maps session_id → asyncio.Queue of events
_event_queues: dict[str, asyncio.Queue] = {}


# ── Request / Response models ─────────────────────────────────────────────────

class StartCallRequest(BaseModel):
    customer_name: str = "Customer"
    customer_language: str = "hi"          # hi / ta / en
    client_config: str = "mrf_warranty"    # maps to config/clients/<name>.yaml


class StartCallResponse(BaseModel):
    session_id: str
    room_url: str
    status: str = "started"


# ── Daily.co helpers ──────────────────────────────────────────────────────────

async def create_daily_room() -> tuple[str, str]:
    """
    Create a Daily.co room and a meeting token for the bot.
    Returns (room_url, bot_token).
    """
    daily_key = os.environ.get("DAILY_API_KEY", "")
    if not daily_key:
        raise HTTPException(status_code=500, detail="DAILY_API_KEY not set in .env")

    headers = {"Authorization": f"Bearer {daily_key}", "Content-Type": "application/json"}

    async with httpx.AsyncClient() as client:
        # Create room (expires in 1 hour)
        room_resp = await client.post(
            "https://api.daily.co/v1/rooms",
            headers=headers,
            json={
                "properties": {
                    "exp": int(__import__("time").time()) + 3600,
                    "enable_chat": False,
                    "start_audio_off": False,
                }
            },
        )
        if room_resp.status_code != 200:
            raise HTTPException(status_code=500, detail=f"Daily room creation failed: {room_resp.text}")
        room_url: str = room_resp.json()["url"]
        room_name: str = room_resp.json()["name"]

        # Create a meeting token for the bot (owner = can speak immediately)
        token_resp = await client.post(
            "https://api.daily.co/v1/meeting-tokens",
            headers=headers,
            json={
                "properties": {
                    "room_name": room_name,
                    "is_owner": True,
                    "user_name": "AI Agent",
                }
            },
        )
        if token_resp.status_code != 200:
            raise HTTPException(status_code=500, detail=f"Daily token creation failed: {token_resp.text}")
        bot_token: str = token_resp.json()["token"]

    return room_url, bot_token


# ── Routes ────────────────────────────────────────────────────────────────────

@app.post("/start-call", response_model=StartCallResponse)
async def start_call(req: StartCallRequest):
    """
    1. Create a Daily.co room
    2. Spin up the Pipecat agent as a background task
    3. Return the room URL so the browser can join
    """
    session_id = str(uuid.uuid4())[:8]
    config_path = f"config/clients/{req.client_config}.yaml"

    if not Path(config_path).exists():
        raise HTTPException(status_code=404, detail=f"Client config not found: {config_path}")

    # Create event queue for this session's SSE stream
    queue: asyncio.Queue = asyncio.Queue()
    _event_queues[session_id] = queue

    # Create session logger and wire it to the SSE queue
    session_log = SessionLogger(
        session_id=session_id,
        client_id=req.client_config,
        customer_name=req.customer_name,
    )

    async def push_to_queue(event: dict):
        await queue.put(event)

    session_log.on_event(push_to_queue)
    _sessions[session_id] = session_log

    # Create Daily room
    room_url, bot_token = await create_daily_room()
    logger.info(f"Session {session_id} | Room: {room_url}")

    # Run agent in background
    customer = {
        "name": req.customer_name,
        "language": req.customer_language,
    }
    asyncio.create_task(
        _run_agent_safe(
            session_id, room_url, bot_token, config_path, customer, session_log
        )
    )

    return StartCallResponse(session_id=session_id, room_url=room_url)


async def _run_agent_safe(
    session_id, room_url, bot_token, config_path, customer, session_log
):
    """Wrapper that catches errors so they don't silently kill the server."""
    try:
        await run_voice_agent(
            room_url=room_url,
            token=bot_token,
            client_config_path=config_path,
            customer=customer,
            session_id=session_id,
            session_logger=session_log,
        )
    except Exception as e:
        logger.error(f"Agent error in session {session_id}: {e}")
        queue = _event_queues.get(session_id)
        if queue:
            await queue.put({"type": "error", "message": str(e)})


@app.get("/events/{session_id}")
async def session_events(session_id: str):
    """
    Server-Sent Events stream.
    The frontend listens here to receive live transcript turns, field updates, and the final outcome.
    """
    if session_id not in _event_queues:
        raise HTTPException(status_code=404, detail="Session not found")

    queue = _event_queues[session_id]

    async def event_generator():
        # Send a connected confirmation
        yield {"data": json.dumps({"type": "connected", "session_id": session_id})}

        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=30.0)
                yield {"data": json.dumps(event)}

                # Stop streaming after final outcome
                if event.get("type") in ("call_outcome", "error"):
                    break
            except asyncio.TimeoutError:
                # Send a heartbeat to keep the connection alive
                yield {"data": json.dumps({"type": "ping"})}

    return EventSourceResponse(event_generator())


@app.get("/session/{session_id}")
async def get_session(session_id: str):
    """Return the full session log (transcript + collected data + outcome)."""
    log_path = Path(f"logs/{session_id}.json")
    if not log_path.exists():
        raise HTTPException(status_code=404, detail="Session not found")
    return json.loads(log_path.read_text())


@app.get("/health")
async def health():
    return {"status": "ok", "version": "0.1.0-demo"}


# ── Serve frontend ────────────────────────────────────────────────────────────
app.mount("/static", StaticFiles(directory="frontend"), name="static")

@app.get("/")
async def serve_frontend():
    return FileResponse("frontend/index.html")


# ── Dev runner ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=True)
