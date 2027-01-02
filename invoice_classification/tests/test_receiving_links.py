from datetime import timedelta

import odoo_send
import receiving
import state
from receiving_helpers import CFG, NOW, RUN, FakeOdoo, scan

LINKS = {**CFG, 'link_lookups': 3, 'scans_remote': 'gdrive:ScanSnap'}


def review(conn, c, **fields):
    """A held scan in the ScanSnap folder of the Drive."""
    fields.setdefault('status', 'review_folder')
    return scan(conn, c * 32, current_path=f'/mnt/GoogleDrive/ScanSnap/REVIEW/{c}.pdf', **fields)


def drive_ids(conn):
    return [r['receiving_drive_id'] for r in conn.execute("SELECT * FROM files ORDER BY id")]


def test_links_are_looked_up_for_a_few_unsent_scans_newest_first(conn):
    for c, s in (('a', 'review_folder'), ('b', 'sent'), ('c', 'needs_review'), ('d', 'nao_fatura')):
        review(conn, c, status=s)
    asked = []
    # three eligible rows, and a number of 5-minute periods that is a multiple of three: offset 0
    now = NOW - timedelta(minutes=5)
    assert int(now.timestamp()) // 300 % 3 == 0
    found = receiving.resolve_links(conn, {**LINKS, 'link_lookups': 2},
                                    resolver=lambda remote: asked.append(remote) or 'DRV', now=now)
    assert found == 2
    assert asked == ['gdrive:ScanSnap/REVIEW/d.pdf', 'gdrive:ScanSnap/REVIEW/c.pdf']
    assert drive_ids(conn) == [None, None, 'DRV', 'DRV']


def test_the_lookups_rotate_so_that_every_scan_is_asked_about(conn):
    for c in 'abcde':
        review(conn, c)
    asked = []
    for run in range(5):
        receiving.resolve_links(conn, {**LINKS, 'link_lookups': 2}, resolver=asked.append,
                                now=NOW + timedelta(minutes=5 * run))
    assert len(asked) == 10
    assert set(asked) == {f'gdrive:ScanSnap/REVIEW/{c}.pdf' for c in 'abcde'}


def test_a_call_never_asks_about_the_same_scan_twice(conn):
    for c in 'ab':
        review(conn, c)
    for run in range(2):                                   # both offsets
        asked = []
        receiving.resolve_links(conn, LINKS, resolver=asked.append,
                                now=NOW + timedelta(minutes=5 * run))
        assert sorted(asked) == ['gdrive:ScanSnap/REVIEW/a.pdf', 'gdrive:ScanSnap/REVIEW/b.pdf']


def test_a_link_found_is_reported_with_the_scan(conn):
    review(conn, 'a')
    odoo = FakeOdoo([(200, {'ok': True, 'pdfs': 1})])
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert 'drive_url' not in odoo.calls[0][3]['pdfs'][0]
    receiving.resolve_links(conn, LINKS, resolver=lambda r: 'DRV', now=NOW)
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert odoo.calls[1][3]['pdfs'][0]['drive_url'] == 'https://drive.google.com/file/d/DRV/preview'


def test_files_outside_scansnap_and_zero_lookups_ask_nothing(conn):
    asked = []
    scan(conn, 'a' * 32, status='review_folder', current_path='/elsewhere/a.pdf')
    assert receiving.resolve_links(conn, LINKS, resolver=asked.append, now=NOW) == 0
    review(conn, 'b')
    review(conn, 'c')                      # two rows: a slice to -1 would still keep one
    for lookups in (0, -1):
        assert receiving.resolve_links(conn, {**LINKS, 'link_lookups': lookups},
                                       resolver=asked.append, now=NOW) == 0
        assert asked == []


def test_a_scan_with_a_link_or_too_old_to_be_reported_is_not_asked_about(conn):
    review(conn, 'a', created_at=NOW - timedelta(days=14, seconds=1))
    state.set_receiving_drive_id(conn, review(conn, 'b'), 'OLD')
    review(conn, 'c', created_at=NOW - timedelta(days=14))
    asked = []
    receiving.resolve_links(conn, LINKS, resolver=lambda r: asked.append(r) or 'DRV', now=NOW)
    assert asked == ['gdrive:ScanSnap/REVIEW/c.pdf']
    assert drive_ids(conn) == [None, 'OLD', 'DRV']


def test_a_lookup_that_finds_nothing_or_fails_does_not_stop_the_others(conn, caplog):
    for c in 'abc':
        review(conn, c)
    def resolver(remote):
        if remote.endswith('c.pdf'):
            raise OSError('SEGREDO')
        return None if remote.endswith('b.pdf') else 'DRV'
    assert receiving.resolve_links(conn, LINKS, resolver=resolver, now=NOW) == 1
    assert drive_ids(conn) == ['DRV', None, None]
    assert 'OSError' in caplog.text and 'SEGREDO' not in caplog.text


def test_the_default_lookup_gives_rclone_ten_seconds(conn, monkeypatch):
    seen = []
    def resolve_drive_id(remote, run=None, timeout=30):
        seen.append((remote, timeout))
        return 'DRV'
    monkeypatch.setattr(odoo_send, 'resolve_drive_id', resolve_drive_id)
    review(conn, 'a')
    assert receiving.resolve_links(conn, LINKS, now=NOW) == 1
    assert seen == [('gdrive:ScanSnap/REVIEW/a.pdf', 10)]
