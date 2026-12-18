import bailbrief.languages as languages
from bailbrief.languages import Translator


def test_keyless_translation_used_without_groq_key(monkeypatch):
    monkeypatch.setenv("BAILBRIEF_FREE_TRANSLATE", "true")
    calls = []
    monkeypatch.setattr(languages, "free_translate", lambda text, target, source="en", timeout=8.0: calls.append(text) or f"[{target}] {text}")
    out = Translator(api_key="").translate_texts(["One.", "Two."], "kn")
    assert out == ["[kn] One.", "[kn] Two."] and len(calls) == 2


def test_keyless_translation_failure_returns_none_fast(monkeypatch):
    monkeypatch.setenv("BAILBRIEF_FREE_TRANSLATE", "true")
    calls = []
    monkeypatch.setattr(languages, "free_translate", lambda *a, **k: calls.append(1) and None)
    assert Translator(api_key="").translate_texts(["One.", "Two.", "Three."], "hi") is None
    assert len(calls) == 1
