"""Settings must keep the application local, free and outside synced folders."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from src.config import PROJECT_ROOT, Settings


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def load(**values) -> Settings:
    return Settings(_env_file=None, **values)


def test_defaults_use_local_ollama():
    settings = load()
    assert settings.llm_provider == "ollama"
    assert settings.llm_model == "qwen3.5:4b"
    assert settings.ollama_url == "http://127.0.0.1:11434"
    assert settings.llm_num_ctx == 8192


@pytest.mark.parametrize("provider", ["openai", "anthropic", ""])
def test_non_local_providers_are_rejected(provider):
    with pytest.raises(ValidationError):
        load(llm_provider=provider)


@pytest.mark.parametrize("model", ["gpt-oss:120b-cloud", "qwen3.5:cloud", "   "])
def test_cloud_and_blank_models_are_rejected(model):
    with pytest.raises(ValidationError):
        load(llm_model=model)


@pytest.mark.parametrize("field", ["ollama_url", "qdrant_url"])
@pytest.mark.parametrize(
    "url", ["https://api.example.com", "http://127.0.0.1.example.com", "localhost:6333"]
)
def test_service_urls_must_be_on_this_machine(field, url):
    with pytest.raises(ValidationError):
        load(**{field: url})


def test_qdrant_defaults_to_embedded_mode():
    assert load().qdrant_mode == "embedded"


def test_runtime_data_defaults_outside_the_project():
    settings = load()
    for path in (settings.data_dir, settings.uploads_dir, settings.processed_dir,
                 settings.qdrant_path, settings.database_path):
        assert not path.is_relative_to(PROJECT_ROOT)


def test_runtime_paths_follow_data_dir(tmp_path):
    settings = load(data_dir=tmp_path)
    assert settings.uploads_dir == tmp_path.resolve() / "uploads"
    assert settings.processed_dir == tmp_path.resolve() / "processed"
    assert settings.qdrant_path == tmp_path.resolve() / "qdrant"
    assert settings.database_path == tmp_path.resolve() / "verity.db"


def test_project_paths_resolve_from_repository_root():
    settings = load(sample_documents_dir=Path("data/sample_documents"))
    assert settings.sample_documents_dir == PROJECT_ROOT / "data" / "sample_documents"


def test_environment_variables_override_defaults(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "llama3.2:1b")
    assert load().llm_model == "llama3.2:1b"


def test_example_env_file_loads():
    settings = Settings(_env_file=PROJECT_ROOT / ".env.example")
    assert settings.llm_provider == "ollama"
