"""
FlowEngine — loads client YAML config and drives the conversation.

Design: Config-driven so adding a new client = new YAML file, zero code changes.
The engine converts the YAML into a structured LLM system prompt and parses
the LLM's structured EXTRACTED/RESPONSE output to track collected fields.
"""
import re
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from loguru import logger


# Fields we expect to collect during a warranty claim call
WARRANTY_FIELDS = [
    "identity_confirmed",
    "purchase_date",
    "dealer_name",
    "tyre_model",
    "complaint_description",
    "km_driven",
    "final_decision",
]


class FlowEngine:
    def __init__(self, config_path: str):
        path = Path(config_path)
        if not path.exists():
            raise FileNotFoundError(f"Client config not found: {config_path}")

        with open(path) as f:
            self.config = yaml.safe_load(f)

        self.client_id: str = self.config["client_id"]
        self.client_name: str = self.config["client_name"]
        logger.info(f"FlowEngine loaded config for client: {self.client_name}")

    # ── System prompt ─────────────────────────────────────────────────────────

    def build_system_prompt(self, customer_name: str) -> str:
        """Convert YAML config into a structured LLM system prompt."""
        base_prompt = self.config["system_prompt"].strip()

        # Inject the customer name so the LLM can use it
        prompt = f"{base_prompt}\n\nCUSTOMER NAME: {customer_name}"
        return prompt

    def get_greeting(self, customer_name: str, language: str = "hi") -> str:
        """Return the opening greeting in the correct language."""
        greetings = self.config.get("greeting", {})
        # fallback chain: requested lang → default lang → English
        lang_chain = [language, self.config.get("default_language", "hi"), "en"]
        for lang in lang_chain:
            if lang in greetings:
                return greetings[lang].format(customer_name=customer_name)
        return f"Hello, am I speaking with {customer_name}?"

    # ── Response parsing ──────────────────────────────────────────────────────

    def parse_llm_response(self, raw_response: str) -> tuple[dict, str]:
        """
        Parse the LLM's structured output.

        Expected format:
            EXTRACTED: {"field": "value"}
            RESPONSE: [spoken text]

        Returns:
            extracted_data (dict) — field values found in this turn
            spoken_text   (str)  — what to send to TTS
        """
        extracted: dict[str, Any] = {}
        spoken_text = raw_response  # fallback: speak entire response

        try:
            # Extract the EXTRACTED JSON block
            extracted_match = re.search(
                r"EXTRACTED:\s*(\{.*?\})", raw_response, re.DOTALL
            )
            if extracted_match:
                raw_json = extracted_match.group(1)
                parsed = json.loads(raw_json)
                # Only keep non-null values
                extracted = {k: v for k, v in parsed.items() if v is not None}

            # Extract the RESPONSE block — everything after "RESPONSE:"
            response_match = re.search(
                r"RESPONSE:\s*(.+)", raw_response, re.DOTALL
            )
            if response_match:
                spoken_text = response_match.group(1).strip()

        except (json.JSONDecodeError, AttributeError) as e:
            logger.warning(f"Could not parse LLM response structure: {e}")
            # Graceful fallback: speak the whole response
            spoken_text = raw_response

        return extracted, spoken_text

    # ── Outcome evaluation ────────────────────────────────────────────────────

    def evaluate_outcome(self, collected: dict) -> dict:
        """
        Apply warranty business rules to collected data.
        Returns outcome dict with result + message.
        """
        # If the LLM already decided, trust it
        if final := collected.get("final_decision"):
            result = final
        else:
            result = self._apply_rules(collected)

        outcomes = self.config.get("outcomes", {})
        language = collected.get("detected_language", "hi")

        # Get outcome message in the right language
        outcome_msgs = outcomes.get(result, {})
        lang_chain = [language, "hi", "en"]
        message = next(
            (outcome_msgs[l] for l in lang_chain if l in outcome_msgs),
            "Your claim has been processed. Thank you.",
        )

        return {
            "result": result,
            "message": message,
            "collected_data": collected,
            "timestamp": datetime.now().isoformat(),
            "client_id": self.client_id,
        }

    def _apply_rules(self, collected: dict) -> str:
        """Hard-coded warranty rules as fallback if LLM didn't decide."""
        purchase_date_str = collected.get("purchase_date", "")
        km_driven = collected.get("km_driven")

        # Not enough data collected — call ended too early
        if not purchase_date_str and not km_driven:
            return "incomplete"

        # Parse months since purchase
        months_since = self._months_since_purchase(purchase_date_str)

        if months_since is not None and months_since > 24:
            return "warranty_expired"

        try:
            if km_driven and int(str(km_driven).replace(",", "").replace(" ", "")) > 40000:
                return "inspection_required"
        except (ValueError, TypeError):
            pass

        return "approved"

    def _months_since_purchase(self, date_str: str) -> int | None:
        """Try to parse a fuzzy date string and return months elapsed."""
        if not date_str:
            return None

        month_map = {
            "january": 1, "jan": 1, "february": 2, "feb": 2,
            "march": 3, "mar": 3, "april": 4, "apr": 4,
            "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
            "august": 8, "aug": 8, "september": 9, "sep": 9,
            "october": 10, "oct": 10, "november": 11, "nov": 11,
            "december": 12, "dec": 12,
            # Hindi month names (transliterated)
            "जनवरी": 1, "फरवरी": 2, "मार्च": 3, "अप्रैल": 4,
            "मई": 5, "जून": 6, "जुलाई": 7, "अगस्त": 8,
            "सितंबर": 9, "अक्टूबर": 10, "नवंबर": 11, "दिसंबर": 12,
        }

        date_lower = date_str.lower()
        year = None
        month = None

        # Find year (4-digit number)
        year_match = re.search(r"\b(20\d{2})\b", date_str)
        if year_match:
            year = int(year_match.group(1))

        # Find month
        for name, num in month_map.items():
            if name.lower() in date_lower:
                month = num
                break

        if year and month:
            try:
                purchase = datetime(year, month, 1)
                now = datetime.now()
                delta_months = (now.year - purchase.year) * 12 + (now.month - purchase.month)
                return delta_months
            except ValueError:
                return None

        return None
