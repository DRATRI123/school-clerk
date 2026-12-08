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
    # File storage driver: "local" (storage_dir) or "s3" (any S3-compatible service; needs boto3)
    storage_driver: Literal["local", "s3"] = "local"
    s3_bucket: str | None = None
    s3_prefix: str = ""
    s3_endpoint_url: str | None = None  # e.g. https://minio.example.org; None = AWS
    s3_region: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    # Document uploads (Part 17). Types are checked against the file's bytes, not its name.
    file_max_bytes: int = 20 * 1024 * 1024
    file_allowed_mime: list[str] = [
        "application/pdf",
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "text/plain",
        "text/csv",
    ]

    secret_key: str = Field("dev-insecure-change-me", min_length=16)
    # Fernet key (base64, 32 bytes) for Aadhaar/PAN/bank fields. Generate with:
    # python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    field_encryption_key: str = "Vq1ZQ7JrJ8Gm5o9bq0xQh3rO0n3kQm4cZb1n2y3w4E0="
    access_token_minutes: int = 30
    refresh_token_days: int = 30

    cors_origins: list[str] = ["http://localhost:3000", "tauri://localhost"]
    # Folder of the built web app (frontend/out). When set, the API server also serves the
    # web app on "/", so a single process runs everything (used by the one-click launchers).
    frontend_dir: str | None = None
    login_rate_limit_per_minute: int = 10
    trial_days: int = 30
    # Subscription limits (read-only after expiry). Off for a school's own single-computer
    # installation started by the one-click launcher, which is not a hosted subscription.
    billing_enforced: bool = True

    # Billing (Part 20). Seller details printed on GST invoices; the GST rate, SAC, grace
    # days and reminder days are DATA in app/billing/packs (draft, VERIFY).
    billing_seller_name: str = "SCHOOL CLERK PRO"
    billing_seller_gstin: str | None = None  # None = invoices say "GSTIN: not registered"
    billing_seller_state_code: str = "24"  # GST state code of the seller (24 = Gujarat)
    billing_seller_address: str | None = None
    # Shown on the customer billing page when no gateway is configured (bank / UPI details).
    billing_manual_instructions: str | None = None
    # Razorpay: payments by gateway are enabled only when the key id and secret are set.
    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = None
    razorpay_webhook_secret: str | None = None
    razorpay_api_base: str = "https://api.razorpay.com/v1"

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
