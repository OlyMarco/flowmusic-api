"""API router package."""

from . import (
    account,
    clips,
    generations,
    library,
    lyrics,
    media,
    models,
    social,
    system,
    tools,
    uploads,
)

ROUTERS = [
    system.router,
    models.router,
    account.router,
    generations.router,
    lyrics.router,
    clips.router,
    tools.router,
    media.router,
    uploads.router,
    library.router,
    social.router,
]

__all__ = ["ROUTERS"]

