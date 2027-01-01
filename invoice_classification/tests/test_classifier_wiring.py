import runpy
import sys
from datetime import datetime, timezone

import pytest

import classifier
import classifier as clf
import pipeline
import receiving
import state
import api_config


class FakeClassifier:
    def classify(self, pdf_path):
        from classifier import ClassificationResult
        return ClassificationResult(supplier='teofilo', confidence=0.95,
                                    method='ocr', details={},
                                    invoice_date='20260120')


def test_process_and_move_enqueues_via_pipeline(conn, tmp_path, monkeypatch):
    src = tmp_path / 'ScanSnap'
    src.mkdir()
    (src / 'scan.pdf').write_bytes(b'%PDF x')
    dirs = {'integrated': src / 'INTEGRATED', 'review': src / 'REVIEW',
            'duplicados': tmp_path / 'Duplicados', 'extracted': src / 'EXTRACTED'}
    monkeypatch.setattr(pipeline, 'qr_decode', lambda p: [])
    stats = clf.process_and_move(FakeClassifier(), src, src / 'MATCHED',
                                 dirs['review'], dirs['integrated'],
                                 conn=conn, dirs_extra=dirs)
    assert stats['integrated'] == 1
    assert (dirs['integrated'] / '20260120_Teofilo.pdf').exists()
    assert len(state.pending(conn)) == 1


def test_legacy_upload_not_called_by_default(conn, tmp_path, monkeypatch):
    src = tmp_path / 'ScanSnap'
    src.mkdir()
    (src / 'scan.pdf').write_bytes(b'%PDF x')
    called = []
    monkeypatch.setattr(clf, 'upload_to_api', lambda *a: called.append(a) or
                        {'success': True})
    monkeypatch.setattr(pipeline, 'qr_decode', lambda p: [])
    dirs = {'integrated': src / 'INTEGRATED', 'review': src / 'REVIEW',
            'duplicados': tmp_path / 'Duplicados', 'extracted': src / 'EXTRACTED'}
    clf.process_and_move(FakeClassifier(), src, src / 'MATCHED', dirs['review'],
                         dirs['integrated'], upload=True, conn=conn, dirs_extra=dirs)
    assert called == []   # neutralized: legacy_apis_enabled() is False by default


def test_run_drain_invokes_pipeline_drain(tmp_path, monkeypatch):
    """C3: the standalone drain codepath (classifier.py drain) calls
    pipeline.drain once with the configured Odoo settings."""
    calls = []
    monkeypatch.setattr(pipeline, 'drain',
                        lambda conn, dirs, cfg, **kw: calls.append((dirs, cfg, kw))
                        or {'sent': 0})
    real_connect = state.connect
    monkeypatch.setattr(state, 'connect',
                        lambda p: real_connect(tmp_path / 'state.db'))
    odoo = {'webhook_url': 'u', 'api_key': 'k', 'drive_remote': 'g:ScanSnap'}
    monkeypatch.setattr(api_config, 'get_odoo', lambda *a, **k: odoo)
    monkeypatch.setattr(clf.Path, 'home', staticmethod(lambda: tmp_path))
    stats = clf.run_drain(dry_run=True)
    assert stats == {'sent': 0}
    assert len(calls) == 1
    assert calls[0][1] is odoo
    assert calls[0][2].get('dry_run') is True


def test_legacy_upload_uses_real_supplier_key(conn, tmp_path, monkeypatch):
    src = tmp_path / 'ScanSnap'
    src.mkdir()
    (src / 'scan.pdf').write_bytes(b'%PDF x')
    called = []
    monkeypatch.setattr(clf, 'upload_to_api', lambda *a: called.append(a) or
                        {'success': True})
    monkeypatch.setattr(pipeline, 'qr_decode', lambda p: [])
    monkeypatch.setattr(api_config, 'legacy_apis_enabled', lambda *a, **k: True)
    dirs = {'integrated': src / 'INTEGRATED', 'review': src / 'REVIEW',
            'duplicados': tmp_path / 'Duplicados', 'extracted': src / 'EXTRACTED'}
    clf.process_and_move(FakeClassifier(), src, src / 'MATCHED', dirs['review'],
                         dirs['integrated'], upload=True, conn=conn, dirs_extra=dirs)
    assert len(called) == 1
    assert called[0][1] == 'teofilo'


def test_run_drain_passes_scansnap_dirs_for_approvals(monkeypatch, tmp_path):
    # the quiet-tick drain must still see ScanSnap/APPROVED markers: dirs
    # are derived from the standard mount layout, not left as None
    import classifier
    (tmp_path / 'GoogleDrive' / 'ScanSnap').mkdir(parents=True)
    monkeypatch.setattr(classifier.Path, 'home', staticmethod(lambda: tmp_path))
    seen = {}

    def fake_drain(conn, dirs, odoo_cfg, dry_run=False):
        seen['dirs'] = dirs
        return {}
    monkeypatch.setattr(classifier.pipeline, 'drain', fake_drain)
    real_connect = state.connect
    monkeypatch.setattr(state, 'connect',
                        lambda p: real_connect(tmp_path / 'state.db'))
    classifier.run_drain()
    assert seen['dirs'] is not None
    assert seen['dirs']['approved'] == tmp_path / 'GoogleDrive' / 'ScanSnap' / 'APPROVED'


def test_run_started_at_comes_from_the_script_or_from_the_clock():
    now = datetime(2027, 1, 4, 18, 3, 9, tzinfo=timezone.utc)
    assert classifier.run_started_at({'HIO_RUN_STARTED_AT': '2027-01-04T18:00:00Z'}, now) == '2027-01-04T18:00:00Z'
    for bad in ({}, {'HIO_RUN_STARTED_AT': ''}, {'HIO_RUN_STARTED_AT': 'yesterday'},
                {'HIO_RUN_STARTED_AT': '2027-01-04T18:00:00'}):
        assert classifier.run_started_at(bad, now) == '2027-01-04T18:03:09Z'


def test_receiving_is_not_touched_when_off(conn, monkeypatch):
    monkeypatch.setattr(api_config, 'get_receiving', lambda: {'enabled': False})
    for name in ('report', 'collect', 'resolve_links'):
        monkeypatch.setattr(receiving, name, lambda *a, **k: pytest.fail('called'))
    classifier.receiving_report(conn, closing=True)
    classifier.receiving_collect(conn)


def error_lines(caplog):
    """The error lines of the log, none of them with a traceback."""
    assert all(r.exc_info is None and '\n' not in r.getMessage() for r in caplog.records)
    assert 'Traceback' not in caplog.text
    return [r.getMessage() for r in caplog.records if r.levelname == 'ERROR']


@pytest.fixture
def settings(monkeypatch):
    """Sets the `receiving` block of config.json; a new process each time."""
    def use(**block):
        monkeypatch.setattr(api_config, '_load_config', lambda: {'receiving': block})
        monkeypatch.setattr(classifier, '_receiving_warned', False)
    for name in ('report', 'collect', 'resolve_links'):
        monkeypatch.setattr(receiving, name, lambda *a, **k: pytest.fail('called'))
    return use


def test_settings_that_turn_it_off_are_named_once_and_never_quoted(conn, settings, caplog):
    caplog.set_level('DEBUG')
    settings(enabled=True, url='https://odoo.example', api_key='SEGREDO \u00e1', folder='../MAU')
    classifier.receiving_report(conn, closing=False)
    classifier.receiving_report(conn, closing=True)
    classifier.receiving_collect(conn)
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ('WARNING', 'receiving: turned on but not usable (api_key, folder); nothing will be reported')]
    assert 'SEGREDO' not in caplog.text and 'MAU' not in caplog.text


@pytest.mark.parametrize('block', [{}, {'enabled': False, 'folder': '../MAU'}, {'enabled': 'true', 'api_key': 5}])
def test_settings_that_are_not_turned_on_log_nothing(conn, settings, caplog, block):
    caplog.set_level('DEBUG')
    settings(**block)
    classifier.receiving_report(conn, closing=True)
    classifier.receiving_collect(conn)
    assert caplog.records == []


def test_a_report_that_fails_is_logged_and_not_raised(conn, monkeypatch, caplog):
    monkeypatch.setattr(api_config, 'get_receiving', lambda: {'enabled': True})
    def report(*a, **k):
        raise OSError('odoo is down')
    monkeypatch.setattr(receiving, 'report', report)
    classifier.receiving_report(conn, closing=False)                         # Review Focus 1: no exception
    assert error_lines(caplog) == ['receiving: the report failed (OSError: odoo is down)']


def test_a_failure_with_a_text_of_several_lines_takes_one(conn, monkeypatch, caplog):
    monkeypatch.setattr(api_config, 'get_receiving', lambda: {'enabled': True})
    def report(*a, **k):
        raise OSError('odoo\n  is down\n')
    monkeypatch.setattr(receiving, 'report', report)
    classifier.receiving_report(conn, closing=False)
    assert error_lines(caplog) == ['receiving: the report failed (OSError: odoo is down)']


def test_links_that_fail_are_logged_and_not_raised(conn, monkeypatch, caplog, tmp_path):
    monkeypatch.setattr(api_config, 'get_receiving', lambda: {'enabled': True})
    monkeypatch.setattr(receiving, 'collect', lambda *a, **k: {})
    def resolve_links(*a, **k):
        raise OSError('no rclone')
    monkeypatch.setattr(receiving, 'resolve_links', resolve_links)
    classifier.receiving_collect(conn, mount_root=tmp_path)
    assert error_lines(caplog) == ['receiving: looking up the Drive links failed (OSError: no rclone)']


def test_a_collect_that_fails_does_not_stop_the_links(conn, monkeypatch, caplog, tmp_path):
    calls = []
    monkeypatch.setattr(api_config, 'get_receiving', lambda: {'enabled': True})
    def collect(g, root, **k):
        calls.append(('collect', root)); raise OSError('the drive is gone')
    monkeypatch.setattr(receiving, 'collect', collect)
    monkeypatch.setattr(receiving, 'resolve_links', lambda c, g, **k: calls.append(('links',)))
    classifier.receiving_collect(conn, mount_root=tmp_path)
    assert calls == [('collect', tmp_path), ('links',)]
    assert error_lines(caplog) == ['receiving: collecting the photos failed (OSError: the drive is gone)']


def test_each_step_logs_its_result(conn, monkeypatch, caplog, tmp_path):
    monkeypatch.setattr(api_config, 'get_receiving', lambda: {'enabled': True})
    monkeypatch.setattr(receiving, 'report', lambda *a, **k: {'reported': 2, 'refused': 0, 'ok': True})
    monkeypatch.setattr(receiving, 'collect', lambda *a, **k: {'stored': 0, 'waiting': 1, 'failed': 0})
    monkeypatch.setattr(receiving, 'resolve_links', lambda *a, **k: 3)
    caplog.set_level('INFO')
    classifier.receiving_report(conn, closing=True)
    classifier.receiving_collect(conn, mount_root=tmp_path)
    lines = [r.getMessage() for r in caplog.records]
    assert len(lines) == 3 and all(line.startswith('receiving:') for line in lines)
    assert "'reported': 2" in lines[0] and "'waiting': 1" in lines[1] and '3' in lines[2]


def test_settings_that_cannot_be_read_do_not_stop_the_run(conn, monkeypatch, caplog):
    def broken():
        raise AttributeError('receiving is not an object')
    monkeypatch.setattr(api_config, 'get_receiving', broken)
    classifier.receiving_report(conn, closing=True)
    classifier.receiving_collect(conn)
    assert error_lines(caplog) == [
        'receiving: reading the settings failed (AttributeError: receiving is not an object)'] * 2


def _run_process(monkeypatch, tmp_path, *flags):
    """`classifier.py process` on a temporary folder with one scan; the calls
    in the order they happened."""
    source = tmp_path / 'ScanSnap'
    source.mkdir()
    (source / 'scan.pdf').write_bytes(b'%PDF x')
    calls = []
    real_connect = state.connect
    monkeypatch.setattr(state, 'connect',
                        lambda p: real_connect(tmp_path / 'state.db'))
    monkeypatch.setattr(pipeline, 'handle_new_file', lambda *a, **k: calls.append('identify')
                        or {'action': 'REVIEW', 'new_name': 'scan.pdf', 'file_id': None})
    monkeypatch.setattr(pipeline, 'drain', lambda *a, **k: calls.append('drain') or {})
    monkeypatch.setattr(api_config, 'get_receiving', lambda: {'enabled': True})
    monkeypatch.setattr(receiving, 'report', lambda c, g, started, closing, **k:
                        calls.append(('report', closing)))
    monkeypatch.setattr(receiving, 'collect', lambda *a, **k: pytest.fail('called'))
    monkeypatch.setattr(sys, 'argv', ['classifier.py', 'process', str(source), *flags])
    runpy.run_path(classifier.__file__, run_name='__main__')
    return calls


def test_process_with_no_drain_reports_and_does_not_extract(monkeypatch, tmp_path):
    calls = _run_process(monkeypatch, tmp_path, '--upload', '--no-drain')
    assert calls == ['identify', ('report', False)]


def test_process_reports_before_it_extracts(monkeypatch, tmp_path):
    assert _run_process(monkeypatch, tmp_path) == ['identify', ('report', False), 'drain']


def test_a_dry_run_of_process_reports_nothing(monkeypatch, tmp_path):
    assert _run_process(monkeypatch, tmp_path, '--dry-run') == ['identify', 'drain']


def _run_drain(monkeypatch, tmp_path, drain, **kwargs):
    """run_drain with the feature on; the calls in the order they happened."""
    calls = []
    monkeypatch.setattr(classifier.Path, 'home', staticmethod(lambda: tmp_path))
    real_connect = state.connect
    monkeypatch.setattr(state, 'connect',
                        lambda p: real_connect(tmp_path / 'state.db'))
    monkeypatch.setattr(api_config, 'get_receiving', lambda: {'enabled': True})
    monkeypatch.setattr(receiving, 'report', lambda c, g, started, closing, **k:
                        calls.append(('report', closing)))
    monkeypatch.setattr(receiving, 'collect', lambda g, root, **k: calls.append(('collect', root)))
    monkeypatch.setattr(receiving, 'resolve_links', lambda *a, **k: calls.append('links'))
    monkeypatch.setattr(classifier.pipeline, 'drain', lambda *a, **k: drain(calls))
    classifier.run_drain(**kwargs)
    return calls


def test_run_drain_reports_then_extracts_then_collects(monkeypatch, tmp_path):
    calls = _run_drain(monkeypatch, tmp_path, lambda calls: calls.append('drain') or {})
    assert calls == [('report', True), 'drain', ('collect', tmp_path / 'GoogleDrive'), 'links']


def test_a_drain_that_raises_is_not_followed_by_collecting(monkeypatch, tmp_path):
    seen = []
    def broken(calls):
        seen.append(calls)
        raise RuntimeError('drain failed')
    with pytest.raises(RuntimeError):
        _run_drain(monkeypatch, tmp_path, broken)
    assert seen == [[('report', True)]]


def test_a_dry_run_of_drain_does_no_receiving(monkeypatch, tmp_path):
    calls = _run_drain(monkeypatch, tmp_path, lambda calls: calls.append('drain') or {}, dry_run=True)
    assert calls == ['drain']
