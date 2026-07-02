import re
from pathlib import Path


SECRET_PATTERNS = [
    re.compile(r"AQ\.[A-Za-z0-9_-]{20,}"),       # Gemini API key-like
    re.compile(r"AIza[A-Za-z0-9_-]{20,}"),       # Google API key-like
    re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),    # Anthropic API key-like
]


def test_public_templates_do_not_contain_real_api_keys():
    root = Path(__file__).resolve().parents[1]
    public_files = [root / ".env.example", root / "README.md"]

    for path in public_files:
        text = path.read_text(encoding="utf-8")
        for pattern in SECRET_PATTERNS:
            assert not pattern.search(text), f"{path.name} contains an API-key-like value"

