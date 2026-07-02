import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import config
import db


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """각 테스트가 빈 임시 DB를 쓰도록 config.DB_PATH를 바꾼다."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    return config.DB_PATH
