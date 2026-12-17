import pytest


@pytest.fixture(autouse=True)
def _offline_translation(monkeypatch):
    # Tests never call the keyless online translator.
    monkeypatch.setenv("BAILBRIEF_FREE_TRANSLATE", "false")
