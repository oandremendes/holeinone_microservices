import email.message
import io
import json
import urllib.error
import urllib.request
import urllib.response
from datetime import timedelta

import pytest

import receiving
import state
from receiving_helpers import CFG, NOW, RUN, FakeOdoo, scan

QR_A = {'A': '500099871', 'D': 'FT', 'F': '20270104', 'G': 'FT 2027/123', 'H': 'JFX8K2M4-123'}
QR_B = {'A': '500099871', 'D': 'NC', 'F': '20270104', 'G': 'NC 2027/9', 'H': 'JFX8K2M4-124'}


def test_payload_of_a_pdf_with_two_codes(conn):
    fid = scan(conn, 'a' * 32, current_path='/mnt/GoogleDrive/ScanSnap/INTEGRATED/20270104_Teofilo.pdf',
               supplier_key='Teofilo', id_source='qr', status='queued', nif='500099871')
    row = dict(conn.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone())
    assert receiving.pdf_payload(row, [QR_A, QR_B]) == {
        'md5': 'a' * 32, 'supplier_key': 'Teofilo', 'id_source': 'qr', 'status': 'queued',
        'file_name': '20270104_Teofilo.pdf', 'path': 'INTEGRATED/20270104_Teofilo.pdf',
        'seen_at': row['created_at'],
        'papers': [{'nif': '500099871', 'atcud': 'JFX8K2M4-123', 'doc_ref': 'FT 2027/123',
                    'doc_type': 'FT', 'doc_date': '2027-01-04'},
                   {'nif': '500099871', 'atcud': 'JFX8K2M4-124', 'doc_ref': 'NC 2027/9',
                    'doc_type': 'NC', 'doc_date': '2027-01-04'}]}


def test_payload_of_a_pdf_nobody_could_name(conn):
    for key in ('unknown', 'Unknown_nc', None, ''):
        row = {'md5': 'b' * 32, 'supplier_key': key, 'id_source': 'none', 'status': 'review_folder',
               'current_path': '/somewhere/scan1.pdf', 'created_at': '2027-01-04T10:00:00+00:00'}
        p = receiving.pdf_payload(row, [], drive_url='https://drive.google.com/file/d/X/preview')
        assert (p['supplier_key'], p['papers'], p['path'], p['drive_url']) == \
               (None, [], 'scan1.pdf', 'https://drive.google.com/file/d/X/preview')


def test_a_scan_is_reported_once_and_again_when_it_changes(conn):
    fid = scan(conn, 'a' * 32, status='queued')
    odoo = FakeOdoo([(200, {'ok': True, 'pdfs': 1})])
    assert receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW) == {'reported': 1, 'refused': 0, 'ok': True}
    method, url, headers, body = odoo.calls[0]
    assert (method, url, headers['X-API-Key']) == ('POST', 'https://odoo.example/hio/receiving/scans', 'K')
    assert (body['run_started_at'], body['closing'], [p['md5'] for p in body['pdfs']]) == (RUN, False, ['a' * 32])
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert len(odoo.calls) == 1                                   # nothing new, not closing: no request
    state.set_status(conn, fid, 'sent')
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert odoo.calls[-1][3]['pdfs'][0]['status'] == 'sent'


def test_a_drive_link_becoming_known_reports_the_scan_again(conn):
    fid = scan(conn, 'a' * 32)
    odoo = FakeOdoo([(200, {'ok': True, 'pdfs': 1})])
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert 'drive_url' not in odoo.calls[0][3]['pdfs'][0]
    state.set_receiving_drive_id(conn, fid, 'X')
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert odoo.calls[1][3]['pdfs'][0]['drive_url'] == 'https://drive.google.com/file/d/X/preview'


def test_only_scans_of_the_last_days_are_reported(conn):
    scan(conn, 'a' * 32, created_at=NOW - timedelta(days=14, seconds=1))
    scan(conn, 'b' * 32, created_at=NOW - timedelta(days=14))
    odoo = FakeOdoo([(200, {'ok': True, 'pdfs': 1})])
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert [p['md5'] for p in odoo.calls[0][3]['pdfs']] == ['b' * 32]


def test_a_closing_report_always_goes(conn):
    odoo = FakeOdoo([(200, {'ok': True, 'pdfs': 0})])
    assert receiving.report(conn, CFG, RUN, True, http=odoo, now=NOW) == {'reported': 0, 'refused': 0, 'ok': True}
    assert (odoo.calls[0][3]['closing'], odoo.calls[0][3]['pdfs']) == (True, [])


def test_a_pdf_odoo_refuses_is_set_aside_and_the_rest_goes(conn):     # Review Focus 2
    bad = scan(conn, 'b' * 32); good = scan(conn, 'c' * 32)
    odoo = FakeOdoo([(400, {'error': 'pdf ' + 'b' * 32 + ': nif must be a string'}), (200, {'ok': True, 'pdfs': 1})])
    assert receiving.report(conn, CFG, RUN, True, http=odoo, now=NOW) == {'reported': 1, 'refused': 1, 'ok': True}
    assert [p['md5'] for p in odoo.calls[1][3]['pdfs']] == ['c' * 32]
    marks = {r['id']: r['receiving_sent'] for r in conn.execute("SELECT * FROM files")}
    assert marks[bad].startswith('refused:') and not marks[good].startswith('refused:')
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert len(odoo.calls) == 2                                   # the refused one is not sent again
    state.set_status(conn, bad, 'sent')                           # until it changes
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert [p['md5'] for p in odoo.calls[2][3]['pdfs']] == ['b' * 32]


def test_when_the_only_pdf_is_refused_the_closing_report_still_goes(conn, caplog):
    scan(conn, 'b' * 32, current_path='/somewhere/bad.pdf')
    refusal = (400, {'error': 'pdf ' + 'b' * 32 + ': nif must be a string'})
    odoo = FakeOdoo([refusal, (200, {'ok': True, 'pdfs': 0})])
    assert receiving.report(conn, CFG, RUN, True, http=odoo, now=NOW) == {'reported': 0, 'refused': 1, 'ok': True}
    assert odoo.calls[1][3]['pdfs'] == []
    assert 'bad.pdf' in caplog.text and 'nif must be a string' in caplog.text


def test_any_other_answer_marks_nothing(conn):                        # Review Focus 1
    fid = scan(conn, 'a' * 32)
    for answer in ((403, {'error': 'forbidden'}), (500, {}), (400, {'error': 'the body must be a JSON object'}),
                   (400, {'error': 'pdf ' + 'f' * 32 + ': not one that was sent'})):
        odoo = FakeOdoo([answer])
        assert receiving.report(conn, CFG, RUN, True, http=odoo, now=NOW)['ok'] is False
        assert len(odoo.calls) == 1
    assert conn.execute("SELECT receiving_sent FROM files WHERE id=?", (fid,)).fetchone()[0] is None


@pytest.mark.parametrize('body', [
    b'<html>maintenance</html>', b'{"error": "nope"}', b'', b'[]', b'null', b'{"ok": true}',
    b'{"ok": true, "pdfs": 0}', b'{"ok": true, "pdfs": 2}', b'{"ok": true, "pdfs": true}',
    b'{"ok": 1, "pdfs": 1}', b'{"ok": false, "pdfs": 1}'])
def test_a_200_that_is_not_odoos_acceptance_marks_nothing(conn, caplog, body):
    fid = scan(conn, 'a' * 32)
    asked = []
    def http(*a):
        asked.append(a)
        return 200, body
    assert receiving.report(conn, CFG, RUN, True, http=http, now=NOW) == {'reported': 0, 'refused': 0, 'ok': False}
    assert len(asked) == 1
    assert conn.execute("SELECT receiving_sent FROM files WHERE id=?", (fid,)).fetchone()[0] is None
    assert [r.levelname for r in caplog.records] == ['ERROR']
    assert 'HTTP 200' in caplog.text and 'not the expected' in caplog.text
    assert 'maintenance' not in caplog.text and '"pdfs"' not in caplog.text
    assert ('nope' in caplog.text) == (b'nope' in body)               # Odoo's own error text only


def test_the_right_answer_marks_the_scan(conn):
    fid = scan(conn, 'a' * 32)
    http = lambda *a: (200, b'{"ok": true, "pdfs": 1}')
    assert receiving.report(conn, CFG, RUN, True, http=http, now=NOW) == {'reported': 1, 'refused': 0, 'ok': True}
    assert conn.execute("SELECT receiving_sent FROM files WHERE id=?", (fid,)).fetchone()[0]


def test_a_400_that_names_no_sent_pdf_is_logged_with_its_text(conn, caplog):
    scan(conn, 'a' * 32)
    for error in ('the body must be a JSON object', 'pdf ' + 'f' * 32 + ': not one that was sent'):
        receiving.report(conn, CFG, RUN, True, http=FakeOdoo([(400, {'error': error})]), now=NOW)
        assert error in caplog.text


def test_an_answer_that_is_not_json_marks_nothing(conn, caplog):
    fid = scan(conn, 'a' * 32)
    for status in (400, 502):
        answer = receiving.report(conn, CFG, RUN, True, http=lambda *a: (status, b'<html>'), now=NOW)
        assert answer == {'reported': 0, 'refused': 0, 'ok': False}
        assert str(status) in caplog.text
    assert conn.execute("SELECT receiving_sent FROM files WHERE id=?", (fid,)).fetchone()[0] is None


def test_a_network_failure_leaves_the_ledger_alone(conn):             # Review Focus 1
    fid = scan(conn, 'a' * 32)
    def down(*a): raise OSError('no route to host')
    with pytest.raises(OSError):
        receiving.report(conn, CFG, RUN, True, http=down, now=NOW)
    assert conn.execute("SELECT receiving_sent FROM files WHERE id=?", (fid,)).fetchone()[0] is None


def many(conn, count):
    """That many scans; their md5s in the order they are sent."""
    conn.execute('PRAGMA synchronous=OFF')                        # hundreds of commits
    md5s = [f'{n:032x}' for n in range(count)]
    for md5 in md5s:
        scan(conn, md5)
    return md5s


def marked(conn):
    return [r['md5'] for r in conn.execute("SELECT md5 FROM files WHERE receiving_sent IS NOT NULL ORDER BY id")]


def sent(odoo):
    return [[p['md5'] for p in body['pdfs']] for _, _, _, body in odoo.calls]


def ok(count):
    return 200, {'ok': True, 'pdfs': count}


def refuse_all(asked):
    """An Odoo that refuses the first PDF of every request."""
    def http(method, url, headers, body):
        pdfs = json.loads(body)['pdfs']
        asked.append(len(pdfs))
        if not pdfs:
            return 200, b'{"ok": true, "pdfs": 0}'
        return 400, json.dumps({'error': f'pdf {pdfs[0]["md5"]}: unreadable'}).encode()
    return http


def test_many_scans_go_in_several_requests(conn):
    md5s = many(conn, 450)
    odoo = FakeOdoo([ok(200), ok(200), ok(50)])
    assert receiving.report(conn, CFG, RUN, True, http=odoo, now=NOW) == {'reported': 450, 'refused': 0, 'ok': True}
    assert sent(odoo) == [md5s[:200], md5s[200:400], md5s[400:]]
    assert [body['closing'] for _, _, _, body in odoo.calls] == [False, False, True]
    assert marked(conn) == md5s


def test_exactly_one_full_request_is_the_closing_one(conn):
    many(conn, 200)
    odoo = FakeOdoo([ok(200)])
    assert receiving.report(conn, CFG, RUN, True, http=odoo, now=NOW)['ok'] is True
    assert [(len(body['pdfs']), body['closing']) for _, _, _, body in odoo.calls] == [(200, True)]


def test_a_request_that_fails_stops_the_call_and_keeps_what_was_marked(conn):
    md5s = many(conn, 450)
    odoo = FakeOdoo([ok(200), (502, {})])
    assert receiving.report(conn, CFG, RUN, True, http=odoo, now=NOW) == {'reported': 200, 'refused': 0, 'ok': False}
    assert len(odoo.calls) == 2
    assert marked(conn) == md5s[:200]


def test_a_call_stops_after_twenty_refusals(conn, caplog):
    md5s = many(conn, 25)
    asked = []
    assert receiving.report(conn, CFG, RUN, True, http=refuse_all(asked), now=NOW) == \
           {'reported': 0, 'refused': 20, 'ok': False}
    assert len(asked) == 21                                       # the 21st refusal ends it
    assert marked(conn) == md5s[:20]
    assert caplog.records[-1].levelname == 'ERROR' and 'too many' in caplog.records[-1].getMessage()


def test_twenty_refusals_are_still_allowed(conn):
    many(conn, 20)
    asked = []
    assert receiving.report(conn, CFG, RUN, True, http=refuse_all(asked), now=NOW) == \
           {'reported': 0, 'refused': 20, 'ok': True}
    assert asked == list(range(20, -1, -1))


def test_the_report_waits_ten_seconds_and_the_other_calls_thirty(conn, monkeypatch):
    timeouts = []
    def down(opener, req, data=None, timeout=None):
        timeouts.append(timeout)
        raise urllib.error.URLError('down')
    monkeypatch.setattr(urllib.request.OpenerDirector, 'open', down)
    for call in (lambda: receiving.report(conn, CFG, RUN, True, now=NOW),
                 lambda: receiving.default_http('GET', 'https://odoo.example/x', {})):
        with pytest.raises(urllib.error.URLError):
            call()
    assert timeouts == [10, 30]


def test_the_key_is_never_logged(conn, caplog):
    scan(conn, 'a' * 32)
    cfg = {**CFG, 'api_key': 'SEGREDO-123'}
    with caplog.at_level('DEBUG'):
        receiving.report(conn, cfg, RUN, True, http=FakeOdoo([(403, {'error': 'forbidden'})]), now=NOW)
    assert 'SEGREDO-123' not in caplog.text


def test_default_http_returns_an_error_status_instead_of_raising(monkeypatch):
    def refuse(opener, req, data=None, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 403, 'Forbidden', {}, io.BytesIO(b'{"error": "forbidden"}'))
    monkeypatch.setattr(urllib.request.OpenerDirector, 'open', refuse)
    assert receiving.default_http('POST', 'https://odoo.example/x', {}, b'{}') == (403, b'{"error": "forbidden"}')


def test_default_http_does_not_follow_a_redirect():
    # A followed redirect would take the key elsewhere, and a 200 from a login
    # page would mark scans as reported.
    handler = receiving._NoRedirect()
    assert handler.redirect_request(None, None, 302, 'Found', {}, 'https://elsewhere.example/') is None


def test_default_http_makes_one_request_and_returns_the_redirect(monkeypatch):
    asked = []
    def answer(handler, req):
        asked.append((req.get_method(), req.full_url))
        headers = email.message.Message()
        headers['Location'] = 'https://elsewhere.example/login'
        response = urllib.response.addinfourl(io.BytesIO(b'moved'), headers, req.full_url, 302)
        response.msg = 'Found'
        return response
    monkeypatch.setattr(urllib.request.HTTPSHandler, 'https_open', answer)
    monkeypatch.setattr(urllib.request.HTTPHandler, 'http_open', answer)
    assert receiving.default_http('POST', 'https://odoo.example/x', {'X-API-Key': 'K'}, b'{}') == (302, b'moved')
    assert asked == [('POST', 'https://odoo.example/x')]
