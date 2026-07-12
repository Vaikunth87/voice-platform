# Voice AI Platform — MRF Warranty Claims Demo

Zero-cost AI voice agent for warranty claims in Hindi, Tamil & English.

## Quick Start (3 steps)

### Step 1 — Get your 3 free API keys

| Service | Signup URL | What to get |
|---------|-----------|-------------|
| **Sarvam** | https://dashboard.sarvam.ai | API Key (STT + TTS) |
| **Groq** | https://console.groq.com | API Key (LLM — free, no card) |
| **Daily.co** | https://dashboard.daily.co | API Key (WebRTC transport) |

### Step 2 — Configure

```bash
cd ~/voice-platform
cp .env.example .env
# Edit .env and fill in your 3 API keys
```

### Step 3 — Run

```bash
source venv/bin/activate
uvicorn main:app --reload --port 8000
# Then open: http://localhost:8000
```

## Demo Flow

1. Open `http://localhost:8000`
2. Enter a customer name and select language (Hindi / Tamil / English)
3. Click **Start Demo Call**
4. You join the Daily.co room via browser microphone
5. The AI agent greets you in the selected language
6. Speak as if you're an MRF customer with a tyre complaint
7. After the call, the outcome is shown: ✅ Approved / 🔍 Inspection / ❌ Expired

## 3 Demo Scenarios to Show MRF

| Scenario | How to answer | Expected outcome |
|----------|--------------|-----------------|
| ✅ Valid claim | "Bought in March 2025, Sharma Tyres, ZAPPER tyre, sidewall bulge, 12000 km" | **Approved** |
| 🔍 High mileage | "Bought 1 year ago, Kumar Agencies, REVZ, uneven wear, 45000 km" | **Inspection Required** |
| ❌ Expired | "Bought in 2022, any dealer, any complaint" | **Warranty Expired** |

## Project Structure

```
voice-platform/
├── config/clients/mrf_warranty.yaml  ← Conversation flow config (add new clients here)
├── src/
│   ├── core/
│   │   ├── flow_engine.py            ← Loads YAML, builds system prompt, evaluates outcome
│   │   ├── voice_agent.py            ← Pipecat 1.2.1 pipeline (STT → LLM → TTS)
│   │   └── session_logger.py         ← Logs transcript + pushes SSE events
│   ├── providers/                    ← Swap STT/TTS/LLM providers by changing one line
│   └── integrations/webhook.py       ← POST outcome to any CRM
├── frontend/index.html               ← MRF-branded demo UI
├── main.py                           ← FastAPI server
└── logs/                             ← Call transcripts saved as JSON
```

## Adding a New Client

Just create a new YAML file:
```bash
cp config/clients/mrf_warranty.yaml config/clients/apollo_tyres.yaml
# Edit the new file: change questions, outcome rules, messages
```
Then call `POST /start-call` with `client_config: "apollo_tyres"`. No code changes needed.

## Tech Stack (all zero cost for demo)

- **Pipecat 1.2.1** — voice pipeline orchestration
- **Sarvam saarika-v3** — STT (22 Indian languages)
- **Sarvam bulbul-v2** — TTS (11 Indian languages, natural voices)
- **Groq + Llama 3.3 70B** — LLM (free tier, < 200ms latency)
- **Daily.co** — WebRTC transport (free tier: 10K min/month)
- **FastAPI** — backend server
- **SSE** — real-time transcript push to browser
