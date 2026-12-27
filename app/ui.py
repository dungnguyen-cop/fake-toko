"""Serves the 5-tab Operator Web Console at /_ui."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

UI_HTML_PATH = Path(__file__).resolve().parent / "ui.html"


def build_ui_router() -> APIRouter:
    router = APIRouter()

    @router.get("/", include_in_schema=False)
    async def root_redirect():
        return RedirectResponse(url="/_ui", status_code=302)

    @router.get("/_ui", response_class=HTMLResponse, include_in_schema=False)
    async def ui_index():
        return HTMLResponse(UI_HTML_PATH.read_text(encoding="utf-8"))

    return router
