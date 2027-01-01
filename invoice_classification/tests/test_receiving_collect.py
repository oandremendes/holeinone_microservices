import functools
import hashlib
import json
from zoneinfo import ZoneInfo

import pytest

import receiving

JPEG = b'\xff\xd8\xff\xe0' + b'0' * 100
MD5 = hashlib.md5(JPEG).hexdigest()
PHOTO = {'id': 7, 'taken_at': '2027-01-04T10:32:00Z', 'supplier': 'Teófilo', 'md5': MD5, 'size': 104}
CFG = {'enabled': True, 'url': 'https://odoo.example/', 'api_key': 'K', 'days': 14,
       'folder': 'Rececao', 'drive_remote': 'gdrive:Rececao', 'timezone': 'Europe/Lisbon'}

# tmp_path is no mount point
collect = functools.partial(receiving.collect, is_mount=lambda path: True)


@pytest.fixture(autouse=True)
def mounted(tmp_path):
    """tmp_path stands for the mounted Drive, which has the scans folder."""
    (tmp_path / 'ScanSnap').mkdir()


class FakeOdoo:
    """The three photo routes."""

    def __init__(self, photos, bytes_by_id, stored_status=None, pending_status=200):
        self.photos = photos
        self.bytes_by_id = bytes_by_id
        self.stored_status = stored_status or {}
        self.pending_status = pending_status
        self.stored = {}
        self.downloads = 0

    def __call__(self, method, url, headers, body=None):
        assert headers['X-API-Key'] == 'K'
        base = 'https://odoo.example/hio/receiving/photos/'
        assert url.startswith(base)
        rest = url.removeprefix(base).split('/')
        if (method, rest) == ('GET', ['pending']):
            return self.pending_status, json.dumps({'photos': self.photos}).encode()
        photo_id = int(rest[0])
        if method == 'GET' and len(rest) == 1:
            self.downloads += 1
            if photo_id not in self.bytes_by_id:
                return 404, b'{"error": "gone"}'
            return 200, self.bytes_by_id[photo_id]
        assert (method, rest[1:]) == ('POST', ['stored'])
        status = self.stored_status.get(photo_id, 200)
        if status == 200:
            self.stored[photo_id] = json.loads(body)
        return status, b'{}'


def test_file_names():                                               # Review Focus 4
    tz = ZoneInfo('Europe/Lisbon')
    name = lambda **over: receiving.photo_name({**PHOTO, **over}, tz)
    assert name() == ('2027', '01', '20270104_1032_Teofilo_7.jpg')
    assert name(taken_at='2027-07-04T23:30:00Z') == ('2027', '07', '20270705_0030_Teofilo_7.jpg')   # bar time
    assert name(supplier='../../etc/passwd')[2] == '20270104_1032_etc_passwd_7.jpg'
    assert name(supplier='Garrafeira Soares, Lda. 🍷')[2] == '20270104_1032_Garrafeira_Soares_Lda_7.jpg'
    assert name(supplier='///')[2] == '20270104_1032_Sem_fornecedor_7.jpg'
    assert name(supplier=None)[2] == '20270104_1032_Sem_fornecedor_7.jpg'
    assert name(supplier='x' * 90)[2] == '20270104_1032_' + 'x' * 40 + '_7.jpg'
    assert name(supplier='x' * 39 + ' yz')[2] == '20270104_1032_' + 'x' * 39 + '_7.jpg'   # cut on a separator


def test_a_photo_is_stored_and_confirmed(tmp_path):
    odoo = FakeOdoo([PHOTO], {7: JPEG})
    seen = []
    stats = collect(CFG, tmp_path, http=odoo, resolver=lambda remote: seen.append(remote) or ('DRV', MD5))
    assert stats == {'stored': 1, 'waiting': 0, 'failed': 0}
    file = tmp_path / 'Rececao' / '2027' / '01' / '20270104_1032_Teofilo_7.jpg'
    assert file.read_bytes() == JPEG
    assert seen == ['gdrive:Rececao/2027/01/20270104_1032_Teofilo_7.jpg']
    assert odoo.stored[7] == {'md5': MD5, 'drive_url': 'https://drive.google.com/file/d/DRV/preview',
                              'path': 'Rececao/2027/01/20270104_1032_Teofilo_7.jpg'}
    assert [p.name for p in file.parent.iterdir()] == [file.name]          # no temporary file left


def test_not_yet_in_drive_waits_and_is_not_written_twice(tmp_path):   # Review Focus 3
    odoo = FakeOdoo([PHOTO], {7: JPEG})
    assert collect(CFG, tmp_path, http=odoo, resolver=lambda r: None) == \
           {'stored': 0, 'waiting': 1, 'failed': 0}
    assert odoo.stored == {}
    downloads = odoo.downloads
    assert collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', MD5))['stored'] == 1
    assert odoo.downloads == downloads                                # the file was there: no second download


def test_bytes_that_are_not_the_listed_photo_are_not_written(tmp_path):   # Review Focus 3
    odoo = FakeOdoo([PHOTO], {7: JPEG[:50]})
    assert collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', MD5)) == \
           {'stored': 0, 'waiting': 0, 'failed': 1}
    assert not (tmp_path / 'Rececao').exists() or not list((tmp_path / 'Rececao').rglob('*.jpg'))
    assert odoo.stored == {}


def test_a_photo_odoo_no_longer_holds_is_not_written(tmp_path, caplog):
    odoo = FakeOdoo([PHOTO], {})
    assert collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', MD5))['failed'] == 1
    assert not list(tmp_path.rglob('*.jpg')) and odoo.stored == {}
    assert 'photo 7' in caplog.text and '404' in caplog.text


def test_a_damaged_file_in_place_is_replaced(tmp_path):
    file = tmp_path / 'Rececao' / '2027' / '01' / '20270104_1032_Teofilo_7.jpg'
    file.parent.mkdir(parents=True); file.write_bytes(JPEG[:10])
    odoo = FakeOdoo([PHOTO], {7: JPEG})
    assert collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', MD5))['stored'] == 1
    assert file.read_bytes() == JPEG


def test_a_photo_is_not_confirmed_while_drive_holds_other_bytes(tmp_path, caplog):
    # Drive still has the damaged file while the replacement is being uploaded
    file = tmp_path / 'Rececao' / '2027' / '01' / '20270104_1032_Teofilo_7.jpg'
    file.parent.mkdir(parents=True); file.write_bytes(JPEG[:10])
    odoo = FakeOdoo([PHOTO], {7: JPEG})
    old = hashlib.md5(JPEG[:10]).hexdigest()
    with caplog.at_level('INFO'):
        assert collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', old)) == \
               {'stored': 0, 'waiting': 1, 'failed': 0}
    assert file.read_bytes() == JPEG and odoo.stored == {}
    assert [(r.levelname, 'photo 7' in r.getMessage()) for r in caplog.records] == [('INFO', True)]
    downloads = odoo.downloads
    assert collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', MD5.upper()))['stored'] == 1
    assert odoo.stored[7]['md5'] == MD5                               # as Odoo listed it: it compares exactly
    assert odoo.downloads == downloads


def test_a_write_that_fails_leaves_no_file_behind(tmp_path, monkeypatch):
    def full(source, target): raise OSError('no space left on device')
    monkeypatch.setattr(receiving.os, 'replace', full)
    odoo = FakeOdoo([PHOTO], {7: JPEG})
    assert collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', MD5))['failed'] == 1
    assert [p for p in tmp_path.rglob('*') if p.is_file()] == []
    assert odoo.stored == {}


def test_refusals_from_odoo_are_counted_and_the_next_photo_still_goes(tmp_path, caplog):
    other = {**PHOTO, 'id': 8}
    odoo = FakeOdoo([PHOTO, other], {7: JPEG, 8: JPEG}, stored_status={7: 409})
    assert collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', MD5)) == \
           {'stored': 1, 'waiting': 0, 'failed': 1}
    assert 8 in odoo.stored and 'photo 7' in caplog.text


def test_a_photo_that_raises_does_not_hold_back_the_next(tmp_path, caplog):
    odoo = FakeOdoo([PHOTO, {**PHOTO, 'id': 8}], {7: JPEG, 8: JPEG})
    def flaky(method, url, headers, body=None):
        if url.endswith('/photos/7'):
            # such an error can carry the key or part of the photo in its text
            raise ValueError(f'bad header {headers["X-API-Key"]} {JPEG!r}')
        return odoo(method, url, headers, body)
    with caplog.at_level('DEBUG'):
        stats = collect(CFG, tmp_path, http=flaky, resolver=lambda r: ('DRV', MD5))
    assert stats == {'stored': 1, 'waiting': 0, 'failed': 1}
    assert 'photo 7' in caplog.text and 'ValueError' in caplog.text
    assert 'bad header' not in caplog.text and '0000' not in caplog.text


def test_no_list_no_work(tmp_path):
    odoo = FakeOdoo([], {}, pending_status=403)
    assert collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', MD5)) == \
           {'stored': 0, 'waiting': 0, 'failed': 0}
    assert not (tmp_path / 'Rececao').exists()


@pytest.mark.parametrize('answer', [b'<html>', b'{}', b'[]', b'{"photos": null}'])
def test_a_list_that_cannot_be_read_is_no_work(tmp_path, caplog, answer):
    assert collect(CFG, tmp_path, http=lambda *a: (200, answer), resolver=lambda r: ('DRV', MD5)) == \
           {'stored': 0, 'waiting': 0, 'failed': 0}
    assert [r.levelname for r in caplog.records] == ['ERROR']
    assert list(tmp_path.iterdir()) == [tmp_path / 'ScanSnap']


@pytest.mark.parametrize('marker', ['nothing', 'a file'])
def test_nothing_is_done_when_the_drive_is_not_mounted(tmp_path, caplog, marker):
    # Writing into the bare mount point would keep rclone from mounting again
    (tmp_path / 'ScanSnap').rmdir()
    if marker == 'a file':
        (tmp_path / 'ScanSnap').write_bytes(b'')
    before = list(tmp_path.rglob('*'))
    def no_request(*a): raise AssertionError('a request was made')
    assert collect(CFG, tmp_path, http=no_request, resolver=lambda r: ('DRV', MD5)) == \
           {'stored': 0, 'waiting': 0, 'failed': 0}
    assert list(tmp_path.rglob('*')) == before
    assert 'not mounted' in caplog.text and str(tmp_path) in caplog.text


@pytest.mark.parametrize('options', [{'is_mount': lambda path: False}, {}], ids=['told', 'default'])
def test_a_scans_folder_without_a_mount_is_not_the_drive(tmp_path, caplog, options):
    # the pipeline itself can leave a ScanSnap folder in the bare mount point
    def no_request(*a): raise AssertionError('a request was made')
    assert receiving.collect(CFG, tmp_path, http=no_request, resolver=lambda r: ('DRV', MD5), **options) == \
           {'stored': 0, 'waiting': 0, 'failed': 0}
    assert list(tmp_path.rglob('*')) == [tmp_path / 'ScanSnap']
    assert 'not mounted' in caplog.text


def test_a_mount_lost_during_the_run_is_seen_with_the_scans_folder_still_there(tmp_path, caplog):
    odoo = FakeOdoo([PHOTO, {**PHOTO, 'id': 8}], {7: JPEG, 8: JPEG})
    asked = []
    def is_mount(path):
        asked.append(path)
        return not odoo.stored
    assert receiving.collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', MD5), is_mount=is_mount) == \
           {'stored': 1, 'waiting': 0, 'failed': 1}
    assert [p.name for p in tmp_path.rglob('*.jpg')] == ['20270104_1032_Teofilo_7.jpg']
    assert set(asked) == {tmp_path}


def test_a_mount_root_that_does_not_exist_is_not_created(tmp_path):
    root = tmp_path / 'GoogleDrive'
    collect(CFG, root, http=FakeOdoo([PHOTO], {7: JPEG}), resolver=lambda r: ('DRV', MD5))
    assert not root.exists()


def test_a_mount_lost_during_the_run_stops_the_writing(tmp_path, caplog):
    odoo = FakeOdoo([PHOTO, {**PHOTO, 'id': 8}, {**PHOTO, 'id': 9}], {7: JPEG, 8: JPEG, 9: JPEG})
    def unmounting(method, url, headers, body=None):
        answer = odoo(method, url, headers, body)
        if url.endswith('/7/stored'):
            (tmp_path / 'ScanSnap').rmdir()
        return answer
    assert collect(CFG, tmp_path, http=unmounting, resolver=lambda r: ('DRV', MD5)) == \
           {'stored': 1, 'waiting': 0, 'failed': 1}
    assert [p.name for p in tmp_path.rglob('*.jpg')] == ['20270104_1032_Teofilo_7.jpg']
    assert odoo.downloads == 2                                        # the third is not attempted
    assert not (tmp_path / 'ScanSnap').exists()
    assert 'not mounted' in caplog.text


@pytest.mark.parametrize('bad_id', ['../7', '../../../7', 'abc', None])
def test_a_photo_without_an_integer_id_fails_and_the_next_still_goes(tmp_path, caplog, bad_id):
    odoo = FakeOdoo([{**PHOTO, 'id': bad_id}, PHOTO], {7: JPEG})
    urls = []
    def recording(method, url, headers, body=None):
        urls.append(url.partition('/photos/')[2])
        return odoo(method, url, headers, body)
    assert collect(CFG, tmp_path, http=recording, resolver=lambda r: ('DRV', MD5)) == \
           {'stored': 1, 'waiting': 0, 'failed': 1}
    assert urls == ['pending', '7', '7/stored']                       # none made from the bad id
    assert [p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob('*') if p.is_file()] == \
           ['Rececao/2027/01/20270104_1032_Teofilo_7.jpg']
    assert odoo.downloads == 1 and list(odoo.stored) == [7]
    assert [r.levelname for r in caplog.records] == ['ERROR']


THREE = [PHOTO, {**PHOTO, 'id': 8}, {**PHOTO, 'id': 9}]


def test_no_photo_is_started_once_the_time_is_spent(tmp_path, caplog):
    odoo = FakeOdoo(THREE, {7: JPEG, 8: JPEG, 9: JPEG})
    clock = lambda: 1000.0 + (61 if odoo.downloads else 0)            # jumps during the first
    with caplog.at_level('INFO'):
        stats = collect(CFG, tmp_path, http=odoo, resolver=lambda r: ('DRV', MD5), clock=clock)
    assert stats == {'stored': 1, 'waiting': 2, 'failed': 0}           # the one started is finished
    assert odoo.downloads == 1 and list(odoo.stored) == [7]
    assert [r.levelname for r in caplog.records] == ['INFO']
    assert '2 photo' in caplog.text and 'next run' in caplog.text


def test_with_no_time_at_all_no_photo_is_started(tmp_path):
    odoo = FakeOdoo(THREE, {7: JPEG, 8: JPEG, 9: JPEG})
    stats = collect({**CFG, 'collect_seconds': 0}, tmp_path, http=odoo,
                              resolver=lambda r: ('DRV', MD5), clock=lambda: 5.0)
    assert stats == {'stored': 0, 'waiting': 3, 'failed': 0}
    assert odoo.downloads == 0 and odoo.stored == {}


def test_the_default_drive_lookup_is_short(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(receiving.odoo_send, 'resolve_drive_file',
                        lambda remote, **kwargs: seen.append(kwargs) or ('DRV', MD5))
    assert collect(CFG, tmp_path, http=FakeOdoo([PHOTO], {7: JPEG}))['stored'] == 1
    assert seen == [{'timeout': 10}]
