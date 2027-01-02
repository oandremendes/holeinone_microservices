"""What phase A of the pipeline writes in the ledger, as the scan report sends it."""
import json

import pytest

import pipeline
import receiving
import state
from qr import QrHit, parse_payload
from receiving_helpers import CFG, RUN

INVOICE = ('A:504350900*B:508179947*C:PT*D:FT*E:N*F:20260315*'
           'G:FT FT100/011485*H:JFZ4PTHN-011485*N:72.35*O:446.93')
RECEIPT = ('A:504350900*B:508179947*C:PT*D:RG*E:N*F:20260316*'
           'G:RG RG100/000012*H:JFZ4PTHN-000012*N:0.00*O:446.93')
INVOICE_PAPER = {'nif': '504350900', 'atcud': 'JFZ4PTHN-011485', 'doc_ref': 'FT FT100/011485',
                 'doc_type': 'FT', 'doc_date': '2026-03-15'}


class PhaseA:
    """A ScanSnap folder, the pipeline that files its scans, and an Odoo that
    takes every report."""

    def __init__(self, conn, source, monkeypatch):
        self.conn, self.source, self.monkeypatch = conn, source, monkeypatch
        self.dirs = pipeline.dirs_for_source(source)
        for folder in (source, *self.dirs.values()):
            folder.mkdir(parents=True, exist_ok=True)
        state.seed_suppliers(conn, {'novadis': ('504350900', 'Novadis')})

    def scan(self, content, code=None):
        hits = [QrHit(1, code, parse_payload(code))] if code else []
        self.monkeypatch.setattr(pipeline, 'qr_decode', lambda path: hits)
        pdf = self.source / 'scan.pdf'
        pdf.write_bytes(content)
        return pipeline.handle_new_file(pdf, self.conn, self.dirs, lambda path: ('unknown', None))

    def report(self):
        """The PDFs of one report."""
        sent = []
        def odoo(method, url, headers, body):
            pdfs = json.loads(body)['pdfs']
            sent.extend(pdfs)
            return 200, json.dumps({'ok': True, 'pdfs': len(pdfs)}).encode()
        result = receiving.report(self.conn, CFG, RUN, True, http=odoo)
        assert result == {'reported': len(sent), 'refused': 0, 'ok': True}
        return sent


@pytest.fixture
def phase_a(conn, tmp_path, monkeypatch):
    return PhaseA(conn, tmp_path / 'ScanSnap', monkeypatch)


def summary(pdf):
    return {k: pdf[k] for k in ('supplier_key', 'id_source', 'status', 'path', 'papers')}


def test_an_invoice_is_sent_with_its_paper(phase_a):
    assert phase_a.scan(b'%PDF one', INVOICE)['action'] == 'INTEGRATED'
    [pdf] = phase_a.report()
    assert summary(pdf) == {'supplier_key': 'novadis', 'id_source': 'qr', 'status': 'queued',
                            'path': 'INTEGRATED/20260315_Novadis.pdf', 'papers': [INVOICE_PAPER]}


@pytest.mark.parametrize('again', [b'%PDF one', b'%PDF two'], ids=['same-bytes', 'same-invoice'])
def test_a_duplicate_is_not_sent(phase_a, again):
    phase_a.scan(b'%PDF one', INVOICE)
    assert len(phase_a.report()) == 1
    assert phase_a.scan(again, INVOICE)['action'] == 'DUPLICATE'
    assert phase_a.report() == []


def test_a_rescan_of_a_bad_original_sends_both(phase_a):
    original = phase_a.scan(b'%PDF one', INVOICE)
    [first] = phase_a.report()
    state.record_error(phase_a.conn, original['file_id'], 'x', permanent=True)
    assert phase_a.scan(b'%PDF two', INVOICE)['action'] == 'SUPERSEDE'
    old, new = phase_a.report()
    assert (old['md5'], old['status'], old['papers']) == (first['md5'], 'superseded', [INVOICE_PAPER])
    assert new['md5'] != first['md5']
    assert summary(new) == summary(first)                 # it took the place of the original
    assert phase_a.report() == []


def test_a_receipt_that_is_parked_is_sent(phase_a):
    assert phase_a.scan(b'%PDF one', RECEIPT)['action'] == 'NAO_FATURA'
    [pdf] = phase_a.report()
    assert summary(pdf) == {
        'supplier_key': 'novadis', 'id_source': 'qr', 'status': 'nao_fatura',
        'path': '2026/Outros Documentos fiscais/20260316_Novadis.pdf',
        'papers': [{'nif': '504350900', 'atcud': 'JFZ4PTHN-000012', 'doc_ref': 'RG RG100/000012',
                    'doc_type': 'RG', 'doc_date': '2026-03-16'}]}


def test_a_pdf_nobody_could_identify_is_sent_without_papers(phase_a):
    assert phase_a.scan(b'%PDF one')['action'] == 'REVIEW'
    [pdf] = phase_a.report()
    assert summary(pdf) == {'supplier_key': None, 'id_source': 'none', 'status': 'review_folder',
                            'path': 'REVIEW/scan.pdf', 'papers': []}
