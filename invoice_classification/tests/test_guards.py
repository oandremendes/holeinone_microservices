"""The guards of conftest.py: tests stay away from real data."""
import json

import pytest

import api_config
import state


def test_a_ledger_outside_the_temporary_directory_fails():
    # the folder does not exist, so nothing is created even without the guard
    with pytest.raises(pytest.fail.Exception, match='/nonexistent/state.db'):
        state.connect('/nonexistent/state.db')


def test_settings_on_disk_are_not_read(tmp_path, monkeypatch):
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'receiving': {'enabled': True, 'url': 'https://odoo.example', 'api_key': 'K'}}))
    monkeypatch.setattr(api_config, 'CONFIG_FILE', config)
    assert api_config._load_config() == {}
    assert api_config.get_receiving()['enabled'] is False
