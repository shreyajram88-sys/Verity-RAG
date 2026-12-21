"""The local language model, called over Ollama's HTTP API."""

import httpx

from src.config import get_settings


class ModelUnavailable(RuntimeError):
    """Ollama could not be reached or failed; the message is safe to show a user."""


class OllamaModel:
    def __init__(self, model: str | None = None, timeout: float = 180):
        self.settings = get_settings()
        self.model = model or self.settings.llm_model
        self.timeout = timeout

    def __call__(self, system: str, user: str) -> str:
        try:
            response = httpx.post(
                f"{self.settings.ollama_url}/api/chat",
                json={"model": self.model, "stream": False, "think": False,
                      "messages": [{"role": "system", "content": system},
                                   {"role": "user", "content": user}],
                      "options": {"num_ctx": self.settings.llm_num_ctx, "temperature": 0,
                                  "num_predict": 400}},
                timeout=self.timeout)
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise ModelUnavailable("the local model did not respond; is Ollama running?") from error
        return response.json()["message"]["content"].strip()
