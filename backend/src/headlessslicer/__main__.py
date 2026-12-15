"""``python -m headlessslicer``: serve the API with uvicorn, every log line as JSON."""

import uvicorn

from headlessslicer.config import Settings
from headlessslicer.logging import configure_logging


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        "headlessslicer.main:app",
        host=settings.host,
        port=settings.port,
        log_config=None,  # keep the JSON handlers configured above
        access_log=False,  # RequestContextMiddleware writes the access log
    )


if __name__ == "__main__":
    main()
