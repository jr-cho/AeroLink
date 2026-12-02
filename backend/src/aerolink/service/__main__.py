"""Run the backend: ``python -m aerolink.service`` (applies ``alembic upgrade head`` first)."""

import logging
import os

import uvicorn

from aerolink.service.app import migrate
from aerolink.service.settings import Settings

settings = Settings.from_env()
logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
migrate(settings)
uvicorn.run(
    "aerolink.service.app:create_app",
    factory=True,
    host=os.environ.get("HOST", "0.0.0.0"),
    port=int(os.environ.get("PORT", "8000")),
    log_level="info",
)
