"""Model catalogue and style suggestions."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from ..deps import get_engine
from ..engine.service import Engine
from ..security import require_api_key

router = APIRouter(prefix="/v1", tags=["models"], dependencies=[Depends(require_api_key)])


@router.get("/models")
def list_models(
    refresh: bool = Query(default=False, description="Bypass the 5 minute cache."),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    models = engine.models(refresh=refresh)
    return {
        "object": "list",
        "data": models,
        "default": next((m["id"] for m in models if m["is_default"]), None),
    }


@router.get("/models/{model_id}")
def get_model(model_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    for model in engine.models():
        if model["id"].lower() == model_id.lower():
            return model
    from ..errors import ApiException

    raise ApiException(404, "unknown_model", f"Model '{model_id}' was not found.")


@router.get("/suggestions")
def suggestions(
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get("/suggestions") or {}
    return {"object": "list", "data": payload.get("suggestions", [])}


@router.get("/templates")
def templates(
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get("/templates") or {}
    return {"object": "list", "data": payload.get("templates", [])}


@router.get("/account")
def account(engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    summary = engine.account_summary()
    credits = summary.get("credits") or {}
    return {
        "object": "account",
        "email": summary.get("email"),
        "user_id": summary.get("user_id"),
        "profile": summary.get("profile"),
        "subscription": summary.get("subscription"),
        "access_granted": summary.get("access_granted"),
        "credits": {
            "remaining": credits.get("credits_remaining"),
            "tokens_remaining": credits.get("tokens_remaining"),
        },
        "user": summary.get("user"),
        "errors": {k: v for k, v in summary.items() if k.endswith("_error")} or None,
    }


@router.get("/account/credits")
def credits(engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.credits() or {}
    return {
        "object": "credits",
        "data": payload.get("data"),
        "transactions": payload.get("add_token_transactions", []),
    }

