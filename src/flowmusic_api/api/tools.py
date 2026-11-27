"""Producer tools: raw tool-call tasks, cover art, seamless loops, timestamps."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import FileResponse

from ..database import Database
from ..deps import get_db, get_engine, get_runner
from ..engine.service import Engine
from ..errors import ApiException
from ..presenters import task_to_public
from ..security import require_api_key
from ..workers.runner import TaskRunner, new_task_id

router = APIRouter(prefix="/v1", tags=["tools"], dependencies=[Depends(require_api_key)])

PRODUCER_TOOLS: dict[str, str] = {
    # generation
    "audio__create_song": "Create a song from sound_prompt (+ optional lyrics_id / title).",
    "lyria__generate_song": "Generate a song through the Lyria tool variant.",
    "lyria__write_song_plan": "Write a structured song plan.",
    # lyrics
    "lyrics__create": "Write lyrics from a prompt; returns title / lyrics / lyrics_id / sound_prompt.",
    "lyrics__edit": "Edit existing lyrics and return a new lyrics_id.",
    "lyrics__register": "Register lyrics text and get a lyrics_id.",
    # edits on existing clips
    "audio__modify_song": "Modify an existing clip following an instruction.",
    "audio__render_edit": "Apply a structural edit (extend, shorten, restructure) to a clip.",
    "audio__apply_effect": "Apply an audio effect to a clip.",
    "audio__convert_format": "Convert a clip to another audio format.",
    "audio__split_stems": "Split a clip into vocals / drums / bass / other.",
    "audio__transcribe": "Transcribe the vocals of a clip.",
    "audio__caption": "Caption or describe a clip.",
    "audio__plan_edit": "Plan an edit before rendering it.",
    # images
    "image__create_image": "Generate cover art.",
    "image__caption": "Describe an image.",
    # library helpers inside the producer
    "songs__list_songs": "List songs through the in-chat tool.",
    "songs__get_metadata": "Read clip metadata through the in-chat tool.",
    "songs__get_lyrics_timestamps": "Read timed lyrics for a song.",
    "songs__display_songs": "Surface songs in the conversation UI.",
    "playlists__list": "List playlists.",
    "playlists__create": "Create a playlist.",
    "playlists__update": "Update a playlist.",
    "playlists__get_details": "Read playlist details.",
    "history__search": "Search earlier work.",
    "users__get_user_info": "Look up a user.",
    "system__random_integer": "Small utility tool used by the producer.",
}

TASK_TOOLS = ["music_generation", "lyrics_generation", "conversation_reply", "tool_call"]


@router.get("/tools")
def list_tools() -> dict[str, Any]:
    return {
        "object": "list",
        "data": [{"name": name, "description": description} for name, description in PRODUCER_TOOLS.items()],
        "task_kinds": TASK_TOOLS,
    }


@router.post("/music/tools/{tool_name}", status_code=status.HTTP_202_ACCEPTED)
def run_tool(
    tool_name: str,
    payload: dict[str, Any],
    request: Request,
    engine: Engine = Depends(get_engine),
    db: Database = Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> dict[str, Any]:
    """Queue a direct producer tool call (bypasses the LLM co-producer).

    Body: ``{"args": {...}, "model": "Lyria 3.5", "conversation_id": null}``.
    """
    if tool_name not in PRODUCER_TOOLS:
        raise ApiException(
            404,
            "unknown_tool",
            f"Tool '{tool_name}' is not in the exposed catalogue.",
            extra={"available_tools": sorted(PRODUCER_TOOLS)},
        )
    args = payload.get("args")
    if not isinstance(args, dict) or not args:
        raise ApiException(400, "missing_args", "Provide a non-empty 'args' object for the tool call.")
    model = engine.resolve_model(payload.get("model"))
    conversation_id = payload.get("conversation_id")
    task_id = new_task_id()
    db.create_task(
        task_id=task_id,
        kind="tool_call",
        model=model,
        prompt=str(args.get("prompt") or args.get("sound_prompt") or tool_name)[:500],
        request={
            "tool_name": tool_name,
            "args": args,
            "model": model,
            "conversation_id": conversation_id,
        },
    )
    if conversation_id:
        db.update_task(task_id, conversation_id=conversation_id)
    runner.submit(task_id)
    return task_to_public(db.get_task(task_id), request, include_result=False)


@router.post("/images")
def generate_image(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    prompt = payload.get("prompt")
    if not prompt:
        raise ApiException(400, "missing_prompt", "prompt is required")
    return engine.generate_image(
        str(prompt),
        image_type=payload.get("type", "clip"),
        target_id=payload.get("target_id"),
    )


@router.post("/music/clips/{clip_id}/loop")
def make_loop(
    clip_id: str,
    loop_format: str = Query(default="ogg", pattern="^(ogg|wav|both)$"),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    return engine.make_loop(clip_id, loop_format=loop_format)


@router.get("/music/clips/{clip_id}/loop/download")
def download_loop(
    clip_id: str,
    format: str = Query(default="ogg", pattern="^(ogg|wav)$"),
    engine: Engine = Depends(get_engine),
) -> FileResponse:
    path = engine.loop_file(clip_id, format)
    return FileResponse(
        path,
        media_type="audio/ogg" if format == "ogg" else "audio/wav",
        filename=path.name,
    )


@router.get("/music/clips/{clip_id}/lyrics-timestamps")
def lyrics_timestamps(clip_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    return engine.lyrics_timestamps(clip_id)

