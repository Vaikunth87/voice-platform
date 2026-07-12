"""
SessionLogger — records every turn of the conversation and saves the outcome.

Each call gets a unique session_id. Logs are saved to logs/<session_id>.json.
The frontend reads the log via SSE events pushed from the server.
"""
import json
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from loguru import logger


class SessionLogger:
    def __init__(self, session_id: str, client_id: str, customer_name: str):
        self.session_id = session_id
        self.client_id = client_id
        self.customer_name = customer_name
        self.started_at = datetime.now().isoformat()

        self.turns: list[dict] = []
        self.collected: dict[str, Any] = {}
        self.outcome: dict | None = None

        # Callbacks so the server can push events to the frontend
        self._event_callbacks: list[Callable] = []

        Path("logs").mkdir(exist_ok=True)
        self.log_path = Path(f"logs/{session_id}.json")

    # ── Event subscription ────────────────────────────────────────────────────

    def on_event(self, callback: Callable):
        """Register a callback to receive real-time events (for SSE)."""
        self._event_callbacks.append(callback)

    async def _emit(self, event_type: str, data: dict):
        """Broadcast an event to all registered callbacks."""
        event = {"type": event_type, "session_id": self.session_id, **data}
        for cb in self._event_callbacks:
            try:
                if asyncio.iscoroutinefunction(cb):
                    await cb(event)
                else:
                    cb(event)
            except Exception as e:
                logger.warning(f"Event callback error: {e}")

    # ── Logging ───────────────────────────────────────────────────────────────

    async def log_turn(self, speaker: str, text: str):
        """
        Record one conversational turn.
        speaker: "agent" or "customer"
        """
        turn = {
            "speaker": speaker,
            "text": text,
            "timestamp": datetime.now().isoformat(),
        }
        self.turns.append(turn)
        logger.info(f"[{speaker.upper()}] {text[:80]}...")
        await self._emit("transcript_turn", {"speaker": speaker, "text": text})
        self._autosave()

    async def update_collected(self, fields: dict):
        """Update collected field values and notify frontend."""
        updated = {k: v for k, v in fields.items() if v is not None}
        if updated:
            self.collected.update(updated)
            logger.info(f"Collected fields updated: {updated}")
            await self._emit("fields_updated", {"fields": self.collected})
            self._autosave()

    async def set_outcome(self, outcome: dict):
        """Record the final call outcome."""
        self.outcome = outcome
        logger.info(f"Call outcome: {outcome['result']}")
        await self._emit("call_outcome", {"outcome": outcome})
        self._save()

    # ── Persistence ───────────────────────────────────────────────────────────

    def _autosave(self):
        """Save current state without blocking."""
        try:
            self.log_path.write_text(json.dumps(self._to_dict(), ensure_ascii=False, indent=2))
        except Exception as e:
            logger.warning(f"Autosave failed: {e}")

    def _save(self):
        """Final save after call ends."""
        self.log_path.write_text(
            json.dumps(self._to_dict(), ensure_ascii=False, indent=2)
        )
        logger.info(f"Session saved to {self.log_path}")

    def _to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "client_id": self.client_id,
            "customer_name": self.customer_name,
            "started_at": self.started_at,
            "ended_at": datetime.now().isoformat(),
            "turns": self.turns,
            "collected": self.collected,
            "outcome": self.outcome,
        }
