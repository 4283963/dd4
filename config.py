from __future__ import annotations

import os
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


class Settings:
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg2://jade:jade_pwd@localhost:5432/jade_inventory",
    )

    TRACE_SALT: str = os.getenv("TRACE_SALT", "change_me_to_a_long_random_secret_string")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
