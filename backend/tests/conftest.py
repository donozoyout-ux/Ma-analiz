"""Isolate pytest from local .env credentials so tests never hit production PG/R2."""
import os
from app.core import config

for _key in (
    "DATABASE_URL",
    "R2_ENDPOINT",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET",
    "BZZOIRO_API_KEY",
):
    os.environ.pop(_key, None)

config.Settings.model_config["env_file"] = None
config.get_settings.cache_clear()
