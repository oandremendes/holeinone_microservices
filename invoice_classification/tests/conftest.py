from pathlib import Path
from unittest import mock

import pytest
import state

# api_config reads config.json when it is first imported, before any fixture
# runs: hide the file for that one import.
_exists = Path.exists
with mock.patch.object(Path, 'exists',
                       lambda self: self.name != 'config.json' and _exists(self)):
    import api_config


@pytest.fixture(autouse=True)
def only_temporary_ledgers(tmp_path_factory, monkeypatch):
    """A test never opens a real ledger: connect() would migrate it."""
    temporary = tmp_path_factory.getbasetemp().resolve()
    connect = state.connect

    def guarded(db_path):
        if not Path(db_path).resolve().is_relative_to(temporary):
            # not an Exception, so a catch-all in the code cannot swallow it
            pytest.fail(f'test opened a ledger outside the temporary directory: {db_path}')
        return connect(db_path)
    monkeypatch.setattr(state, 'connect', guarded)


@pytest.fixture(autouse=True)
def no_real_settings(monkeypatch):
    """A test never reads config.json: real settings allow real requests."""
    monkeypatch.setattr(api_config, '_load_config', lambda: {})


@pytest.fixture
def conn(tmp_path):
    c = state.connect(tmp_path / 'state.db')
    yield c
    c.close()
