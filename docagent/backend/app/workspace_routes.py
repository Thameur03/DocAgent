"""Serve the local DocAgent workspace without changing API routes."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles


def install_workspace(app: FastAPI) -> None:
    assets = Path(__file__).resolve().parents[2] / "frontend" / "web"
    index = assets / "index.html"
    if index.is_file():
        app.mount("/workspace-assets", StaticFiles(directory=assets), name="workspace-assets")

    @app.get("/", include_in_schema=False)
    def workspace():
        if index.is_file():
            return FileResponse(index, media_type="text/html")
        return RedirectResponse("/docs", status_code=307)
