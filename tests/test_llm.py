import importlib

import config


def _reload_llm(monkeypatch, provider, gemini_key="", anthropic_key=""):
    monkeypatch.setattr(config, "LLM_PROVIDER", provider)
    monkeypatch.setattr(config, "GEMINI_API_KEY", gemini_key)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", anthropic_key)
    import agent.llm as llm
    return importlib.reload(llm)


def test_gemini_is_default_provider(monkeypatch):
    llm = _reload_llm(monkeypatch, "gemini", gemini_key="gemini-test")

    assert llm.PROVIDER == "gemini"
    assert llm.available()
    assert llm.missing_key_name() == "GEMINI_API_KEY"
    assert llm.classify_model() == config.GEMINI_CLASSIFY_MODEL
    assert llm.synth_model() == config.GEMINI_SYNTH_MODEL


def test_claude_alias_selects_anthropic(monkeypatch):
    llm = _reload_llm(monkeypatch, "claude", anthropic_key="anthropic-test")

    assert llm.PROVIDER == "anthropic"
    assert llm.available()
    assert llm.missing_key_name() == "ANTHROPIC_API_KEY"
    assert llm.classify_model() == config.CLASSIFY_MODEL
    assert llm.synth_model() == config.SYNTH_MODEL


def test_unknown_provider_falls_back_to_gemini(monkeypatch, capsys):
    llm = _reload_llm(monkeypatch, "openai", gemini_key="")

    assert llm.PROVIDER == "gemini"
    assert not llm.available()
    assert "LLM_PROVIDER='openai'" in capsys.readouterr().out

