from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables (prefix ``SCP_``)."""

    model_config = SettingsConfigDict(env_prefix="SCP_", env_file=".env", extra="ignore")

    product_name: str = "SCHOOL CLERK PRO"
    product_name_gu: str = "સ્કૂલ ક્લાર્ક પ્રો"
    environment: Literal["development", "test", "production"] = "development"

    # cloud = PostgreSQL multi-user server; local = desktop/offline node on SQLite
    deployment_mode: Literal["cloud", "local"] = "cloud"
    database_url: str = "sqlite:///./data/schoolclerk.db"
    storage_dir: str = "./data/files"

    secret_key: str = Field("dev-insecure-change-me", min_length=16)
    # Fernet key (base64, 32 bytes) for Aadhaar/PAN/bank fields. Generate with:
    # python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    field_encryption_key: str = "Vq1ZQ7JrJ8Gm5o9bq0xQh3rO0n3kQm4cZb1n2y3w4E0="
    access_token_minutes: int = 30
    refresh_token_days: int = 30

    cors_origins: list[str] = ["http://localhost:3000", "tauri://localhost"]
    login_rate_limit_per_minute: int = 10
    trial_days: int = 30

    # Sync
    sync_pull_page_size: int = 500
    sync_push_max_changes: int = 500

    def validate_for_production(self) -> None:
        if self.environment == "production":
            if (
                self.secret_key.startswith("dev-")
                or self.field_encryption_key == Settings.model_fields["field_encryption_key"].default
            ):
                raise RuntimeError("Set SCP_SECRET_KEY and SCP_FIELD_ENCRYPTION_KEY for production")


@lru_cache
def get_settings() -> Settings:
    return Settings()
