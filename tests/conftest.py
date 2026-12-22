"""Shared test setup."""

import pytest


@pytest.fixture(autouse=True)
def quick_passwords(monkeypatch):
    """Password hashing is slow on purpose; tests that sign up do not need that."""
    monkeypatch.setattr("src.api.accounts._COST", (2**10, 8, 1))
