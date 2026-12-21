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
    app_secret_key: SecretStr | None = None
    seed_demo_data: bool = False
    enable_llm_doc_parser: bool = False
    ocr_languages: str = "nld+eng"

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'maanbegroting.db'}"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"
