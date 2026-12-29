import os
import secrets
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Shipped as the default in earlier releases, so anyone can sign tokens with it.
# Never used as the key; kept to read secrets that were encrypted with it.
PUBLIC_DEFAULT_KEY = "your-secret-key-here-change-in-production"

# In Docker this folder is a volume, so the key survives rebuilds.
SECRET_KEY_FILE = Path(__file__).resolve().parents[1] / "data" / "secret_key"


def load_or_create_secret_key(path: Path) -> str:
    """This install's own random key, created on first start."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # O_EXCL: if two processes start together, only one creates the key.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    except OSError as exc:
        raise ValueError(f"SECRET_KEY is not set and {path} can't be written ({exc}). Set SECRET_KEY.") from exc
    key = path.read_text().strip()
    if len(key) < 32:
        raise ValueError(f"{path} doesn't hold a valid key. Set SECRET_KEY, or delete the file to create a new one.")
    return key



class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Database
    database_url: str = "postgresql://threatatlas:threatatlas_dev@localhost:5432/threatatlas"

    # API
    api_title: str = "ThreatAtlas API"
    api_version: str = "1.0.0"
    debug: bool = True

    # Security
    # Leave empty to use a random key generated on first start (SECRET_KEY_FILE).
    secret_key: str = Field(default="", validate_default=True)

    # JWT Authentication
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 360

    # CORS
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    # Email
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = "noreply@threatatlas.com"
    smtp_from_name: str = "ThreatAtlas"
    smtp_tls: bool = True

    # Invitations
    invitation_expire_hours: int = 168  # 7 days
    frontend_url: str = "http://localhost:5173"

    # Redis (optional — system works without it)
    redis_url: str = "redis://localhost:6379/0"

    # MCP OAuth — absolute public origin of this backend, used as both the
    # OAuth issuer and resource-server URL for the /mcp browser login flow.
    # Must be set to the real public origin in production (same idea as
    # frontend_url above).
    backend_base_url: str = "http://localhost:8000"

    # AI provider TLS — set when the provider (Azure OpenAI, LiteLLM, etc.) sits
    # behind a corporate proxy signed by an internal CA not in the system trust store.
    ai_ca_bundle_path: str = ""

    @field_validator("secret_key")
    @classmethod
    def _never_use_a_public_key(cls, value: str) -> str:
        if value.strip() in ("", PUBLIC_DEFAULT_KEY):
            return load_or_create_secret_key(SECRET_KEY_FILE)
        return value

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=False,
        extra="ignore",
    )


settings = Settings()
