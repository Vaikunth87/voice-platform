"""
Generic webhook integration — POST outcome to any CRM/ERP after a call.
Leave webhook.url blank in the YAML to skip (demo mode).
"""
import httpx
from loguru import logger


async def post_outcome(url: str, outcome: dict, headers: dict | None = None) -> bool:
    """
    POST the call outcome to the configured webhook URL.
    Returns True on success, False on failure (non-blocking — never crashes the agent).
    """
    if not url:
        logger.debug("No webhook URL configured — skipping CRM push.")
        return True

    default_headers = {"Content-Type": "application/json"}
    if headers:
        default_headers.update(headers)

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=outcome, headers=default_headers)
            resp.raise_for_status()
            logger.info(f"Webhook delivered to {url} → {resp.status_code}")
            return True
    except httpx.HTTPStatusError as e:
        logger.error(f"Webhook HTTP error: {e.response.status_code} — {e.response.text}")
    except httpx.RequestError as e:
        logger.error(f"Webhook request failed: {e}")

    return False
