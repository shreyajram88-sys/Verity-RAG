"""Searching when Windows blocks PyTorch's file."""

import importlib.util
import math
import sys

import pytest

from src.config import get_settings
from src.retriever import encoders


@pytest.fixture
def blocked(monkeypatch):
    """What Windows does: PyTorch is there, but loading it fails."""
    tries = []

    class Refuse:
        def find_spec(self, name, path=None, target=None):
            if name == "torch":
                tries.append(name)
                raise OSError("An Application Control policy has blocked this file.")

    kept = {n: m for n, m in sys.modules.items() if n.split(".")[0] == "torch"}
    for name in kept:
        del sys.modules[name]
    monkeypatch.setattr(sys, "meta_path", [Refuse(), *sys.meta_path])
    encoders.torch_blocked.cache_clear()
    yield tries
    for name in [n for n in sys.modules if n.split(".")[0] == "torch"]:
        del sys.modules[name]
    sys.modules.update(kept)
    encoders.torch_blocked.cache_clear()


def local():
    settings = get_settings()
    return encoders.LocalEncoder(settings.embedding_model, settings.data_dir / "models")


def test_a_refused_load_is_tried_once_and_then_looks_not_installed(blocked):
    assert encoders.torch_blocked() and encoders.torch_blocked()
    assert importlib.util.find_spec("torch") is None  # other libraries do without it, at once
    with pytest.raises(ImportError):
        import torch  # noqa: F401
    assert blocked == ["torch"]


def test_search_vectors_are_still_made(blocked):
    encoder = local()
    question, *passages = (encoder.dense(["What was the revenue of the company?"], query=True)
                           + encoder.dense(["Revenue was 1,78,650 crore.", "word " * 2000,
                                            "The board met in Bengaluru."]))
    assert encoder.size == 384 and all(len(v) == 384 for v in [question, *passages])
    assert all(math.isclose(sum(x * x for x in v), 1, abs_tol=1e-4) for v in passages)
    revenue, _, board = (sum(a * b for a, b in zip(question, p)) for p in passages)
    assert revenue > board


def test_a_passage_gets_the_same_vector_alone_or_with_longer_ones(blocked):
    encoder = local()
    alone, = encoder.dense(["Revenue grew."])
    together = encoder.dense(["A much longer passage about the annual report. " * 20, "Revenue grew."])
    assert sum(a * b for a, b in zip(alone, together[1])) > 0.9999


def test_no_passages_give_no_vectors(blocked):
    assert local().dense([]) == []


def test_a_missing_backup_model_is_explained(blocked, monkeypatch):
    def absent(*args, **kwargs):
        raise OSError("not in the cache, and offline")

    monkeypatch.setattr("huggingface_hub.hf_hub_download", absent)
    with pytest.raises(RuntimeError, match="huggingface_hub"):
        encoders.BackupEncoder("BAAI/not-here")


def test_the_status_line_says_cpu(blocked):
    from src.api import app

    app._device.cache_clear()
    assert app._device() == "CPU"
    app._device.cache_clear()


def test_a_new_pdf_is_refused_at_once_with_the_reason(blocked, tmp_path):
    import pymupdf

    from src.ingestion.pipeline import IngestError, ingest

    pdf = pymupdf.open()
    for _ in range(30):
        pdf.new_page().insert_text((60, 60), "Revenue grew.")
    pdf.save(tmp_path / "report.pdf")
    with pytest.raises(IngestError, match="Windows is blocking"):
        ingest(tmp_path / "report.pdf", tmp_path / "out")
