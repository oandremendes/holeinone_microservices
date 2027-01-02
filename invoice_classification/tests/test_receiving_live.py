"""receiving.py against a real Odoo with hio_receiving installed, never in a
normal run: it needs HIO_RECEIVING_LIVE_URL and HIO_RECEIVING_LIVE_KEY.

The scan it reports stays there, and every photo Odoo is holding is collected
into a temporary folder and released, which makes Odoo drop its copy. So it runs
only against an Odoo on this machine (a loopback address), with a test database.
"""
import hashlib
import json
import logging
import os
import traceback
import uuid
from urllib.parse import urlsplit

import pytest

import api_config
import receiving
import state

class _Secret(str):
    """The key, kept out of the arguments and locals pytest prints in a traceback."""

    def __repr__(self):
        return "'<key>'"


URL = os.environ.get('HIO_RECEIVING_LIVE_URL')
# never held as a plain str: pytest prints the arguments of a frame that fails
# stripped, as get_receiving strips it: the logs are searched for what is really sent
KEY = _Secret(os.environ.get('HIO_RECEIVING_LIVE_KEY', '').strip())

if not (URL and KEY):
    pytest.skip('HIO_RECEIVING_LIVE_URL and HIO_RECEIVING_LIVE_KEY are not set',
                allow_module_level=True)


def _on_this_machine(url):
    try:
        return urlsplit(url).hostname in ('127.0.0.1', 'localhost', '::1')
    except ValueError:
        return False


if not _on_this_machine(URL):
    pytest.skip('the host of HIO_RECEIVING_LIVE_URL is not a loopback address: this test makes '
                'Odoo drop the photos it holds, so it never runs against a remote one',
                allow_module_level=True)

RUN = '2027-01-01T12:00:00Z'


def _config(key):
    cfg = api_config.get_receiving(
        {'receiving': {'enabled': True, 'url': URL, 'api_key': key}})
    # get_receiving's strip() gives back a plain str: wrap it again before anything can fail
    if cfg['api_key']:
        cfg['api_key'] = _Secret(cfg['api_key'])
    assert cfg['enabled'], 'the URL or the key has blanks or non-ASCII characters'
    return cfg


def safe_http(method, url, headers, body=None):
    """receiving.default_http, failing with the kind of error only: the frames
    of http.client, and some of its messages, carry the headers as plain bytes."""
    try:
        return receiving.default_http(method, url, headers, body)
    except Exception as err:
        raise ConnectionError(f'{method} failed: {type(err).__name__}') from None


@pytest.fixture(autouse=True)
def leaks():
    """The loggers that wrote the key. It is blanked in the record itself, since
    pytest prints the captured logs of a test that fails."""
    found = []
    make = logging.getLogRecordFactory()

    def redacting(*args, **kwargs):
        record = make(*args, **kwargs)
        text = record.getMessage()
        if record.exc_info:
            text += '\n' + ''.join(traceback.format_exception(*record.exc_info))
        if KEY in text:
            found.append(record.name)
            record.msg, record.args = text.replace(KEY, '<key>'), ()
            record.exc_info = record.exc_text = None
        return record

    logging.setLogRecordFactory(redacting)
    yield found
    logging.setLogRecordFactory(make)


@pytest.fixture
def cfg():
    return _config(KEY)


@pytest.fixture
def mount(tmp_path):
    """A temporary folder standing for the mounted Drive."""
    root = tmp_path / 'drive'
    (root / 'ScanSnap').mkdir(parents=True)
    return root


def in_drive(cfg, mount):
    """A resolver that answers for the temporary folder as rclone does for the
    Drive: an id and the md5 of the bytes that are there."""
    def resolve(remote_path):
        inside = remote_path.removeprefix(cfg['drive_remote'] + '/')
        file = mount / cfg['folder'] / inside
        if not file.is_file():
            return None
        return 'DRVTEST', hashlib.md5(file.read_bytes()).hexdigest()
    return resolve


class Counting:
    """safe_http, remembering what was asked and answered."""

    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body=None):
        status, raw = safe_http(method, url, headers, body)
        self.calls.append((method, status))
        return status, raw


def new_scan(conn, tmp_path):
    """A scan Odoo has not seen yet, with a fiscal code of its own."""
    unique = uuid.uuid4().hex
    fields = {'A': '500099871', 'D': 'FT', 'F': '20270101',
              'G': f'FT LIVE/{unique[:8]}', 'H': f'LIVE-{unique[:8]}'}
    file_id = state.insert_file(
        conn, md5=unique, original_name='scan.pdf',
        current_path=str(tmp_path / 'ScanSnap' / 'INTEGRATED' / f'20270101_Live_{unique[:8]}.pdf'),
        supplier_key='Teofilo', id_source='qr', doc_type='FT')
    state.add_qr(conn, file_id, 0, 'live test', fields, is_primary=True)


def pending(cfg):
    status, raw = safe_http(
        'GET', cfg['url'].rstrip('/') + '/hio/receiving/photos/pending',
        {'X-API-Key': cfg['api_key']})
    assert status == 200
    return json.loads(raw)['photos']


def test_a_wrong_key_is_refused(conn, tmp_path, mount, caplog, leaks):
    wrong = _config('wrong-' + uuid.uuid4().hex)
    new_scan(conn, tmp_path)

    result = receiving.report(conn, wrong, RUN, closing=True, http=safe_http)
    assert not leaks, 'the key was logged'
    assert result == {'reported': 0, 'refused': 0, 'ok': False}
    counts = receiving.collect(wrong, mount, http=safe_http,
                               resolver=in_drive(wrong, mount), is_mount=lambda path: True)
    assert not leaks, 'the key was logged'
    assert counts == {'stored': 0, 'waiting': 0, 'failed': 0}

    assert caplog.text.count('HTTP 403') == 2


def test_a_scan_is_reported_once(conn, tmp_path, cfg):
    new_scan(conn, tmp_path)
    http = Counting()

    first = receiving.report(conn, cfg, RUN, closing=False, http=http)
    assert first == {'reported': 1, 'refused': 0, 'ok': True}
    second = receiving.report(conn, cfg, RUN, closing=False, http=http)
    assert second == {'reported': 0, 'refused': 0, 'ok': True}
    assert http.calls == [('POST', 200)]


def test_a_closing_report_with_nothing_to_send_is_accepted(conn, cfg):
    http = Counting()
    result = receiving.report(conn, cfg, RUN, closing=True, http=http)
    assert result == {'reported': 0, 'refused': 0, 'ok': True}
    assert http.calls == [('POST', 200)]


def test_the_photos_odoo_holds_are_carried_to_the_drive(cfg, mount, leaks):
    held = pending(cfg)
    resolver = in_drive(cfg, mount)

    first = receiving.collect(cfg, mount, http=safe_http, resolver=resolver,
                              is_mount=lambda path: True)
    print(f'\nheld: {len(held)}; first collect: {first}')
    assert first == {'stored': len(held), 'waiting': 0, 'failed': 0}
    written = {hashlib.md5(f.read_bytes()).hexdigest()
               for f in (mount / cfg['folder']).rglob('*.jpg')}
    assert written == {photo['md5'] for photo in held}

    assert pending(cfg) == []
    second = receiving.collect(cfg, mount, http=safe_http, resolver=resolver,
                              is_mount=lambda path: True)
    print(f'second collect: {second}')
    assert second == {'stored': 0, 'waiting': 0, 'failed': 0}
    assert not leaks, 'the key was logged'
