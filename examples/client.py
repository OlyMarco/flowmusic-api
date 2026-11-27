"""Minimal stdlib client: submit a generation and follow it to completion.

    python examples/client.py [base_url] [api_key]

Uses only the standard library so it runs anywhere Python does.
"""

from __future__ import annotations

import json
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
API_KEY = sys.argv[2] if len(sys.argv) > 2 else ""


def call(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if API_KEY:
        headers["X-API-Key"] = API_KEY
    request = Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=120) as response:
            return json.loads(response.read().decode() or "{}")
    except HTTPError as error:
        payload = error.read().decode()
        raise SystemExit(f"HTTP {error.code}: {payload}") from error


def main() -> None:
    print("models:", [model["id"] for model in call("GET", "/v1/models")["data"]])
    print("credits:", call("GET", "/v1/account")["credits"])

    task = call(
        "POST",
        "/v1/music/generations",
        {
            "prompt": "warm lofi piano with vinyl crackle",
            "tags": ["Lofi", "Chill", "72 BPM"],
            "instrumental": True,
            "mode": "direct",
            "title": "Late Night Study",
        },
    )
    print("submitted:", task["task_id"])

    while True:
        status = call("GET", f"/v1/music/tasks/{task['task_id']}")
        print(
            f"  {status['status']:12} {status['stage']:18} "
            f"{status['progress']:5.0f}%  {status['progress_label']}"
        )
        if status["is_terminal"]:
            break
        time.sleep(4)

    if status["status"] == "completed":
        for song in status["result"]["songs"]:
            print("song:", song["title"], f"{song['duration']}s", song["downloads"]["m4a"])
    else:
        print("ended:", status["status"], status.get("error"))


if __name__ == "__main__":
    main()
