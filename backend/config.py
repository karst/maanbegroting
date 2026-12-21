from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_DOCKER_SECRETS = Path("/run/secrets")


class Settings(BaseSettings):
    """Read from the environment, or from Docker secrets (e.g. /run/secrets/app_secret_key)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
        secrets_dir=_DOCKER_SECRETS if _DOCKER_SECRETS.is_dir() else None,
    )

    data_dir: Path = Path("data")
    frontend_dir: Path = Path(__file__).parents[1] / "frontend" / "dist"
    app_secret_key: SecretStr | None = None
    # Address in the browser, e.g. https://budget.example.nl
    public_base_url: str = "http://localhost:8746"
    allow_reset: bool = True
    session_hours: int = 24
    seed_demo_data: bool = False
    enable_llm_doc_parser: bool = False
    ocr_languages: str = "nld+eng"
    timezone: str = "Europe/Amsterdam"

    enable_banking_app_id: str | None = None
    enable_banking_key_file: Path = _DOCKER_SECRETS / "enable_banking.pem"
    bank_sync_hours: int = 8

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'maanbegroting.db'}"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"
