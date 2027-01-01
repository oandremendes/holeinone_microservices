"""The guards of conftest.py: tests stay away from real data."""
import pytest
import state


def test_a_ledger_outside_the_temporary_directory_fails():
    # the folder does not exist, so nothing is created even without the guard
    with pytest.raises(pytest.fail.Exception, match='/nonexistent/state.db'):
        state.connect('/nonexistent/state.db')
