"""
VoiceAgent — Pipecat 1.2.1 real-time voice pipeline.

Pipeline (frames flow left to right):
  Daily input → Sarvam STT → TranscriptCapture → LLM context (user)
              → Groq LLM → AgentLogger → Sarvam TTS → Daily output
              → LLM context (assistant)

Key design decisions:
- LLM speaks naturally in Hindi/Tamil — no special format markers
- TranscriptCapture logs customer speech (TranscriptionFrame from STT)
- AgentLogger buffers LLM text chunks and logs them as complete utterances
- At call end: one Groq API call extracts structured fields from full transcript
- Outcome is evaluated by FlowEngine, pushed to SSE, saved to log file
"""
import asyncio
import json
import os
from typing import Any

import httpx
from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    Frame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    TextFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transcriptions.language import Language
from pipecat.transports.daily.transport import DailyParams, DailyTransport

from src.core.flow_engine import FlowEngine
from src.core.session_logger import SessionLogger
from src.integrations.webhook import post_outcome


# ── Customer speech logger ────────────────────────────────────────────────────

class TranscriptCapture(FrameProcessor):
    """
    Listens for finalized STT output (TranscriptionFrame) and logs the
    customer's words to the SessionLogger.

    IMPORTANT: Must call super().process_frame() first — this is what sets
    __started=True (via __start()) when StartFrame arrives. Without it,
    push_frame() silently drops every frame because _check_started() returns False.
    """

    def __init__(self, session_logger: SessionLogger, **kwargs):
        super().__init__(**kwargs)
        self._log = session_logger

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        # Let base class handle system frames (StartFrame, CancelFrame, etc.)
        # This sets __started=True so push_frame() works correctly.
        await super().process_frame(frame, direction)

        # Log customer utterances.
        # NOTE: SarvamSTT creates TranscriptionFrame with finalized=False (the default)
        # even though it only emits frames for completed utterances (no interim results).
        # Checking frame.finalized would silently drop every customer turn, so we log
        # all TranscriptionFrames that have non-empty text.
        if isinstance(frame, TranscriptionFrame) and frame.text.strip():
            asyncio.create_task(self._log.log_turn("customer", frame.text))

        # Pass every frame downstream unchanged
        await self.push_frame(frame, direction)


# ── Agent speech logger ───────────────────────────────────────────────────────

class AgentLogger(FrameProcessor):
    """
    Buffers streamed LLM TextFrame chunks and logs the complete agent
    utterance when LLMFullResponseEndFrame arrives.
    Passes ALL frames through unchanged — no modifications to the pipeline flow.

    IMPORTANT: Must call super().process_frame() first — see TranscriptCapture.
    """

    def __init__(self, session_logger: SessionLogger, **kwargs):
        super().__init__(**kwargs)
        self._log = session_logger
        self._buffer = ""
        self._active = False

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        # Let base class handle system frames first
        await super().process_frame(frame, direction)

        if isinstance(frame, LLMFullResponseStartFrame):
            self._buffer = ""
            self._active = True

        elif isinstance(frame, TextFrame) and self._active:
            self._buffer += frame.text

        elif isinstance(frame, LLMFullResponseEndFrame):
            self._active = False
            text = self._buffer.strip()
            if text:
                asyncio.create_task(self._log.log_turn("agent", text))
            self._buffer = ""

        # Always pass frames through unchanged
        await self.push_frame(frame, direction)


# ── Post-call field extraction ────────────────────────────────────────────────

async def extract_fields_from_transcript(turns: list[dict], groq_api_key: str) -> dict:
    """
    After the call ends, send the full transcript to Groq to extract
    structured warranty claim fields. Returns a dict of field values.
    """
    if not turns:
        return {}

    transcript = "\n".join(
        f"{t['speaker'].upper()}: {t['text']}" for t in turns
    )

    messages = [
        {
            "role": "system",
            "content": (
                "You are a data extraction assistant. "
                "Extract warranty claim fields from the call transcript. "
                "Return ONLY valid JSON. If a field was not mentioned, use null."
            ),
        },
        {
            "role": "user",
            "content": (
                "Extract these fields from the warranty claim call transcript:\n"
                "- purchase_date: when the tyre was purchased (string, e.g. 'March 2024')\n"
                "- dealer_name: name of the dealer\n"
                "- tyre_model: MRF tyre model name\n"
                "- complaint_description: what problem the customer described\n"
                "- km_driven: approximate kilometres driven (number or null)\n"
                "- detected_language: language spoken by customer (hi/ta/en)\n\n"
                f"TRANSCRIPT:\n{transcript}\n\n"
                'Return ONLY JSON: {"purchase_date": ..., "dealer_name": ..., '
                '"tyre_model": ..., "complaint_description": ..., '
                '"km_driven": ..., "detected_language": ...}'
            ),
        },
    ]

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {groq_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "llama-3.3-70b-versatile",
                    "messages": messages,
                    "response_format": {"type": "json_object"},
                    "temperature": 0.1,
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            fields = json.loads(content)
            logger.info(f"Extracted fields: {fields}")
            return fields
    except Exception as e:
        logger.error(f"Field extraction failed: {e}")
        return {}


# ── Main agent runner ─────────────────────────────────────────────────────────

async def run_voice_agent(
    room_url: str,
    token: str,
    client_config_path: str,
    customer: dict,
    session_id: str,
    session_logger: SessionLogger,
):
    """
    Set up and run the Pipecat pipeline for one call session.

    Args:
        room_url:           Daily.co room URL the bot joins
        token:              Daily.co bot meeting token
        client_config_path: Path to YAML config, e.g. config/clients/mrf_warranty.yaml
        customer:           {name, language} dict
        session_id:         Unique ID for this session
        session_logger:     Pre-created logger, already wired to SSE queue
    """
    flow = FlowEngine(client_config_path)
    customer_name = customer.get("name", "Customer")
    language = customer.get("language", flow.config.get("default_language", "hi"))
    groq_key = os.environ["GROQ_API_KEY"]

    # ── Transport ─────────────────────────────────────────────────────────────
    transport = DailyTransport(
        room_url=room_url,
        token=token,
        bot_name="MRF Warranty Agent",
        params=DailyParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            vad_enabled=True,
            vad_analyzer=SileroVADAnalyzer(),
            vad_audio_passthrough=True,
        ),
    )

    # ── Language mapping ──────────────────────────────────────────────────────
    # Map UI language code (hi / ta / en) → Sarvam's required "xx-IN" format.
    # Language.HI_IN has value "hi-IN", Language.TA_IN has "ta-IN", etc.
    # Using the short codes (Language.HI = "hi") sends "hi" which Sarvam rejects;
    # it needs the full regional code ("hi-IN") to select the correct voice model.
    _lang_map: dict[str, Language] = {
        "hi": Language.HI_IN,   # Hindi   → hi-IN
        "ta": Language.TA_IN,   # Tamil   → ta-IN
        "en": Language.EN_IN,   # English → en-IN
    }
    tts_language = _lang_map.get(language, Language.HI_IN)
    logger.info(f"TTS language set to: {tts_language} (customer language: {language})")

    # ── AI Services ───────────────────────────────────────────────────────────
    stt = SarvamSTTService(api_key=os.environ["SARVAM_API_KEY"])

    # CRITICAL: set target_language_code to match the spoken language.
    # Defaulting to en-IN causes Sarvam to fail to pronounce Hindi/Tamil text,
    # resulting in zero audible output from the bot.
    tts = SarvamTTSService(
        api_key=os.environ["SARVAM_API_KEY"],
        settings=SarvamTTSService.Settings(
            model="bulbul:v2",
            language=tts_language,          # e.g. "hi-IN" for Hindi
            voice="anushka",                # female voice, works for all Indian langs
            pace=1.0,
            enable_preprocessing=True,      # cleans up mixed-script text
        ),
    )

    llm = OpenAILLMService(
        api_key=groq_key,
        model="llama-3.3-70b-versatile",
        base_url="https://api.groq.com/openai/v1",
    )

    # ── LLM conversation context ──────────────────────────────────────────────
    system_prompt = flow.build_system_prompt(customer_name)
    context = LLMContext(
        messages=[{"role": "system", "content": system_prompt}]
    )
    context_aggregator = LLMContextAggregatorPair(context)

    # ── Logging processors ────────────────────────────────────────────────────
    transcript_capture = TranscriptCapture(session_logger)
    agent_logger = AgentLogger(session_logger)

    # ── Pipeline ──────────────────────────────────────────────────────────────
    pipeline = Pipeline(
        [
            transport.input(),               # mic audio in from Daily room
            stt,                             # Sarvam: speech → text
            transcript_capture,              # log customer speech
            context_aggregator.user(),       # add customer text to LLM context
            llm,                             # Groq: generate response
            agent_logger,                    # log agent response text
            tts,                             # Sarvam: text → speech
            transport.output(),              # play audio in Daily room
            context_aggregator.assistant(),  # add agent text to LLM context
        ]
    )

    runner = PipelineRunner()
    task = PipelineTask(pipeline, params=PipelineParams(allow_interruptions=True))

    # ── Greet customer when they join ─────────────────────────────────────────
    # NOTE: Pipecat event handlers always receive the transport as the first arg.
    @transport.event_handler("on_participant_joined")
    async def on_participant_joined(transport, participant):
        # Skip if this is the bot's own local participant joining
        if participant.get("info", {}).get("isLocal", False):
            return

        pid = participant.get("id", "unknown")
        logger.info(f"Customer participant joined: {pid}")

        greeting = flow.get_greeting(customer_name, language)
        await session_logger.log_turn("agent", greeting)

        # Seed the LLM context so the model knows it already spoke the greeting.
        # This prevents the LLM from repeating introductions on the first customer turn.
        context.messages.append({"role": "assistant", "content": greeting})

        # Speak the greeting immediately (bypasses LLM — goes straight to TTS)
        await task.queue_frame(TTSSpeakFrame(text=greeting))

    # ── End call when participant leaves ──────────────────────────────────────
    # NOTE: Pipecat event handlers always receive the transport as the first arg.
    @transport.event_handler("on_participant_left")
    async def on_participant_left(transport, participant, reason):
        logger.info(f"Participant left (reason: {reason}). Processing session {session_id}")

        # Extract structured fields from transcript
        fields = await extract_fields_from_transcript(
            session_logger.turns, groq_key
        )
        await session_logger.update_collected(fields)

        # Evaluate warranty outcome
        outcome = flow.evaluate_outcome(session_logger.collected)
        await session_logger.set_outcome(outcome)

        # Send to CRM webhook if configured
        webhook_cfg = flow.config.get("webhook", {})
        if webhook_cfg.get("url"):
            await post_outcome(
                url=webhook_cfg["url"],
                outcome=outcome,
                headers=webhook_cfg.get("headers"),
            )

        # Stop the pipeline cleanly
        await task.cancel()

    # ── Run ───────────────────────────────────────────────────────────────────
    try:
        await runner.run(task)
    except asyncio.CancelledError:
        logger.info(f"Session {session_id} ended cleanly.")
    except Exception as e:
        logger.error(f"Pipeline error in session {session_id}: {e}")
        raise
