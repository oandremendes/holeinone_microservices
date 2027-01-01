"""The live test's failures never print its key. Each case runs the live file in
a pytest of its own, with a dummy key, and breaks it without any server."""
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


@pytest.mark.parametrize('url, plugin, select, expected', [
    ('http://odoo .invalid', NO_SERVER, 'live', 'blanks or non-ASCII'),
    ('http://odoo.invalid', NO_SERVER, 'live', 'failed: URLError'),
    ('http://odoo.invalid', LEAKING_LOG, 'wrong_key',
     # the failure itself: the bare phrase is also in the source pytest lists
     r'E +AssertionError: the key was logged'),
], ids=['unusable-url', 'unreachable', 'key-in-the-log'])
def test_a_failing_live_test_keeps_the_key_to_itself(tmp_path, url, plugin, select, expected):
    key = uuid.uuid4().hex
    (tmp_path / 'break_live.py').write_text(plugin)
    env = {**os.environ, 'HIO_RECEIVING_LIVE_URL': url, 'HIO_RECEIVING_LIVE_KEY': key,
           'PYTHONPATH': os.pathsep.join([str(tmp_path), str(PROJECT)])}
    # -l and -vv: the most pytest can be asked to print
    run = subprocess.run(
        [sys.executable, '-m', 'pytest', '-p', 'break_live', '-p', 'no:cacheprovider', '-l', '-vv',
         '--basetemp', str(tmp_path / 'sub'), '-k', select, 'tests/test_receiving_live.py'],
        cwd=PROJECT, env=env, capture_output=True, text=True, timeout=120)
    output = run.stdout + run.stderr

    assert run.returncode == 1, output
    assert re.search(expected, output), output
    # pytest cuts long values in the middle: look for any piece of the key
    assert not [i for i in range(len(key) - 7) if key[i:i + 8] in output]
