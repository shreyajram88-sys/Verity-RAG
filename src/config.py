"""Validated application settings loaded from environment variables or `.env`."""

from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """Runtime configuration shared by the application's future modules.

    Relative data paths are resolved from the repository root, independent of
    the process working directory. Reading settings never creates directories.
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    llm_provider: str = "openai"
    llm_model: str = "gpt-4o-mini"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "BAAI/bge-reranker-base"
    qdrant_url: str = "http://localhost:6333"

    data_dir: Path = Path("data")
    sample_documents_dir: Path = Path("data/sample_documents")
    uploads_dir: Path = Path("data/uploads")
    processed_dir: Path = Path("data/processed")
    evaluation_dir: Path = Path("evaluation")
    evaluation_results_dir: Path = Path("evaluation/results")

    @field_validator(
        "llm_provider", "llm_model", "embedding_model", "reranker_model"
    )
    @classmethod
    def require_non_empty_model_settings(cls, value: str) -> str:
        """Reject blank provider and model identifiers early."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("Provider and model settings must not be blank")
        return normalized

    @field_validator("qdrant_url")
    @classmethod
    def validate_qdrant_url(cls, value: str) -> str:
        """Require an absolute HTTP(S) URL for Qdrant."""
        normalized = value.strip().rstrip("/")
        parsed = urlparse(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("QDRANT_URL must be an absolute http(s) URL")
        return normalized

    @model_validator(mode="after")
    def resolve_relative_paths(self) -> "Settings":
        """Resolve configured relative paths against the project root."""
        path_fields = (
            "data_dir",
            "sample_documents_dir",
            "uploads_dir",
            "processed_dir",
            "evaluation_dir",
            "evaluation_results_dir",
        )
        for field_name in path_fields:
            path = getattr(self, field_name).expanduser()
            if not path.is_absolute():
                path = PROJECT_ROOT / path
            setattr(self, field_name, path.resolve())
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings instance for application dependency injection."""
    return Settings()
