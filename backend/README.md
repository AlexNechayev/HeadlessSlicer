# HeadlessSlicer backend

Python 3.12 + FastAPI, managed with [uv](https://docs.astral.sh/uv/).

```sh
uv sync                                          # create .venv and install deps
uv run uvicorn headlessslicer.main:app --reload  # dev server on :8000
uv run ruff check . && uv run ruff format --check .
uv run pytest
```

Or use the root `Makefile` (`make install`, `make check`).
