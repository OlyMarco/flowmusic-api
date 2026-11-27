"""FastAPI dependencies: one accessor per application-scoped service.

Routers never reach into ``request.app.state`` directly and never import a global
settings singleton, which keeps them trivially testable.
"""

from __future__ import annotations

from fastapi import Request

from .config import Settings
from .database import Database
from .engine.service import Engine
from .workers.runner import EventBus, TaskRunner


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_engine(request: Request) -> Engine:
    return request.app.state.engine


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_runner(request: Request) -> TaskRunner:
    return request.app.state.runner


def get_bus(request: Request) -> EventBus:
    return request.app.state.bus
