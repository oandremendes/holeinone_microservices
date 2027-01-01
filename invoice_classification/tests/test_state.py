import sqlite3

import pytest

import state


def test_insert_and_md5_lookup(conn):
    fid = state.insert_file(conn, md5='abc', original_name='x.pdf',
                            current_path='/tmp/x.pdf')
    row = state.find_by_md5(conn, 'abc')
    assert row['id'] == fid and row['status'] == 'queued'
    assert state.find_by_md5(conn, 'zzz') is None


def test_identity_lookup_prefers_atcud_and_skips_duplicates(conn):
    a = state.insert_file(conn, md5='1', original_name='a.pdf', current_path='/a',
                          nif='504350900', atcud='JFZ4-011485', doc_ref='FT FT100/011485')
    assert state.find_by_identity(conn, '504350900', atcud='JFZ4-011485')['id'] == a
    assert state.find_by_identity(conn, '504350900', doc_ref='FT FT100/011485')['id'] == a
    assert state.find_by_identity(conn, '504350900', atcud='OTHER') is None
    b = state.insert_file(conn, md5='2', original_name='b.pdf', current_path='/b',
                          nif='504350900', atcud='X-1')
    state.mark_duplicate(conn, b, a)
    assert state.find_by_identity(conn, '504350900', atcud='X-1') is None


def test_queue_retry_cap_and_permanent(conn):
    fid = state.insert_file(conn, md5='q', original_name='q.pdf', current_path='/q')
    assert [r['id'] for r in state.pending(conn)] == [fid]
    for i in range(4):
        state.record_error(conn, fid, f'boom {i}')
        assert conn.execute("SELECT status FROM files WHERE id=?", (fid,)).fetchone()[0] == 'retry'
    state.record_error(conn, fid, 'boom 5')  # attempt 5 == cap
    assert conn.execute("SELECT status FROM files WHERE id=?", (fid,)).fetchone()[0] == 'failed'
    assert state.pending(conn) == []
    p = state.insert_file(conn, md5='p', original_name='p.pdf', current_path='/p')
    state.record_error(conn, p, 'refusal', permanent=True)
    assert conn.execute("SELECT status FROM files WHERE id=?", (p,)).fetchone()[0] == 'failed'


def test_supersede_and_sent(conn):
    old = state.insert_file(conn, md5='o', original_name='o.pdf', current_path='/o')
    state.record_error(conn, old, 'x', permanent=True)
    new = state.insert_file(conn, md5='n', original_name='n.pdf', current_path='/n')
    state.supersede(conn, old, new)
    row = conn.execute("SELECT status, superseded_by FROM files WHERE id=?", (old,)).fetchone()
    assert row['status'] == 'superseded' and row['superseded_by'] == new
    state.save_extraction(conn, new, 'claude-opus-5', '{}', '{"status":"ok"}')
    state.mark_sent(conn, new, '{"id": 7}')
    assert conn.execute("SELECT status FROM files WHERE id=?", (new,)).fetchone()[0] == 'sent'


def test_suppliers_seed_and_register(conn):
    state.seed_suppliers(conn, {'novadis': ('504350900', 'Novadis')})
    assert state.supplier_for_nif(conn, '504350900')['supplier_key'] == 'novadis'
    assert state.supplier_for_nif(conn, '999999999') is None
    state.register_supplier(conn, '999999999', 'nif999999999', 'NIF 999999999')
    row = state.supplier_for_nif(conn, '999999999')
    assert row['auto_registered'] == 1
    state.seed_suppliers(conn, {'other': ('504350900', 'X')})  # no clobber
    assert state.supplier_for_nif(conn, '504350900')['supplier_key'] == 'novadis'


def _old_ledger(path):
    """A ledger as it is in production today: no receiving columns, two rows."""
    import sqlite3
    c = sqlite3.connect(path)
    c.executescript(state.SCHEMA.replace('receiving_sent TEXT,', '').replace('receiving_drive_id TEXT,', ''))
    for md5 in ('a' * 32, 'b' * 32):
        c.execute("INSERT INTO files (md5, original_name, current_path, created_at)"
                  " VALUES (?, 'x.pdf', '/x.pdf', '2026-12-01T10:00:00+00:00')", (md5,))
    c.commit(); c.close()


def test_migration_marks_what_was_already_there(tmp_path):          # Review Focus 5
    _old_ledger(tmp_path / 's.db')
    conn = state.connect(tmp_path / 's.db')
    assert [r['receiving_sent'] for r in conn.execute("SELECT * FROM files")] == ['before', 'before']
    fid = state.insert_file(conn, md5='c' * 32, original_name='n.pdf', current_path='/n.pdf')
    assert [r['id'] for r in state.receiving_candidates(conn, '2000-01-01')] == [fid]
    conn.close()
    conn = state.connect(tmp_path / 's.db')                          # a second start changes nothing
    assert [r['id'] for r in state.receiving_candidates(conn, '2000-01-01')] == [fid]
    conn.close()


def test_migration_is_all_or_nothing(tmp_path, monkeypatch):
    # columns without the mark would send Odoo the whole history
    _old_ledger(tmp_path / 's.db')
    opened = []
    real_connect = sqlite3.connect

    def refusing_the_mark(path):
        conn = real_connect(path)
        conn.set_authorizer(lambda action, table, *rest: sqlite3.SQLITE_DENY
                            if (action, table) == (sqlite3.SQLITE_UPDATE, 'files') else sqlite3.SQLITE_OK)
        opened.append(conn)
        return conn
    with monkeypatch.context() as broken:
        broken.setattr(sqlite3, 'connect', refusing_the_mark)
        with pytest.raises(sqlite3.DatabaseError, match='not authorized|prohibited'):
            state.connect(tmp_path / 's.db')
    opened[0].close()

    conn = real_connect(tmp_path / 's.db')
    columns = {r[1] for r in conn.execute('PRAGMA table_info(files)')}
    conn.close()
    assert 'md5' in columns and not columns & {'receiving_sent', 'receiving_drive_id'}

    conn = state.connect(tmp_path / 's.db')
    assert [(r['receiving_sent'], r['receiving_drive_id']) for r in conn.execute("SELECT * FROM files")] == \
           [('before', None)] * 2
    conn.close()


def test_candidates_leave_out_duplicates_and_old_rows(conn):
    a = state.insert_file(conn, md5='a' * 32, original_name='a.pdf', current_path='/a.pdf')
    b = state.insert_file(conn, md5='b' * 32, original_name='b.pdf', current_path='/b.pdf')
    state.mark_duplicate(conn, b, a)
    conn.execute("UPDATE files SET created_at='2026-01-01T00:00:00+00:00' WHERE id=?", (a,)); conn.commit()
    assert state.receiving_candidates(conn, '2026-06-01') == []
    assert [r['id'] for r in state.receiving_candidates(conn, '2025-01-01')] == [a]


def test_qr_fields_come_in_order_and_marks_are_kept(conn):
    fid = state.insert_file(conn, md5='a' * 32, original_name='a.pdf', current_path='/a.pdf')
    state.add_qr(conn, fid, 1, 'A:1*G:FT 1', {'A': '1', 'G': 'FT 1'}, True)
    state.add_qr(conn, fid, 2, 'A:1*G:NC 2', {'A': '1', 'G': 'NC 2'}, False)
    assert [q['G'] for q in state.qr_fields(conn, fid)] == ['FT 1', 'NC 2']
    state.set_receiving_sent(conn, fid, 'abc'); state.set_receiving_drive_id(conn, fid, 'DRV')
    row = conn.execute("SELECT receiving_sent, receiving_drive_id FROM files WHERE id=?", (fid,)).fetchone()
    assert tuple(row) == ('abc', 'DRV')
