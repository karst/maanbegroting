"""Serves the built frontend from the same address as the API."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


class _HashedFiles(StaticFiles):
    """File names change with their contents, so browsers may keep them forever."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def add_website(app: FastAPI, folder: Path) -> None:
    """Add last: it answers every address that is left."""
    index = folder / "index.html"
    if not index.is_file():
        return
    root_files = {f.name: f for f in folder.iterdir() if f.is_file()}
    app.mount("/assets", _HashedFiles(directory=folder / "assets"))

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def page(path: str) -> FileResponse:
        if path == "api":
            raise HTTPException(404, "not_found")
        # Only names found at startup, so a path can never lead outside the folder.
        file = root_files.get(path, index)
        return FileResponse(file, headers={"Cache-Control": "no-cache"})
