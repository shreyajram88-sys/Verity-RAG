"""Reading PDFs with the version of PyTorch that Windows allows, while the usual one is blocked."""

import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from src.config import PROJECT_ROOT, get_settings
from src.ingestion import backup_torch


@pytest.fixture
def settings(tmp_path):
    return SimpleNamespace(data_dir=tmp_path)


def installed(settings):
    (settings.data_dir / "torch-cpu" / "torch").mkdir(parents=True)
    return str(settings.data_dir / "torch-cpu")


def test_the_reader_uses_the_backup_only_while_the_usual_one_is_blocked(settings, monkeypatch):
    folder = installed(settings)
    monkeypatch.setenv("PYTHONPATH", "already-here")
    monkeypatch.setattr(backup_torch, "torch_blocked", lambda: True)
    environment = backup_torch.reader_environment(settings)
    assert environment["PYTHONPATH"].split(os.pathsep) == [folder, "already-here"]
    assert environment["PATH"] == os.environ["PATH"]
    monkeypatch.setattr(backup_torch, "torch_blocked", lambda: False)
    assert backup_torch.reader_environment(settings) is None


def test_nothing_changes_when_the_backup_is_not_installed(settings, monkeypatch):
    monkeypatch.setattr(backup_torch, "torch_blocked", lambda: True)
    assert backup_torch.reader_environment(settings) is None


@pytest.mark.skipif(not (get_settings().data_dir / "torch-cpu" / "torch").is_dir(),
                    reason="the backup version of PyTorch is not installed")
def test_a_pdf_is_read_with_the_backup(tmp_path):
    import pymupdf

    pdf = pymupdf.open()
    pdf.new_page().insert_text((60, 60), "Revenue grew to 5 crore in fiscal 2026.")
    pdf.save(tmp_path / "report.pdf")
    code = ("import sys, torch; from pathlib import Path; from src.ingestion.pipeline import ingest; "
            "r = ingest(Path(sys.argv[1]), Path(sys.argv[2])); "
            "print(torch.__version__, r.failed_pages, r.chunks)")
    done = subprocess.run(
        [sys.executable, "-B", "-c", code, str(tmp_path / "report.pdf"), str(tmp_path / "out")],
        cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=110,
        env={**os.environ, "HF_HUB_OFFLINE": "1",
             "PYTHONPATH": str(get_settings().data_dir / "torch-cpu")})
    assert done.stdout.split() == ["2.11.0+cpu", "[]", "1"], done.stderr[-2000:]
