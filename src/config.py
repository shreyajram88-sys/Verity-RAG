"""Validated application settings loaded from environment variables or `.env`."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class Settings(BaseSettings):
    """Runtime configuration shared by the application's modules.

    Every model and service must run on this machine. Runtime data lives under
    `data_dir`, outside the synced project folder. Other relative paths resolve
    from the repository root. Reading settings never creates directories.
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    llm_provider: Literal["ollama"] = "ollama"
    llm_model: str = "qwen3.5:4b"
    llm_num_ctx: int = Field(default=8192, ge=2048)
    ollama_url: str = "http://127.0.0.1:11434"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "BAAI/bge-reranker-base"

    qdrant_mode: Literal["embedded", "server"] = "embedded"
    qdrant_url: str = "http://127.0.0.1:6333"

    # The secure link other devices use, such as https://laptop.name.ts.net. Empty: none.
    public_url: str = ""
    api_port: int = Field(default=8000, ge=1, le=65535)
    max_upload_mb: int = Field(default=100, ge=1)
    max_pages: int = Field(default=1000, ge=1)
    max_queued: int = Field(default=5, ge=1)
    max_chat_queue: int = Field(default=20, ge=1)
    # For everyone but the first account, when there is a public link.
    visitor_questions_per_hour: int = Field(default=20, ge=1)

    data_dir: Path = Path("C:/verity-data")
    uploads_dir: Path | None = None
    processed_dir: Path | None = None
    qdrant_path: Path | None = None
    database_path: Path | None = None

    sample_documents_dir: Path = Path("data/sample_documents")
    evaluation_dir: Path = Path("evaluation")
    evaluation_results_dir: Path = Path("evaluation/results")

    @field_validator("llm_model", "embedding_model", "reranker_model")
    @classmethod
    def require_local_model_name(cls, value: str) -> str:
        """Reject blank names and Ollama's cloud-hosted model tags."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("Model settings must not be blank")
        if normalized.endswith((":cloud", "-cloud")):
            raise ValueError("Cloud models are not allowed")
        return normalized

    @field_validator("ollama_url", "qdrant_url")
    @classmethod
    def require_local_url(cls, value: str) -> str:
        """Require an HTTP(S) URL that points at this machine."""
        normalized = value.strip().rstrip("/")
        parsed = urlparse(normalized)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in LOCAL_HOSTS:
            raise ValueError("Service URLs must be http(s) on localhost")
        return normalized

    @field_validator("public_url")
    @classmethod
    def require_secure_link(cls, value: str) -> str:
        """Passwords travel over this link, so it has to be https, with nothing after the name."""
        normalized = value.strip().rstrip("/").lower()
        if not normalized:
            return ""
        parsed = urlparse(normalized)
        if not parsed.hostname or normalized != f"https://{parsed.netloc}" or "@" in parsed.netloc:
            raise ValueError("PUBLIC_URL must look like https://name.example.ts.net")
        return normalized

    @model_validator(mode="after")
    def resolve_paths(self) -> "Settings":
        """Make paths absolute and derive runtime paths from `data_dir`."""

        def absolute(path: Path) -> Path:
            path = path.expanduser()
            return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()

        for name in ("data_dir", "sample_documents_dir", "evaluation_dir",
                     "evaluation_results_dir"):
            setattr(self, name, absolute(getattr(self, name)))
        for name, leaf in (("uploads_dir", "uploads"), ("processed_dir", "processed"),
                           ("qdrant_path", "qdrant"), ("database_path", "verity.db")):
            value = getattr(self, name)
            setattr(self, name, absolute(value) if value else self.data_dir / leaf)
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings instance for application dependency injection."""
    return Settings()
