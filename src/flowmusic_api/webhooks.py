"""Webhook delivery with HMAC signing and retries."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)


def sign_payload(secret: str, timestamp: str, body: bytes) -> str:
    message = timestamp.encode() + b"." + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def deliver(
    url: str,
    payload: dict[str, Any],
    *,
    secret: str = "",
    timeout: float = 15.0,
    attempts: int = 3,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "flowmusic-api-webhook/0.1",
        "X-FlowMusic-Event": str(payload.get("event", "task.completed")),
    }
    if secret:
        timestamp = str(int(time.time()))
        headers["X-FlowMusic-Timestamp"] = timestamp
        headers["X-FlowMusic-Signature"] = f"sha256={sign_payload(secret, timestamp, body)}"
    last_error = "not attempted"
    for attempt in range(1, attempts + 1):
        try:
            response = httpx.post(url, content=body, headers=headers, timeout=timeout)
            if 200 <= response.status_code < 300:
                return {"delivered": True, "status": response.status_code, "attempts": attempt}
            last_error = f"HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            last_error = str(exc) or exc.__class__.__name__
        if attempt < attempts:
            time.sleep(min(2 ** (attempt - 1), 5))
    return {"delivered": False, "error": last_error, "attempts": attempts}

