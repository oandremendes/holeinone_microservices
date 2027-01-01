"""receiving.py against a real Odoo with hio_receiving installed, never in a
normal run: it needs HIO_RECEIVING_LIVE_URL and HIO_RECEIVING_LIVE_KEY.

Point it at a test database only. The scan it reports stays there, and every
photo Odoo is holding is collected into a temporary folder and released.
"""
import hashlib
import json
import os
import uuid

import pytest

import api_config
import receiving
import state

URL = os.environ.get('HIO_RECEIVING_LIVE_URL')
KEY = os.environ.get('HIO_RECEIVING_LIVE_KEY')

if not (URL and KEY):
    pytest.skip('HIO_RECEIVING_LIVE_URL and HIO_RECEIVING_LIVE_KEY are not set',
                allow_module_level=True)

RUN = '2027-01-01T12:00:00Z'


class _Secret(str):
    """The key, kept out of the arguments pytest prints in a traceback."""

    def __repr__(self):
        return "'<key>'"


def _config(key):
    cfg = api_config.get_receiving(
        {'receiving': {'enabled': True, 'url': URL, 'api_key': key}})
    assert cfg['enabled'], 'the URL or the key has blanks or non-ASCII characters'
    cfg['api_key'] = _Secret(cfg['api_key'])
    return cfg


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
    """receiving.default_http, remembering what was asked and answered."""

    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body=None):
        status, raw = receiving.default_http(method, url, headers, body)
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
    status, raw = receiving.default_http(
        'GET', cfg['url'].rstrip('/') + '/hio/receiving/photos/pending',
        {'X-API-Key': cfg['api_key']})
    assert status == 200
    return json.loads(raw)['photos']


def test_a_wrong_key_is_refused(conn, tmp_path, mount, caplog):
    wrong = _config('wrong-' + uuid.uuid4().hex)
    new_scan(conn, tmp_path)

    result = receiving.report(conn, wrong, RUN, closing=True)
    assert result == {'reported': 0, 'refused': 0, 'ok': False}
    counts = receiving.collect(wrong, mount, resolver=in_drive(wrong, mount))
    assert counts == {'stored': 0, 'waiting': 0, 'failed': 0}

    assert caplog.text.count('HTTP 403') == 2
    assert KEY not in caplog.text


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


def test_the_photos_odoo_holds_are_carried_to_the_drive(cfg, mount, caplog):
    held = pending(cfg)
    resolver = in_drive(cfg, mount)

    first = receiving.collect(cfg, mount, resolver=resolver)
    print(f'\nheld: {len(held)}; first collect: {first}')
    assert first == {'stored': len(held), 'waiting': 0, 'failed': 0}
    written = {hashlib.md5(f.read_bytes()).hexdigest()
               for f in (mount / cfg['folder']).rglob('*.jpg')}
    assert written == {photo['md5'] for photo in held}

    assert pending(cfg) == []
    second = receiving.collect(cfg, mount, resolver=resolver)
    print(f'second collect: {second}')
    assert second == {'stored': 0, 'waiting': 0, 'failed': 0}
    assert KEY not in caplog.text
