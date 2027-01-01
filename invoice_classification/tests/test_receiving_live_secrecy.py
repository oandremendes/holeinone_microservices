"""The live test's failures never print its key, and it runs against this machine
only. Each case runs the live file in a pytest of its own, with a dummy key and
without any server."""
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

PROJECT = Path(__file__).parent.parent

# no connection leaves the sub-run: the server is simply not there
NO_SERVER = """
import socket

def refuse(*args, **kwargs):
    raise ConnectionRefusedError('no server')

socket.create_connection = refuse
"""

# receiving itself puts the key in the log, as a message and inside an exception. It
# logs the key from the environment, whichever key the selected test hands it
LEAKING_LOG = NO_SERVER + """
import logging
import os
import receiving

def report(*args, **kwargs):
    key = os.environ['HIO_RECEIVING_LIVE_KEY']
    log = logging.getLogger('receiving')
    log.error('sent with %s', key)
    try:
        raise ValueError('bad header ' + key)
    except ValueError:
        log.exception('failed')
    return {'reported': 0, 'refused': 0, 'ok': False}

receiving.report = report
receiving.collect = lambda *a, **k: {'stored': 0, 'waiting': 0, 'failed': 0}
"""


def run_live(tmp_path, url, key, plugin, *options):
    """The output and exit code of a pytest of its own on the live file."""
    (tmp_path / 'break_live.py').write_text(plugin)
    env = {**os.environ, 'HIO_RECEIVING_LIVE_URL': url, 'HIO_RECEIVING_LIVE_KEY': key,
           'PYTHONPATH': os.pathsep.join([str(tmp_path), str(PROJECT)])}
    run = subprocess.run(
        [sys.executable, '-m', 'pytest', '-p', 'break_live', '-p', 'no:cacheprovider',
         '--basetemp', str(tmp_path / 'sub'), *options, 'tests/test_receiving_live.py'],
        cwd=PROJECT, env=env, capture_output=True, text=True, timeout=120)
    return run.stdout + run.stderr, run.returncode


@pytest.mark.parametrize('url, plugin, select, expected', [
    ('http://127.0.0.1/a b', NO_SERVER, 'live', 'blanks or non-ASCII'),
    ('http://127.0.0.1:9', NO_SERVER, 'live', 'failed: URLError'),
    ('http://127.0.0.1:9', LEAKING_LOG, 'wrong_key',
     # the failure itself: the bare phrase is also in the source pytest lists
     r'E +AssertionError: the key was logged'),
], ids=['unusable-url', 'unreachable', 'key-in-the-log'])
def test_a_failing_live_test_keeps_the_key_to_itself(tmp_path, url, plugin, select, expected):
    key = uuid.uuid4().hex
    # -l and -vv: the most pytest can be asked to print
    output, code = run_live(tmp_path, url, key, plugin, '-l', '-vv', '-k', select)

    assert code == 1, output
    assert re.search(expected, output), output
    # pytest cuts long values in the middle: look for any piece of the key
    assert not [i for i in range(len(key) - 7) if key[i:i + 8] in output]


@pytest.mark.parametrize('url', [
    'https://odoo.invalid', 'http://192.168.1.10:8069', 'http://127.0.0.1.odoo.invalid',
    'http://127.0.0.1@odoo.invalid', 'http://odoo.invalid/127.0.0.1', '127.0.0.1:8069', 'http://[::1'])
def test_the_live_test_is_skipped_away_from_this_machine(tmp_path, url):
    # it makes Odoo drop its photos: never on a real one
    output, code = run_live(tmp_path, url, 'K', NO_SERVER, '-rs')
    assert code == pytest.ExitCode.NO_TESTS_COLLECTED, output
    assert '1 skipped' in output and 'not a loopback address' in output


@pytest.mark.parametrize('url', ['http://127.0.0.1:8069', 'http://localhost:8069', 'http://[::1]:8069'])
def test_the_live_test_is_not_skipped_on_this_machine(tmp_path, url):
    output, code = run_live(tmp_path, url, 'K', NO_SERVER, '--collect-only', '-q')
    assert code == 0, output
    assert 'test_the_photos_odoo_holds_are_carried_to_the_drive' in output and 'skipped' not in output
