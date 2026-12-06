from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="LIDL_",
        extra="ignore",
    )

    country: str = "DE"
    language: str = "de"
    store_id: str = "DE1266"
    store_address: str = "Ivo-Hauptmann-Ring 1, 22159 Hamburg-Wandsbek"
    refresh_token: str = ""
    token_file: Path = Path("data/refresh_token")
    ignore_file: Path = Path("data/ignored_art_ids")
    watch_file: Path = Path("data/watched_art_ids")
    ean_map_file: Path = Path("data/ean_map")
    database_path: Path = Path("data/discount.db")
    app_version: str = "17.9.3"
    receipt_months: int = 6
    device_id: str = "a1b2c3d4e5f60718"
    match_min_score: float = 72.0
    match_top_n: int = 3
    http_timeout: float = Field(default=30.0, gt=0)

    @property
    def country_upper(self) -> str:
        return self.country.upper()

    @property
    def language_lower(self) -> str:
        return self.language.lower()


@lru_cache
def get_settings() -> Settings:
    return Settings()