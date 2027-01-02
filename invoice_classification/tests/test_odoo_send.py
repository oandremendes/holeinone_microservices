import pytest
import odoo_send

FILE_ROW = {'id': 7, 'md5': 'abc', 'supplier_key': 'teofilo_nc',
            'current_path': '/x/INTEGRATED/2026/03/20260315_Teofilo_nc.pdf'}
EXT = {'invoice_ref': 'C CAAU/022263', 'date': '2026-07-21', 'due_date': None,
       'customer_nif': '508179947', 'base_cents': 42000, 'iva_cents': 0,
       'total_cents': 42000, 'total_vasilhame_cents': None,
       'total_document_cents': None,
       'lines': [{'description': 'Barril', 'supplier_code': 'B1',
                  'quantity': 2.0, 'unit_price_eur': 10.5, 'discount_pct': None,
                  'iva_rate_pct': 0.0, 'line_net_cents': 42000,
                  'line_total_cents': 42000}],
       'taxes': [{'rate_pct': 0.0, 'base_cents': 42000, 'value_cents': 0}]}


def test_build_payload():
    p = odoo_send.build_payload(FILE_ROW, EXT, document_url='https://d/p')
    assert p['vendor_name'] == 'Teofilo'          # _nc stripped, capitalized
    assert p['invoice_number'] == 'C CAAU/022263'
    assert p['total_amount'] == 420.0 and p['vat_amount'] == 0.0
    assert p['document_name'] == '20260315_Teofilo_nc.pdf'
    assert p['external_document_id'] == '7' and p['md5'] == 'abc'
    assert p['items'][0]['designation'] == 'Barril'
    assert p['document_url'] == 'https://d/p'


def test_build_payload_requires_ref():
    with pytest.raises(ValueError):
        odoo_send.build_payload(FILE_ROW, dict(EXT, invoice_ref=None))


def test_send_ok_and_error():
    seen = {}
    def poster(url, body, headers):
        seen.update(url=url, body=body)
        return {'result': {'ok': 1}}
    r = odoo_send.send({'a': 1}, 'https://odoo.example', 'KEY', poster=poster)
    assert r == {'ok': 1}
    assert seen['url'].endswith('/webhook/claude/invoice')
    assert seen['body']['api_key'] == 'KEY'
    with pytest.raises(RuntimeError):
        odoo_send.send({}, 'https://odoo.example', 'KEY',
                       poster=lambda *a: {'error': {'message': 'nope'}})


def test_resolve_drive_id_tries_shared_with_me_first():
    calls = []
    def run(cmd, **kw):
        calls.append(cmd)
        class P: returncode, stdout = 0, 'FILEID123\n'
        return P()
    assert odoo_send.resolve_drive_id('gdrive:ScanSnap/x.pdf', run=run) == 'FILEID123'
    assert len(calls) == 1
    assert '--drive-shared-with-me' in calls[0]
    assert calls[0][-1] == 'gdrive:ScanSnap/x.pdf'


def test_resolve_drive_id_falls_back_to_owned_drive():
    calls = []
    def run(cmd, **kw):
        calls.append(cmd)
        class P: pass
        P.returncode = 0
        P.stdout = '' if '--drive-shared-with-me' in cmd else 'OWNED42\n'
        return P()
    assert odoo_send.resolve_drive_id('gdrive:ScanSnap/x.pdf', run=run) == 'OWNED42'
    assert len(calls) == 2
    assert '--drive-shared-with-me' not in calls[1]


def test_resolve_drive_id_passes_its_timeout():
    seen = []
    def run(cmd, **kw):
        seen.append(kw['timeout'])
        return type('P', (), {'returncode': 0, 'stdout': 'ID\n'})()
    assert odoo_send.resolve_drive_id('gdrive:x', run=run, timeout=10) == 'ID'
    assert odoo_send.resolve_drive_id('gdrive:x', run=run) == 'ID'
    assert seen == [10, 30]


def _rclone(*outputs, calls):
    """A fake `run`: one (returncode, stdout) per call."""
    def run(cmd, **kw):
        calls.append((cmd, kw))
        class P: returncode, stdout = outputs[len(calls) - 1]
        return P()
    return run


def test_resolve_drive_file_gives_id_and_md5_of_the_shared_file():
    calls = []
    run = _rclone((0, 'FILEID123;0cc175b9c0f1b6a831c399e269772661\n'), calls=calls)
    assert odoo_send.resolve_drive_file('gdrive:Rececao/x.jpg', run=run, timeout=7) == \
           ('FILEID123', '0cc175b9c0f1b6a831c399e269772661')
    (cmd, kw), = calls
    assert cmd == ['rclone', 'lsf', '--hash', 'MD5', '--format', 'ih', '--separator', ';',
                   '--drive-shared-with-me', 'gdrive:Rececao/x.jpg']
    assert kw['timeout'] == 7


@pytest.mark.parametrize('first', [(0, ''), (3, '')])
def test_resolve_drive_file_falls_back_to_owned_drive(first):
    calls = []
    run = _rclone(first, (0, 'OWNED42;abc\n'), calls=calls)
    assert odoo_send.resolve_drive_file('gdrive:Rececao/x.jpg', run=run) == ('OWNED42', 'abc')
    assert len(calls) == 2 and '--drive-shared-with-me' not in calls[1][0]


@pytest.mark.parametrize('line', ['FILEID123;\n', ';abc\n', 'FILEID123\n'])
def test_resolve_drive_file_without_id_or_md5_is_nothing(line):
    run = _rclone((0, line), (0, line), calls=[])
    assert odoo_send.resolve_drive_file('gdrive:Rececao/x.jpg', run=run) is None


def test_resolve_drive_file_failures_are_nothing():
    assert odoo_send.resolve_drive_file('r:x', run=_rclone((1, ''), (1, ''), calls=[])) is None
    def hung(cmd, **kw): raise OSError('rclone is not there')
    assert odoo_send.resolve_drive_file('r:x', run=hung) is None


def test_invoice_type_makro_only():
    # historical convention: everything is 'beverage' (webhook default, field
    # omitted) except Makro, whose records are typed 'makro' (as Docupipe did)
    p = odoo_send.build_payload(dict(FILE_ROW, supplier_key='makro'), dict(EXT))
    assert p['invoice_type'] == 'makro'
    p2 = odoo_send.build_payload(dict(FILE_ROW, supplier_key='makro_gas'), dict(EXT))
    assert p2['invoice_type'] == 'makro'
    assert 'invoice_type' not in odoo_send.build_payload(FILE_ROW, dict(EXT))


def test_payload_carries_atcud():
    # the ATCUD (QR field H) is the deterministic join key with Odoo's
    # Monthly Reconciliation lines (at_code) — reconciliation phase 1
    p = odoo_send.build_payload(dict(FILE_ROW, atcud='JFZ4PTHN-011485'), dict(EXT))
    assert p['atcud'] == 'JFZ4PTHN-011485'
    assert 'atcud' not in odoo_send.build_payload(dict(FILE_ROW), dict(EXT))


def test_payload_carries_qr_doc_type():
    # o tipo de documento do QR (campo D) é o sinal primário de nota de
    # crédito no Odoo — dispensa esperar pela linha de reconciliação
    p = odoo_send.build_payload(dict(FILE_ROW, doc_type='NC'), dict(EXT))
    assert p['doc_type'] == 'NC'
    assert 'doc_type' not in odoo_send.build_payload(dict(FILE_ROW), dict(EXT))
