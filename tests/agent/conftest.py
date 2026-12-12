import pytest


@pytest.fixture()
def tmp_db(tmp_path, monkeypatch):
    path = tmp_path / "duktek_test.db"
    monkeypatch.setenv("DUKTEK_DB", str(path))
    return path
