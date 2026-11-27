"""Terminal monitor: live task table, credits and recent clips.

    python examples/monitor.py [base_url] [api_key]
"""

from __future__ import annotations

import sys
import time

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
API_KEY = sys.argv[2] if len(sys.argv) > 2 else ""


def headers() -> dict[str, str]:
    return {"X-API-Key": API_KEY} if API_KEY else {}


def bar(progress: float, width: int = 24) -> str:
    filled = int(max(0.0, min(100.0, progress)) / 100 * width)
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def main() -> None:
    with httpx.Client(base_url=BASE, timeout=30, headers=headers()) as client:
        while True:
            try:
                account = client.get("/v1/account").json()
                tasks = client.get("/v1/music/tasks?limit=10").json()["data"]
                clips = client.get("/v1/music/clips?limit=5").json()["data"]
            except httpx.HTTPError as error:
                print(f"connection error: {error}")
                time.sleep(3)
                continue

            print("\033[2J\033[H", end="")
            credits = account.get("credits") or {}
            print(f"FlowMusic API  |  credits={credits.get('remaining')}  tokens={credits.get('tokens_remaining')}")
            print(f"account: {account.get('email') or 'not signed in'}  tier: {(account.get('subscription') or {}).get('subscription_tier')}")
            print("-" * 108)
            print(f"{'task':22} {'status':11} {'stage':18} progress")
            for task in tasks:
                print(
                    f"{task['task_id']:22} {task['status']:11} {task['stage']:18} "
                    f"{bar(task['progress'])} {task['progress']:5.0f}%"
                )
            print("-" * 108)
            print("recent clips:")
            for clip in clips:
                print(f"  {clip['id']}  {clip.get('duration') or 0:7.1f}s  {clip.get('title')}")
            try:
                time.sleep(4)
            except KeyboardInterrupt:
                return


if __name__ == "__main__":
    main()
