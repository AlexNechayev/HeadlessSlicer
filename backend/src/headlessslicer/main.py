"""FastAPI application entry point.

Run locally with: ``uv run uvicorn headlessslicer.main:app --reload``
"""

from fastapi import FastAPI

from headlessslicer import __version__

app = FastAPI(title="HeadlessSlicer API", version=__version__)


@app.get("/api/hello")
async def hello() -> dict[str, str]:
    """Placeholder endpoint proving the API is wired up."""
    return {"message": "Hello from HeadlessSlicer"}
