# Receção, part 2 of 3: the scan pipeline reports every scan and carries the photos to Drive — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On every run, the scan pipeline tells Odoo about each scan it has seen and moves the photos Odoo is holding into Google Drive, without ever getting in the way of invoice processing.

**Architecture:** One new module, `receiving.py`, with all I/O injectable, like `odoo_send.py`. The ledger (`state.db`) gains two columns that remember what was last reported for each file. `classifier.py` calls the new module at two points of a run, inside a wrapper that swallows and logs any failure. Nothing happens unless `config.json` turns it on.

**Tech stack:** Python 3.12, standard library only (`urllib.request`, `sqlite3`, `zoneinfo`, `hashlib`), `pytest`.

**Spec:** `/home/jolteon/AndroidStudioProjects/hio_employee_pos_app/docs/superpowers/specs/2027-01-01-rececao-design.md`, sections "What the pipeline asks Odoo" and "In the pipeline". Part 1 (the Odoo side of this contract) is `addons-hio` pull request #95; its plan ends with notes for this part.

## Global Constraints

- Work in a new worktree `/home/jolteon/github/holeinone_microservices-receiving`, branch `feature/receiving`, created from `origin/main` of `/home/jolteon/github/holeinone_microservices`. Do not change the main checkout.
- Only files under `invoice_classification/` change, plus copies of the spec and this plan under `docs/superpowers/`.
- No new dependency. HTTP is `urllib.request`.
- Never read, print or commit `config.json`, `drivek.json` or `state.db`. Tests use temporary folders and a temporary ledger, and never touch the network, the Drive mount or `rclone`.
- **Off by default.** Nothing in `receiving.py` runs unless `config.json` has `receiving.enabled: true`, a URL and a key.
- **Never in the way.** Every call from `classifier.py` into `receiving.py` goes through one wrapper that catches every exception and logs it. An invoice run with Odoo unreachable behaves exactly as today.
- The key travels in the header `X-API-Key` only. It is a new key (`receiving.api_key`), not `odoo.api_key`. It is never logged, and neither is a photo.
- The contract with Odoo, as built in part 1 (all JSON; every text value is a string or `null`):

| Call | Sends | Answers |
|---|---|---|
| `POST <url>/hio/receiving/scans` | `{"run_started_at": iso, "closing": bool, "pdfs": [pdf]}`. `pdf`: `md5, supplier_key, id_source, status, file_name, path, seen_at`, optional `drive_url`, and `papers`, always a list, each `{nif, atcud, doc_ref, doc_type, doc_date}`. Times are ISO 8601 with `Z` or an offset. | `200 {"ok": true, "pdfs": n}`. `400 {"error": "pdf <md5>: …"}` when one PDF cannot be read (nothing of the request is stored); `400 {"error": …}` without an md5 for a malformed request; `403` for a wrong key. |
| `GET <url>/hio/receiving/photos/pending` | | `200 {"photos": [{"id", "taken_at", "supplier", "md5", "size"}]}`, oldest first. `taken_at` is UTC ending in `Z`. |
| `GET <url>/hio/receiving/photos/<id>` | | `200`, the JPEG bytes. `404` when Odoo no longer holds it. |
| `POST <url>/hio/receiving/photos/<id>/stored` | `{"md5", "drive_url", "path"}`, all three required | `200 {"ok": true}` (also when repeated). `409` when the md5 is not Odoo's. |

- Spec values: photos go to `Rececao/AAAA/MM/AAAAMMDD_HHMM_Fornecedor_<id>.jpg` at the top of the Drive, outside `ScanSnap/`; the date and time in the name are bar time (`Europe/Lisbon`); only scans from the moment of deployment on are reported.
- Commits: `[ADD] invoice_classification: …`, `[FIX] …`, `[DOCS] …`, ending with the attribution lines the session gives. Do not push and do not open a pull request unless the owner asks. Deploying to the VPS is the owner's.

**Run the tests** from the worktree's `invoice_classification/`:

```bash
/home/jolteon/github/holeinone_microservices/.venv/bin/python -m pytest -q
```

Baseline on `main` today: `2 failed, 87 passed`. The two failures are Task 1.

## Review Focus

1. Odoo unreachable, slow or answering 500 during a run: invoices are processed as today, nothing is marked as reported, the next run sends it again. (Task 4, Task 7)
2. Odoo refuses one PDF by name: that PDF is set aside and not sent again until it changes; the others are reported in the same run, and the closing report still goes. (Task 4)
3. A photo half-written, or not yet uploaded by rclone: it is not confirmed to Odoo; the next run does not write a second file. (Task 5)
4. A supplier label with slashes, `..`, accents, emoji, or empty: a safe file name inside the photo folder, never a path outside it. (Task 5)
5. The first run after deployment on a ledger with thousands of rows reports none of them; a ledger already migrated is not stamped again. (Task 2)

---

### Task 1: A green baseline

**Files:**
- Modify: `invoice_classification/tests/test_pipeline_phase_b.py`
- Create: `docs/superpowers/specs/2027-01-01-rececao-design.md`, `docs/superpowers/plans/2027-01-01-rececao-pipeline.md` (copies)

Two tests have the year written into them (`2026XXXX_`), while `pipeline.handle_new_file` names a file with no date after the current year. They fail since 2027-01-01. The code is right; the tests are not.

- [ ] **Step 1:** Create the worktree (`git fetch origin`, `git worktree add -b feature/receiving /home/jolteon/github/holeinone_microservices-receiving origin/main`), copy the spec and this plan in, commit `[DOCS] receiving: design and plan for the pipeline part`.
- [ ] **Step 2:** Run the tests. Expected: `2 failed, 87 passed`, both in `test_pipeline_phase_b.py` (`test_no_qr_hold_prefills_extracted_date`, `test_no_qr_hold_without_date_keeps_name`).
- [ ] **Step 3:** In those two tests, replace the literal `2026XXXX_` with `f'{datetime.now().year}XXXX_'`. Change nothing else, and no product code.
- [ ] **Step 4:** Run the tests. Expected: `89 passed`.
- [ ] **Step 5:** Commit `[FIX] invoice_classification: two tests had the year 2026 written into them`.

---

### Task 2: The ledger remembers what was reported

**Files:**
- Modify: `invoice_classification/state.py`
- Test: `invoice_classification/tests/test_state.py`

**Interfaces:**
- `state.connect(db_path)` also migrates: when `files` has no column `receiving_sent`, it adds `receiving_sent TEXT` and `receiving_drive_id TEXT` and sets `receiving_sent = 'before'` on every row that exists at that moment. A ledger that already has the column is left alone. `SCHEMA` gets both columns for new ledgers.
- Produces:
  - `receiving_candidates(conn, since) -> list[sqlite3.Row]`: rows of `files` with `duplicate_of IS NULL`, `receiving_sent` not `'before'`, and `created_at >= since` (an ISO string), ordered by `id`.
  - `qr_fields(conn, file_id) -> list[dict]`: the parsed fields of every fiscal QR of the file, in `qr_codes.id` order.
  - `set_receiving_sent(conn, file_id, value)` and `set_receiving_drive_id(conn, file_id, drive_id)`, each committing.

- [ ] **Step 1: Write the failing tests** in `tests/test_state.py`

```python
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
```

  `_old_ledger` removes the two new columns from `SCHEMA` by text: write them there exactly as `receiving_sent TEXT,` and `receiving_drive_id TEXT,`, before `created_at`.

- [ ] **Step 2: Run** `pytest -q tests/test_state.py`. Expected: the three new tests fail (no such column, no attribute).
- [ ] **Step 3: Implement** the migration and the four functions.
- [ ] **Step 4: Run** the whole suite. Expected: all pass.
- [ ] **Step 5: Commit** `[ADD] invoice_classification: the ledger remembers what was reported to Odoo`.

---

### Task 3: Configuration

**Files:**
- Modify: `invoice_classification/api_config.py`, `invoice_classification/config.example.json`
- Test: `invoice_classification/tests/test_api_config.py`

**Interfaces:**
- Produces `api_config.get_receiving(config=None) -> dict` with keys: `enabled` (bool), `url` (str or `None`), `api_key` (str or `None`), `folder` (default `'Rececao'`), `drive_remote` (default `'gdrive:' + folder`), `scans_remote` (the `drive_remote` of `get_odoo`), `timezone` (default `'Europe/Lisbon'`), `link_lookups` (default `3`), `days` (default `14`).
  - `url` falls back to `odoo.webhook_url` when `receiving.url` is absent.
  - `enabled` is true only when `receiving.enabled` is `true` and both `url` and `api_key` are non-empty.
- `config.example.json` gains: `"receiving": {"enabled": false, "api_key": "YOUR_RECEIVING_KEY", "folder": "Rececao"}`.

- [ ] **Step 1: Write the failing tests** in `tests/test_api_config.py`

```python
def test_receiving_is_off_unless_turned_on_with_a_key():
    base = {'odoo': {'webhook_url': 'https://odoo.example', 'api_key': 'OLD', 'drive_remote': 'gdrive:ScanSnap'}}
    assert api_config.get_receiving({})['enabled'] is False
    assert api_config.get_receiving(base)['enabled'] is False
    assert api_config.get_receiving({**base, 'receiving': {'enabled': True}})['enabled'] is False      # no key
    assert api_config.get_receiving({'receiving': {'enabled': True, 'api_key': 'K'}})['enabled'] is False  # no url
    cfg = api_config.get_receiving({**base, 'receiving': {'enabled': True, 'api_key': 'K'}})
    assert cfg == {'enabled': True, 'url': 'https://odoo.example', 'api_key': 'K', 'folder': 'Rececao',
                   'drive_remote': 'gdrive:Rececao', 'scans_remote': 'gdrive:ScanSnap',
                   'timezone': 'Europe/Lisbon', 'link_lookups': 3, 'days': 14}

def test_receiving_settings_can_be_changed():
    cfg = api_config.get_receiving({'receiving': {'enabled': True, 'api_key': 'K', 'url': 'https://o2.example/',
                                                  'folder': 'Fotos', 'link_lookups': 0}})
    assert (cfg['url'], cfg['folder'], cfg['drive_remote'], cfg['link_lookups']) == \
           ('https://o2.example/', 'Fotos', 'gdrive:Fotos', 0)
```

- [ ] **Step 2: Run** `pytest -q tests/test_api_config.py`. Expected: the two fail, no attribute `get_receiving`.
- [ ] **Step 3: Implement** `get_receiving` and update `config.example.json`.
- [ ] **Step 4: Run** the whole suite. Expected: all pass.
- [ ] **Step 5: Commit** `[ADD] invoice_classification: configuration of the receiving part, off by default`.

---

### Task 4: Reporting scans

**Files:**
- Create: `invoice_classification/receiving.py`
- Test: `invoice_classification/tests/test_receiving_report.py`

**Interfaces:**
- Consumes: Task 2's functions, `qr.qr_date(fields)`.
- Produces in `receiving.py`:
  - `default_http(method, url, headers, body=None, timeout=30) -> tuple[int, bytes]`: one request with `urllib.request`. An HTTP error status is returned, not raised. A network failure raises.
  - `pdf_payload(row, qrs, drive_url=None) -> dict`: the `pdf` object of the contract.
    - `file_name` is the name of `current_path`; `path` is what follows `/ScanSnap/` in it, else the file name.
    - `seen_at` is `created_at`.
    - `supplier_key` is `None` when empty or when it is `unknown` with or without a trailing `_nc`, in any case.
    - `papers` has one entry per dict of `qrs`: `nif` from `A`, `atcud` from `H`, `doc_ref` from `G`, `doc_type` from `D`, `doc_date` from `qr.qr_date`. An empty list when there is none.
    - `drive_url` is present only when given.
  - `fingerprint(payload) -> str`: sha1 hex of the payload as JSON with sorted keys.
  - `report(conn, cfg, run_started_at, closing, http=default_http, now=None) -> dict`, returning `{'reported': int, 'refused': int, 'ok': bool}`.
- `report`, exactly:
  1. Candidates are `state.receiving_candidates(conn, since)` with `since` = `now` minus `cfg['days']` days. A row is sent when the fingerprint of its payload differs from `receiving_sent` and from `'refused:' + fingerprint`. The payload carries `drive_url` (the Drive preview URL) when the row has a `receiving_drive_id`.
  2. With nothing to send and `closing` false, no request is made. A closing report is always sent, with an empty list if need be.
  3. On `200`, every row sent gets its fingerprint in `receiving_sent`.
  4. On `400` whose error starts with `pdf <md5>:` naming a row that was sent: that row gets `'refused:' + fingerprint`, an error is logged with its file name and Odoo's reason, and the request is made again without it. This repeats until a request is accepted or nothing is left; a closing report is then still sent empty.
  5. On any other answer, an error is logged with the status, nothing is marked, and `ok` is false.
  - Headers: `X-API-Key: <cfg['api_key']>`, `Content-Type: application/json`. URL: `cfg['url']` without a trailing slash, plus the route.

- [ ] **Step 1: Write the failing tests** in `tests/test_receiving_report.py`. Helpers to write in the file: `CFG` (an enabled config with `url` `'https://odoo.example/'`, `api_key` `'K'`, `days` 14); `FakeOdoo`, a callable `(method, url, headers, body)` that records each call as `(method, url, headers, json.loads(body))` and answers from a list of `(status, dict)` given to it, repeating the last; `scan(conn, md5, **fields)` inserting a file; `NOW = datetime(2027, 1, 4, 18, 5, tzinfo=timezone.utc)`; `RUN = '2027-01-04T18:03:00Z'`.

```python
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

def test_any_other_answer_marks_nothing(conn):                        # Review Focus 1
    fid = scan(conn, 'a' * 32)
    for answer in ((403, {'error': 'forbidden'}), (500, {}), (400, {'error': 'the body must be a JSON object'})):
        odoo = FakeOdoo([answer])
        assert receiving.report(conn, CFG, RUN, True, http=odoo, now=NOW)['ok'] is False
        assert len(odoo.calls) == 1
    assert conn.execute("SELECT receiving_sent FROM files WHERE id=?", (fid,)).fetchone()[0] is None

def test_a_network_failure_leaves_the_ledger_alone(conn):             # Review Focus 1
    fid = scan(conn, 'a' * 32)
    def down(*a): raise OSError('no route to host')
    with pytest.raises(OSError):
        receiving.report(conn, CFG, RUN, True, http=down, now=NOW)
    assert conn.execute("SELECT receiving_sent FROM files WHERE id=?", (fid,)).fetchone()[0] is None

def test_the_key_is_never_logged(conn, caplog):
    scan(conn, 'a' * 32)
    cfg = {**CFG, 'api_key': 'SEGREDO-123'}
    with caplog.at_level('DEBUG'):
        receiving.report(conn, cfg, RUN, True, http=FakeOdoo([(403, {'error': 'forbidden'})]), now=NOW)
    assert 'SEGREDO-123' not in caplog.text
```

- [ ] **Step 2: Run** `pytest -q tests/test_receiving_report.py`. Expected: all fail, no module `receiving`.
- [ ] **Step 3: Implement** the four functions.
- [ ] **Step 4: Run** the whole suite. Expected: all pass.
- [ ] **Step 5: Commit** `[ADD] invoice_classification: report every scan to Odoo's receiving`.

---

### Task 5: Collecting the photos

**Files:**
- Modify: `invoice_classification/receiving.py`
- Test: `invoice_classification/tests/test_receiving_collect.py`

**Interfaces:**
- Consumes: `default_http`, `odoo_send.drive_preview_url(drive_id)`.
- Produces:
  - `photo_name(photo, tz) -> tuple[str, str, str]`: `(year, month, file_name)` for a pending photo, from `taken_at` moved to the timezone `tz`: `AAAAMMDD_HHMM_<Supplier>_<id>.jpg`. `<Supplier>` is the label with accents removed, every run of characters other than ASCII letters and digits turned into one `_`, trimmed of `_`, cut to 40 characters; `Sem_fornecedor` when nothing is left.
  - `collect(cfg, mount_root, http=default_http, resolver=None) -> dict`, returning `{'stored': int, 'waiting': int, 'failed': int}`. `resolver(remote_path) -> str | None` defaults to `odoo_send.resolve_drive_id`.
- `collect`, for each pending photo, in the order given:
  1. The file is `<mount_root>/<folder>/<year>/<month>/<file_name>`.
  2. If it is there already and its md5 equals the photo's, it is not downloaded again. Otherwise the photo is fetched; a status other than `200`, or bytes whose md5 is not the one listed, counts as `failed` and nothing is written. The bytes are written to a temporary name beside it and moved into place.
  3. The md5 sent to Odoo is computed from the bytes read back from the file.
  4. `resolver('<drive_remote>/<year>/<month>/<file_name>')`. `None`: counted as `waiting`, nothing sent; the next run finds the file in place.
  5. `POST …/photos/<id>/stored` with that md5, the preview URL and the path `<folder>/<year>/<month>/<file_name>`. `200` counts as `stored`; anything else as `failed`, with an error logged that names the photo's id and the status, never its content.
- A pending list that cannot be fetched (status not `200`) logs an error and returns zeros.

- [ ] **Step 1: Write the failing tests** in `tests/test_receiving_collect.py`. Helpers: `JPEG = b'\xff\xd8\xff\xe0' + b'0' * 100`; `MD5 = hashlib.md5(JPEG).hexdigest()`; `PHOTO = {'id': 7, 'taken_at': '2027-01-04T10:32:00Z', 'supplier': 'Teófilo', 'md5': MD5, 'size': 104}`; `FakeOdoo(photos, bytes_by_id, stored_status=None, pending_status=200)` answering the three routes, recording in `.stored` the body of each accepted `stored` call by photo id and in `.downloads` how many photos were fetched; `stored_status` maps a photo id to the status to answer instead of `200`; `CFG` as before plus `folder` `'Rececao'`, `drive_remote` `'gdrive:Rececao'`, `timezone` `'Europe/Lisbon'`.

```python
def test_file_names():                                               # Review Focus 4
    tz = ZoneInfo('Europe/Lisbon')
    name = lambda **over: receiving.photo_name({**PHOTO, **over}, tz)
    assert name() == ('2027', '01', '20270104_1032_Teofilo_7.jpg')
    assert name(taken_at='2027-07-04T23:30:00Z') == ('2027', '07', '20270705_0030_Teofilo_7.jpg')   # bar time
    assert name(supplier='../../etc/passwd')[2] == '20270104_1032_etc_passwd_7.jpg'
    assert name(supplier='Garrafeira Soares, Lda. 🍷')[2] == '20270104_1032_Garrafeira_Soares_Lda_7.jpg'
    assert name(supplier='///')[2] == '20270104_1032_Sem_fornecedor_7.jpg'
    assert name(supplier='x' * 90)[2] == '20270104_1032_' + 'x' * 40 + '_7.jpg'

def test_a_photo_is_stored_and_confirmed(tmp_path):
    odoo = FakeOdoo([PHOTO], {7: JPEG})
    seen = []
    stats = receiving.collect(CFG, tmp_path, http=odoo, resolver=lambda remote: seen.append(remote) or 'DRV')
    assert stats == {'stored': 1, 'waiting': 0, 'failed': 0}
    file = tmp_path / 'Rececao' / '2027' / '01' / '20270104_1032_Teofilo_7.jpg'
    assert file.read_bytes() == JPEG
    assert seen == ['gdrive:Rececao/2027/01/20270104_1032_Teofilo_7.jpg']
    assert odoo.stored[7] == {'md5': MD5, 'drive_url': 'https://drive.google.com/file/d/DRV/preview',
                              'path': 'Rececao/2027/01/20270104_1032_Teofilo_7.jpg'}
    assert [p.name for p in file.parent.iterdir()] == [file.name]          # no temporary file left

def test_not_yet_in_drive_waits_and_is_not_written_twice(tmp_path):   # Review Focus 3
    odoo = FakeOdoo([PHOTO], {7: JPEG})
    assert receiving.collect(CFG, tmp_path, http=odoo, resolver=lambda r: None) == \
           {'stored': 0, 'waiting': 1, 'failed': 0}
    assert odoo.stored == {}
    downloads = odoo.downloads
    assert receiving.collect(CFG, tmp_path, http=odoo, resolver=lambda r: 'DRV')['stored'] == 1
    assert odoo.downloads == downloads                                # the file was there: no second download

def test_bytes_that_are_not_the_listed_photo_are_not_written(tmp_path):   # Review Focus 3
    odoo = FakeOdoo([PHOTO], {7: JPEG[:50]})
    assert receiving.collect(CFG, tmp_path, http=odoo, resolver=lambda r: 'DRV') == \
           {'stored': 0, 'waiting': 0, 'failed': 1}
    assert not (tmp_path / 'Rececao').exists() or not list((tmp_path / 'Rececao').rglob('*.jpg'))
    assert odoo.stored == {}

def test_a_damaged_file_in_place_is_replaced(tmp_path):
    file = tmp_path / 'Rececao' / '2027' / '01' / '20270104_1032_Teofilo_7.jpg'
    file.parent.mkdir(parents=True); file.write_bytes(JPEG[:10])
    odoo = FakeOdoo([PHOTO], {7: JPEG})
    assert receiving.collect(CFG, tmp_path, http=odoo, resolver=lambda r: 'DRV')['stored'] == 1
    assert file.read_bytes() == JPEG

def test_refusals_from_odoo_are_counted_and_the_next_photo_still_goes(tmp_path, caplog):
    other = {**PHOTO, 'id': 8}
    odoo = FakeOdoo([PHOTO, other], {7: JPEG, 8: JPEG}, stored_status={7: 409})
    assert receiving.collect(CFG, tmp_path, http=odoo, resolver=lambda r: 'DRV') == \
           {'stored': 1, 'waiting': 0, 'failed': 1}
    assert 8 in odoo.stored and 'photo 7' in caplog.text

def test_no_list_no_work(tmp_path):
    odoo = FakeOdoo([], {}, pending_status=403)
    assert receiving.collect(CFG, tmp_path, http=odoo, resolver=lambda r: 'DRV') == \
           {'stored': 0, 'waiting': 0, 'failed': 0}
    assert not (tmp_path / 'Rececao').exists()
```

- [ ] **Step 2: Run** `pytest -q tests/test_receiving_collect.py`. Expected: all fail, no attribute `photo_name`.
- [ ] **Step 3: Implement** `photo_name` and `collect`.
- [ ] **Step 4: Run** the whole suite. Expected: all pass.
- [ ] **Step 5: Commit** `[ADD] invoice_classification: carry the receiving photos from Odoo to Drive`.

---

### Task 6: Drive links for the scans Odoo cannot link by itself

**Files:**
- Modify: `invoice_classification/receiving.py`, `invoice_classification/odoo_send.py`
- Test: `invoice_classification/tests/test_receiving_links.py`, `invoice_classification/tests/test_odoo_send.py`

Odoo gets a Drive link for a validated invoice through the invoice webhook. Scans that are held, parked or unrecognised never get one, and those are the ones a person pairs by hand.

**Interfaces:**
- `odoo_send.resolve_drive_id(remote_path, run=None, timeout=30)`: the new `timeout` replaces the fixed 30 seconds of each `rclone` call. Existing callers are unchanged.
- Produces `receiving.resolve_links(conn, cfg, resolver=None, now=None) -> int`: for at most `cfg['link_lookups']` rows, newest first, among `state.receiving_candidates` (same `since` as `report`) whose `receiving_drive_id` is empty, whose `status` is not `'sent'` and whose `current_path` contains `/ScanSnap/`, it calls `resolver('<scans_remote>/<path after /ScanSnap/>')` and stores a found id with `state.set_receiving_drive_id`. Returns how many were found. The default resolver is `resolve_drive_id` with `timeout=10`.
- The next `report` then sends those rows again with their `drive_url`, by Task 4's rule.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_receiving_links.py
def test_links_are_looked_up_for_a_few_unsent_scans_newest_first(conn):
    ids = [scan(conn, c * 32, status=s, current_path=f'/mnt/GoogleDrive/ScanSnap/REVIEW/{c}.pdf')
           for c, s in (('a', 'review_folder'), ('b', 'sent'), ('c', 'needs_review'), ('d', 'nao_fatura'))]
    asked = []
    found = receiving.resolve_links(conn, {**CFG, 'link_lookups': 2, 'scans_remote': 'gdrive:ScanSnap'},
                                    resolver=lambda remote: asked.append(remote) or 'DRV', now=NOW)
    assert found == 2
    assert asked == ['gdrive:ScanSnap/REVIEW/d.pdf', 'gdrive:ScanSnap/REVIEW/c.pdf']
    assert [r['receiving_drive_id'] for r in conn.execute("SELECT * FROM files ORDER BY id")] == \
           [None, None, 'DRV', 'DRV']

def test_a_link_found_is_reported_with_the_scan(conn):
    fid = scan(conn, 'a' * 32, status='review_folder', current_path='/mnt/GoogleDrive/ScanSnap/REVIEW/a.pdf')
    odoo = FakeOdoo([(200, {'ok': True, 'pdfs': 1})])
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert 'drive_url' not in odoo.calls[0][3]['pdfs'][0]
    receiving.resolve_links(conn, {**CFG, 'link_lookups': 3, 'scans_remote': 'gdrive:ScanSnap'},
                            resolver=lambda r: 'DRV', now=NOW)
    receiving.report(conn, CFG, RUN, False, http=odoo, now=NOW)
    assert odoo.calls[1][3]['pdfs'][0]['drive_url'] == 'https://drive.google.com/file/d/DRV/preview'

def test_files_outside_scansnap_and_zero_lookups_ask_nothing(conn):
    boom = lambda remote: (_ for _ in ()).throw(AssertionError(remote))
    cfg = {**CFG, 'scans_remote': 'gdrive:ScanSnap'}
    scan(conn, 'a' * 32, status='review_folder', current_path='/elsewhere/a.pdf')
    assert receiving.resolve_links(conn, {**cfg, 'link_lookups': 3}, resolver=boom, now=NOW) == 0
    scan(conn, 'b' * 32, status='review_folder', current_path='/mnt/GoogleDrive/ScanSnap/REVIEW/b.pdf')
    assert receiving.resolve_links(conn, {**cfg, 'link_lookups': 0}, resolver=boom, now=NOW) == 0

# tests/test_odoo_send.py
def test_resolve_drive_id_passes_its_timeout():
    seen = []
    def run(cmd, **kw):
        seen.append(kw['timeout'])
        return type('P', (), {'returncode': 0, 'stdout': 'ID\n'})()
    assert odoo_send.resolve_drive_id('gdrive:x', run=run, timeout=10) == 'ID'
    assert odoo_send.resolve_drive_id('gdrive:x', run=run) == 'ID'
    assert seen == [10, 30]
```

  `scan`, `FakeOdoo`, `CFG`, `NOW`, `RUN` are the helpers of Task 4's test file; move them to `tests/receiving_helpers.py` and import them in both.

- [ ] **Step 2: Run** the two files. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the whole suite. Expected: all pass.
- [ ] **Step 5: Commit** `[ADD] invoice_classification: Drive links for the scans Odoo cannot link by itself`.

---

### Task 7: Wiring it into a run

**Files:**
- Modify: `invoice_classification/classifier.py`, `invoice_classification/deploy.sh`
- Test: `invoice_classification/tests/test_classifier_wiring.py`, `invoice_classification/tests/test_deploy_script.py` (new)

A run is one firing of the timer: `process_invoices.sh` calls `classifier.py process <folder>` for each folder that has new PDFs, then `classifier.py drain`. Today `process` also extracts what it has just identified, so a long extraction in the first folder delays everything after it. Scans must be reported right after identification.

**Interfaces:**
- Consumes: `receiving.report`, `receiving.collect`, `receiving.resolve_links`, `api_config.get_receiving`.
- Produces in `classifier.py`:
  - `run_started_at(environ=os.environ, now=None) -> str`: the value of `HIO_RUN_STARTED_AT` when it is an ISO 8601 time with a timezone; otherwise the current UTC time as `YYYY-MM-DDTHH:MM:SSZ`.
  - `receiving_step(conn, closing, mount_root=None) -> None`: does nothing unless `get_receiving()['enabled']`. Otherwise `report(conn, cfg, run_started_at(), closing)`; and, when `closing`, then `collect(cfg, mount_root)` and `resolve_links(conn, cfg)`. Each of the three is called inside its own `try`: an exception is logged with `logger.exception('receiving: … failed')` and the next one still runs. `mount_root` defaults to `Path.home() / 'GoogleDrive'`.
  - The `process` command accepts `--no-drain`. It calls `receiving_step(conn, closing=False)` after the folder's PDFs are identified and before any extraction, and with `--no-drain` it does not extract.
  - `run_drain` calls `receiving_step(conn, closing=True)` before `pipeline.drain`.
- `deploy.sh`, in the `process_invoices.sh` it generates: `export HIO_RUN_STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"` right after `set -e`, and `--no-drain` on the `classifier.py process` line. The final `classifier.py drain` line is unchanged: it now does the extraction for every folder.

- [ ] **Step 1: Write the failing tests.** In `tests/test_classifier_wiring.py`, following the patterns already in that file (read it first):

```python
def test_run_started_at_comes_from_the_script_or_from_the_clock():
    now = datetime(2027, 1, 4, 18, 3, 9, tzinfo=timezone.utc)
    assert classifier.run_started_at({'HIO_RUN_STARTED_AT': '2027-01-04T18:00:00Z'}, now) == '2027-01-04T18:00:00Z'
    for bad in ({}, {'HIO_RUN_STARTED_AT': ''}, {'HIO_RUN_STARTED_AT': 'yesterday'},
                {'HIO_RUN_STARTED_AT': '2027-01-04T18:00:00'}):
        assert classifier.run_started_at(bad, now) == '2027-01-04T18:03:09Z'

def test_receiving_is_not_touched_when_off(conn, monkeypatch):
    monkeypatch.setattr(api_config, 'get_receiving', lambda: {'enabled': False})
    monkeypatch.setattr(receiving, 'report', lambda *a, **k: pytest.fail('called'))
    classifier.receiving_step(conn, closing=True)

def test_the_three_steps_run_in_order_and_one_failing_does_not_stop_the_others(conn, monkeypatch, caplog, tmp_path):
    cfg = {'enabled': True}
    calls = []
    monkeypatch.setattr(api_config, 'get_receiving', lambda: cfg)
    def report(c, g, started, closing, **k):
        calls.append(('report', closing)); raise OSError('odoo is down')
    monkeypatch.setattr(receiving, 'report', report)
    monkeypatch.setattr(receiving, 'collect', lambda g, root, **k: calls.append(('collect', root)))
    monkeypatch.setattr(receiving, 'resolve_links', lambda c, g, **k: calls.append(('links',)))
    classifier.receiving_step(conn, closing=True, mount_root=tmp_path)          # Review Focus 1: no exception
    assert calls == [('report', True), ('collect', tmp_path), ('links',)]
    assert 'receiving' in caplog.text and 'odoo is down' in caplog.text
    calls.clear()
    classifier.receiving_step(conn, closing=False, mount_root=tmp_path)
    assert calls == [('report', False)]                                      # photos and links only at the end
```

  And two more in the same file, written against the `process` and `drain` entry points the way its existing tests drive them: with `--no-drain`, `process` calls `receiving_step(…, closing=False)` and never `pipeline.drain`; `run_drain` calls `receiving_step(…, closing=True)` before `pipeline.drain` (record the order of the two calls).

  In `tests/test_deploy_script.py`:

```python
def test_the_generated_run_script_marks_the_start_and_identifies_before_extracting():
    text = (Path(__file__).parent.parent / 'deploy.sh').read_text()
    script = text.split("<<'SCRIPTEOF'", 1)[1].split('SCRIPTEOF', 1)[0]
    assert 'export HIO_RUN_STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"' in script
    assert script.index('HIO_RUN_STARTED_AT') < script.index('classifier.py process')
    assert 'classifier.py process "$SOURCE_DIR" --upload --no-drain' in script
    assert 'python classifier.py drain' in script
```

- [ ] **Step 2: Run** the two files. Expected: the new tests fail.
- [ ] **Step 3: Implement.** Then `bash -n deploy.sh` must exit 0.
- [ ] **Step 4: Run** the whole suite. Expected: all pass.
- [ ] **Step 5: Commit** `[ADD] invoice_classification: a run reports its scans before extracting, and collects the photos at its end`.

---

### Task 8: Against the real Odoo module, and the README

**Files:**
- Create: `invoice_classification/tests/test_receiving_live.py`
- Modify: `invoice_classification/README.md`

**Interfaces:**
- `tests/test_receiving_live.py` is skipped unless the environment has `HIO_RECEIVING_LIVE_URL` and `HIO_RECEIVING_LIVE_KEY`. With them it talks to a real Odoo with `hio_receiving` installed, using `receiving.default_http`, a temporary ledger and a temporary folder as the Drive mount, and a resolver that answers `'DRVTEST'`:
  1. a wrong key gets `ok` false from `report` and zeros from `collect`;
  2. a scan inserted in the ledger is reported (`reported == 1`), and a second `report` sends nothing new;
  3. a closing report with nothing to send is accepted;
  4. `collect` returns without error and with `failed == 0`. When Odoo holds a photo at that moment (the controller registers one before running this), `stored` is 1, the file is in the temporary folder, and a second `collect` finds nothing pending.

- [ ] **Step 1: Write `tests/test_receiving_live.py`** as above.
- [ ] **Step 2: Run the whole suite** without the two variables. Expected: all pass, 1 skipped file.
- [ ] **Step 3: Run it against Odoo.** Start the Odoo of part 1 from `/home/jolteon/odoo19`, on its test database, and leave it running for this step only:

```bash
./venv/bin/python odoo/odoo-bin -c odoo.conf \
  --addons-path=/home/jolteon/odoo19/odoo/addons,/home/jolteon/odoo19/enterprise,/home/jolteon/odoo19/addons-hio-receiving \
  -d hio_receiving_test -p 8096 --max-cron-threads=0
```

  Before starting it, set the key and register one photographed document with `odoo shell` on that database (`ir.config_parameter` `hio_receiving.pipeline_key` = a throwaway value; `app_register` as the tests of part 1 do), and commit. Then run `HIO_RECEIVING_LIVE_URL=http://127.0.0.1:8096 HIO_RECEIVING_LIVE_KEY=<that value> pytest -q tests/test_receiving_live.py`. Expected: all pass, `stored == 1`. Stop the server you started (that process only) and remove the key parameter.
- [ ] **Step 4: README.** A section **Receção: scans reported to Odoo, photos carried to Drive**, for whoever deploys and watches it:
  - what it does, in four lines, and that it is off unless configured;
  - the `receiving` block of `config.json`, each setting in a line, and that the key is a new one set in Odoo as `hio_receiving.pipeline_key`;
  - deploying: `git pull`, `deploy.sh` (which regenerates `process_invoices.sh`), then add the `receiving` block to the existing `config.json` by hand, since `deploy.sh` keeps that file;
  - the folder `Rececao/` appears at the top of the Drive on the first photo;
  - what a run logs and how to read it (`journalctl -t invoice-classifier`): a report line with counts, a collect line with counts, and the error lines (`403`: the key; a refused PDF named with Odoo's reason; Odoo unreachable);
  - that a failure here never stops invoices;
  - the change in the run order: folders are identified first, extraction comes at the end.
  Also list `receiving.py` under Project Structure.
- [ ] **Step 5: Commit** `[ADD] invoice_classification: a live check against Odoo's receiving, and the README`.
- [ ] **Step 6: Report** to the owner: the test result line, the result of the live run, what was not run (nothing on the VPS, nothing against the real Drive or `rclone`), and the steps to deploy.

## What this plan leaves

- **Not deployed.** The VPS is the owner's: pull, `deploy.sh`, the `receiving` block in `config.json`, the key in Odoo.
- **Not run against the real Drive.** Whether `rclone` resolves the id of a file just written under `Rececao/` within one or two runs is only known on the VPS.
- **Part 3, the phone app**, is next.

## Changed while building

Decided by the controller during the build, each on a reviewer's or implementer's finding. Where
they differ from the task text above, these are what was built. The design document's section
"In the pipeline" was rewritten to match.

- **Tests cannot reach real data.** `tests/conftest.py` lets the ledger be opened only inside
  pytest's temporary folder and never reads settings from a real file. An existing test opened the
  ledger next to the code, which the new migration would have changed.
- **Task 4.** `default_http` does not follow redirects. A scan counts as reported only on status
  200 with `ok` true and the number of PDFs sent. Reports go in requests of at most 200 PDFs, wait
  at most 10 seconds, and stop after 20 refusals.
- **Task 5.** A photo is confirmed only when Drive's own md5 for the file equals the photo's
  (`odoo_send.resolve_drive_file`, one `rclone lsf --hash MD5 --format ih` call); the resolver
  answers `(drive_id, md5)`. Nothing is fetched or written unless the Drive is a mount point and
  holds `ScanSnap/`. The photo's id is taken as an integer. Collection has a time budget
  (`collect_seconds`, 60).
- **Task 6.** The link lookups rotate from run to run. A count below zero is zero.
- **Task 7.** Two wrappers, not one: `receiving_report` (before extraction) and
  `receiving_collect` (after it: photos, then links). A dry run calls neither. A failing step logs
  one line with the error's type and text, no traceback.
- **Settings.** `url` and `api_key` must be visible ASCII; `folder` a plain name; a number of the
  wrong type falls back to its default; a `receiving.url` that is present but unusable turns the
  feature off. One warning names the settings at fault, never a value.
- **Task 8.** The live test runs only against a loopback address and cannot print its key. Its
  resolver answers the md5 of the file `collect` wrote.

Not built, noted for the owner: reporting duplicates with their status; a time budget for
extraction; removing the stale checked-in `process_invoices.sh`.
