# Receção: a photo of every document that arrives, checked against the scans — Design

**Date:** 2027-01-01
**Status:** Approved by the owner on 2027-01-01. Nothing is built.

## Intent

Every invoice that arrives with a delivery is scanned on the ScanSnap. The
scan goes to Google Drive, a pipeline on a VPS reads it and sends it to
Odoo. Sometimes the scanner fails without saying so: the paper was fed, no
file ever reaches Drive, and nobody knows until the invoice is missed weeks
later.

So there will be a second, independent record. When a delivery arrives, the
employee photographs each document with the shared phone. Every photo must
be answered by a scan of a document from the same supplier on the same day.
A photo that is still unanswered when the shift messages go out means a
scan was lost, and the admin is told by SMS while the paper is still at hand.

This is phase 1. Phase 2 will match the delivery to an open purchase order;
it is not designed here.

## Goals

- An employee registers a received document in a few seconds: one photo,
  and the supplier is read from the fiscal QR code on it.
- Without a readable QR code the employee still finishes: by reading the
  code up close, or by picking the supplier from a list.
- Every scan the pipeline sees counts as a scan, whatever the document:
  invoice, credit note, delivery note, receipt, and scans held for review.
- With each of the two shift messages (30 minutes after a shift starts:
  10:30 and 18:30 with today's settings) the admin gets one SMS listing the
  documents photographed but not scanned. No SMS when nothing is missing.
- The employee sees on the phone, during the day, which of today's
  documents have been scanned, and can scan again before anyone is told.
- Photos are kept in Google Drive. Odoo keeps a link, like it does for the
  scans.

## Non-goals

- Matching to a purchase order, or changing stock. Phase 2.
- The reverse check: a scan that has no photo.
- Working without a connection. There is always wifi where deliveries are
  received; a failed send is handled, a queue of unsent entries is not built.
- The photo as an archive copy. It shows which document is missing; the
  scan is the copy that is kept. One photo per document, not every page.
- Documents that never come with a delivery (invoices by email or post).
- Deleting photos from Drive.
- Correcting or deleting an entry from the phone. An entry made by mistake
  is resolved in Odoo.
- Fixing `/webhook/claude/invoice`, which today accepts requests without
  checking a key and writes the whole request, key included, to Odoo's log.
  It should be fixed, separately.

## Anti-goals

- **A silent loss anywhere in this chain.** This exists because something
  fails silently. The app says "saved" only after Odoo confirmed. Odoo lets
  go of a photo only after the pipeline proved, by checksum, that the same
  bytes are in Drive. A pipeline that stopped calling is itself reported.
- **False alarms.** An SMS that is wrong twice is ignored the third time.
  A scan held for review and a delivery note are scans. A paper scanned at
  17:58 is not missing because the pipeline had not run yet.
- **Photos piling up in Odoo.** The owner takes zip dumps of the database to
  test with. A photo waits in Odoo for minutes, in a place that is emptied
  for good when it leaves.
- **Getting in the way of the invoice pipeline.** Reporting scans and
  collecting photos must never stop, delay or fail an invoice run.
- **Secrets or leftovers on shared phones.** No Google key on a phone, no
  photo left in the gallery or in the app's storage.

## Decisions taken by the owner

Asked on 2027-01-01:

| Question | Chosen | The alternative |
|---|---|---|
| Where photos are kept | Google Drive, with a link in Odoo | In Odoo. Refused: a zip dump brings every stored file |
| How a photo gets to Drive | Phone sends it to Odoo, the pipeline collects it | Odoo uploads to Drive; the phone uploads to Drive |
| Where it waits inside Odoo | A database column, emptied when the pipeline confirms | An attachment; a folder on the server's disk |
| How the supplier is known | Read from the QR code in the photo, hand pick as fallback. "The camera is not as good, but let's make the first version with this idea" | Hand pick only |
| What counts as a scan | Any document: "a photograph of a document = a scan of a document", also for credit notes and delivery notes | Only invoices that reached Odoo |
| The rule | For each photo there has to be a scan from the same supplier, compared within the day | |
| A scan the pipeline cannot attribute (a nota de levantamento has no QR code) | It answers a photo of the same day that has no QR code either | Report the photo as missing and pair by hand; add a profile to the pipeline per supplier |
| When, who, how | With the first-shift and the second-shift messages, by the same logic as they have (30 minutes after each shift starts); the admin; SMS through `hio_messaging` | A time of its own at 18:00, waiting for the pipeline; email, WhatsApp |
| Connection | Always wifi where deliveries arrive; it can fail | An offline queue |
| Servers | Odoo and the pipeline are, and should stay, separate servers | |

## What exists today

Four codebases. Three change.

| What | Where (this machine) | Changes |
|---|---|---|
| The phone app (Flutter) | `/home/jolteon/AndroidStudioProjects/hio_employee_pos_app` | yes |
| Odoo addons | `/home/jolteon/odoo19/addons-hio` (branch `19.0`) | yes |
| The scan pipeline | `/home/jolteon/github/holeinone_microservices/invoice_classification` | yes |
| QA_Faturas (local review app) | `/home/jolteon/github/QA_Faturas` | no |

The local `addons-hio` checkout is 40 commits behind `origin/19.0` and has
one local commit and one modified file. The Odoo work starts from
`origin/19.0`, in a worktree of its own, and leaves that checkout alone.

How a scan travels today:

1. ScanSnap saves a PDF in Drive, in `ScanSnap/` or `ScanSnap/Receipts/`.
2. Every 5 minutes a systemd timer on the VPS runs `process_invoices.sh`
   (the one `deploy.sh` generates; the copy in the repository is older).
   Drive is mounted there with rclone as the Drive's **owner**, because a
   service account can no longer create files in a personal Drive. So the
   pipeline can write new files there.
3. For each new PDF, `pipeline.handle_new_file` takes its md5, reads every
   fiscal QR in it (`qr.py`; OCR as fallback when there is none), checks for
   duplicates, moves the file, and writes a row in `state.db`, table
   `files`: `md5, nif, atcud, doc_ref, supplier_key, doc_date, doc_type,
   id_source, status, duplicate_of, created_at, current_path`. The row
   carries the **first** QR only; all of them are in table `qr_codes`.
4. `classifier.py process` does that for one folder and then extracts,
   validates and posts what is queued to Odoo `/webhook/claude/invoice`,
   one Claude call per PDF. `classifier.py drain` does the same extraction
   step alone and runs at the end of every tick, new PDFs or not. Odoo gets
   an `import.ocr.invoice` (module `hio_purchase_management`) holding
   `document_url` (a Drive preview link) and `md5`.

What matters here:

- **Only validated invoices reach Odoo.** Scans held for review wait for a
  person. Documents whose QR says receipt or delivery note (`RG`, `GR`,
  `GT`) are parked and never sent. Scans with no recognisable supplier go to
  `REVIEW/`. All of them are rows in `files`. The pipeline is the only
  place that knows every scan, and it has to tell Odoo.
- **One PDF is not always one paper.** In the local copy of `state.db`, 5 of
  737 PDFs hold two or three different fiscal QR codes: two invoices, an
  invoice with its credit note, papers from two suppliers.
- **A run can be long.** Extraction comes after identification and can take
  many minutes for a batch.

In the app: nothing knows about invoices. The camera is used only to read
codes, with `mobile_scanner` 7.2.0. No picture has ever been sent to Odoo.
The app talks to Odoo over XML-RPC as one API user (`OdooClient`).

In Odoo, used by this design (as on `origin/19.0`):

- `hio_messaging`: `notifier.send(env, kind, subject, text, recipients,
  record)`, `hio.messaging.recipient.for_role('management')`, and the pause
  when the bar is closed. `hio_attendance_messaging` is the example to
  follow.
- `hio_base`: the company's timezone, `company._hio_zone()`.
- `import.ocr.match.partner` (`hio_purchase_management`): the table that
  turns the pipeline's supplier name into a `res.partner`.
- `hio_app_authenticator`, not merged yet (`origin/feature/hio-app-authenticator`,
  `addons-hio` #91): the example of a module the phone apps call, with a
  group for their API user.

## Approaches

### How a photo gets from the phone to Drive

1. **The pipeline collects it. Chosen.** The phone sends the photo to Odoo
   with the entry. On its next run the pipeline downloads it, files it in
   Drive and tells Odoo, which lets its copy go. Uses the Drive access that
   already exists; phones keep talking to Odoo only.
2. Odoo uploads to Drive itself. Nothing rests in Odoo, but Odoo needs its
   own Google key and Drive code, and saving an entry fails whenever Google
   is slow.
3. The phone uploads to Drive. A Google key on shared phones, and the app
   must keep two systems in step.

### Where the photo waits in Odoo

1. **A database column. Chosen.** Saved in one step with the entry, so one
   cannot exist without the other. The space is reused after the column is
   emptied, so the database grows to the most photos ever waiting at once
   and no further. A dump holds only the photos waiting at that moment.
2. An attachment. Refused after reading the Odoo 19 source: deleting an
   attachment only marks the file; it stays in the filestore until the daily
   "Auto-vacuum internal data" job, and the zip backup copies the whole
   filestore folder.
3. A folder on the server's disk. Never in a dump, but the file and the
   entry are saved in two steps, and the folder needs looking after.

### Where the comparison is made

1. **In Odoo, with the pipeline reporting every scan. Chosen**, and the only
   one that fits. Both lists meet where the admin already looks and where
   the SMS is sent from.
2. In Odoo against `import.ocr.invoice` only. No pipeline change, but held
   scans and delivery notes would be reported as missing every time.
3. Inside the pipeline. It sees every scan, but the logic would sit where
   it cannot be seen or run again from Odoo.

### How the supplier is known

1. **From the QR code in the photo, with two fallbacks. Chosen.** No typing
   for most documents, and the photo can be paired with the scan of the
   very same document, not merely one from that supplier.
2. Picked by hand every time. Simpler, slower, and a wrong pick is a false
   alarm in the shift message.

## The design

### Words

- **Document**: one photographed paper. Odoo model `hio.receiving.document`.
- **Scanned paper**: one paper inside a PDF the pipeline saw. A PDF with
  three fiscal QR codes is three scanned papers; a PDF with one or none is
  one. Odoo model `hio.receiving.scan`.
- **Paired**: a document and a scanned paper judged to be the same paper.
  One to one.
- **Identity**: what the fiscal QR says a paper is: the issuer's NIF (field
  `A`) with the ATCUD (`H`), or with the document number (`G`) when there
  is no ATCUD. The pipeline already dedups on this.
- **Day**: the calendar date in the company's timezone (`hio_tz`).
- **Run**: one firing of the pipeline's timer.

### On the phone

A new part, open to every employee. Menu tile **Receção**.

```
Receção
[ Fotografar documento ]

Hoje
10:32  Teófilo   FT 2027/123   digitalizado
11:05  Makro                   à espera
```

1. The first screen lists today's documents, from everyone, with whether
   each has been scanned. It refreshes on opening and on pulling down.
2. **Fotografar documento** opens the camera inside the app. The employee
   photographs the page that has the QR code.
3. The app looks for a fiscal QR code in the photo it just took
   (`MobileScannerController.analyzeImage`, which works on a file). A fiscal
   code is one whose text starts with `A:` and contains `*`.
4. **Found:** the app asks Odoo what the code says and shows supplier,
   document type and number, date and total, with **Guardar** and **Repetir
   foto**. If Odoo says this very document was already photographed, the app
   says when and by whom, and does not save it again.
5. **Not found:** the app shows the photo with three choices: **Ler código
   QR** (the live scanner, held close to the code), **Escolher fornecedor**
   (a searchable list from Odoo), **Repetir foto**.
6. **Guardar** sends the entry with the photo. Until Odoo answers yes, the
   screen keeps the photo and offers **Tentar novamente**. Leaving before
   that asks whether to discard it.

Rules for the build:

- The photo is searched for the QR at full resolution, then reduced before
  sending: text on an A4 page must stay readable and a typical upload
  should stay under about 1 MB.
- Temporary photo files are deleted after a save or a discard. Nothing is
  written to the gallery.
- The camera screen holds no decisions. Taking the picture, finding the
  code and talking to Odoo sit behind three small interfaces, so the logic
  is tested with fakes. This is how the existing scan screens are built.
- Receção does not depend on the barcode hardware setting. It always uses
  the camera.
- Every refusal says why, in Portuguese: no connection, Odoo not ready
  (module missing), not allowed, camera permission denied.
- A document can go from "digitalizado" back to "à espera" (see Pairing).
  The list shows what Odoo says now.

### What the app asks Odoo

Over XML-RPC, as the app's API user, on `hio.receiving.document`:

| Method | Gives | Returns |
|---|---|---|
| `app_today()` | | today's documents: id, time, supplier label, document number, state, employee name |
| `app_identify(qr_raw)` | the text of a QR code | is it fiscal; NIF; supplier id and name if Odoo knows the NIF; type, number, date, total; whether this identity is already registered, when and by whom |
| `app_suppliers()` | | id, name, NIF of the suppliers to pick from |
| `app_register(vals)` | `employee_id`, `photo` (base64 JPEG), `client_uuid`, and either `qr_raw` or `partner_id` (one that `app_suppliers()` lists), plus `supplier_source` (`photo_qr`, `live_qr`, `manual`) | id, state, supplier label |

- Odoo reads the QR code, not the app. There is then one reading of it,
  next to the pairing rules that depend on it.
- `client_uuid` makes a retry safe: sending the same entry twice creates it
  once. Odoo refuses an entry with no usable `client_uuid`, and one whose
  `client_uuid` was already used for another photo: it never answers "saved"
  for something it did not store.
- The time of an entry is Odoo's clock, not the phone's.
- A group for the apps' API user, and methods that refuse anyone else, as
  `hio_app_authenticator` does.

### In Odoo

A new module, `hio_receiving`.

**`hio.receiving.document`**: who (`employee_id`), when, day; supplier
(`partner_id`, `nif`, a label that is never empty); how the supplier was
known; the QR text and what it says (type, number, ATCUD, date, total); the
photo column, its md5 and size; the Drive link and path once stored; the
scanned paper it is paired with and by which rule; `state`; who resolved
it, when and why; `client_uuid`.

States: `waiting` (à espera), `scanned` (digitalizado), `resolved`
(resolvido, by a person, with a note).

**`hio.receiving.scan`**, one per scanned paper: the PDF's `md5` and the
paper's position in it (unique together), file name, path under `ScanSnap/`,
Drive link when known, NIF, supplier name as the pipeline has it,
`partner_id`, how it was identified, type, number, ATCUD, document date, the
pipeline's status, when the pipeline saw it, day, the document it is paired
with.

The supplier of a scanned paper is found by NIF against the partner's VAT
number, digits only; failing that, through `import.ocr.match.partner`, with
the name the pipeline gives the PDF. That name is the supplier of the PDF's
first paper: it is used for a paper with no NIF or with the first paper's
NIF, never for a paper that carries the NIF of another supplier. Its
Drive link is the one the pipeline reported or, failing that, the
`document_url` of the `import.ocr.invoice` with the same md5.

**Pairing.** Automatic pairings are worked out again from scratch, not
added one by one, every time a document is registered or scans are reported.
The result therefore does not depend on what arrived first. It works over
the documents of the last 7 days that are not resolved and not paired by
hand, the scanned papers those documents already hold, whatever their day,
and the free scanned papers of the last 7 days:

1. *Same paper.* Both have an identity and the identities are equal.
2. *Same supplier, same day*, for what is left and only when at least one of
   the two has no identity. Two suppliers are the same when the NIFs are
   equal, or, with a NIF missing, the partners are. Oldest with oldest.
3. *A late scan*, for scanned papers still left: the oldest waiting
   document of that supplier from the days before. Never the reverse: a
   photo does not pair with a scan of an earlier day.
4. *A scan with no supplier.* A scanned paper the pipeline could not
   attribute (no QR code, and no text it recognises: a nota de levantamento,
   for example) answers a waiting document of the same day that has no
   identity either. Oldest with oldest. Odoo records that the pairing was
   made without a supplier, so it can be looked at.

Two papers whose identities are known and different are never paired. A
document whose QR code was read is never paired by rule 4. A pairing made by
hand, and a resolved document, are never touched.

Two scanned papers with the same identity are one paper scanned twice. Once
one of them is paired, by any rule or by hand, the other can only be paired
by rule 1.

*By hand.* A person can give a document a scanned paper. That takes the
paper from a document that got it automatically; it is refused when another
document holds it by hand or is resolved. The rules run again right after a
change by hand, so a pairing that a person clears may be made again at once.
A person who sees a wrong pairing resolves the document with a note, which
lets its scan go, or picks the right scan by hand. A resolved document is
reopened before its pairing can be changed.

**The shift message.** It goes out with the two shift messages that
`hio_messaging` already sends, by their logic and nothing of its own: the
10-minute tick fires each shift once a day, at the shift's start plus its
offset (10:00 + 30 and 18:00 + 30 with today's settings), marks it as done
before sending, and does not retry. This module adds its message to each
shift, the way `hio_attendance_messaging` adds the clock-ins. It goes
through `notifier.send` with its own kind, to the recipients with the role
Management, each on the channel they have.

The half hour after the shift starts is what lets the pipeline catch up: a
paper scanned at 17:58 has been reported long before 18:30.

It lists the documents that are waiting and were photographed more than 15
minutes before. Today's are named; older ones are counted. It is written
without accents, for SMS:

```
Rececao 01/01: 2 documentos sem digitalizacao
Teofilo 10:32 (Maria)
Makro 14:05 (Joao)
De dias anteriores: 1
Digitalizacoes de hoje sem fornecedor: 1
```

- Nothing waiting: no message.
- A document is in every shift message until it is scanned or resolved.
- The last line counts today's scans with no supplier that answered no
  photo. It tells the admin that a "missing" scan may be among them.
- If no pipeline run that started after the shift began has reported by
  then, the message says so first: the pipeline has not answered since
  DD/MM HH:MM, N photos are not collected, and the list below may be wrong.
  In that case it is sent even with nothing waiting, as long as photos are
  uncollected.
- If the pipeline does report but photos are still in Odoo an hour after
  they were taken, a last line counts them (`Fotos por recolher ha mais de 1
  hora: N`). It too is sent with nothing waiting. Without it, a pipeline that
  reports scans and fails to collect would fill the database unnoticed.
- When `hio_messaging` holds automatic messages (bar closed), nothing is
  sent; the documents are in the next shift's message.

**Screens.** A list of documents, opening on the waiting ones, and a form
with the photo (from Odoo while it waits, the Drive link after), the paired
scan and its link or path, **Marcar como resolvido** (a note is required),
**Reabrir**, and pairing by hand with a scanned paper. A list of scanned papers, for
looking up the unpaired. The screens are read by those who read the imported
invoices. Purchase managers may change documents (resolve, reopen, pair by
hand) and nothing else: nobody creates a document or creates, changes or
deletes a scanned paper through Odoo's screens or its generic API.

### What the pipeline asks Odoo

Plain HTTP with JSON. Every request carries `X-API-Key`, in the header only.
Odoo compares it, in constant time, with a system parameter. No parameter
set: everything is refused. Nothing of the request is logged but its route
and result. The key is a **new** one, not `odoo.api_key`: that one is sent
in request bodies today and ends up in Odoo's log.

| Request | Purpose |
|---|---|
| `POST /hio/receiving/scans` | Report PDFs. For each: `md5, supplier_key, id_source, status, file_name, path, seen_at`, the Drive link when known, and its papers, each `nif, atcud, doc_ref, doc_type, doc_date`. Also the time the run started, and whether this closes the run's reporting. Reporting a PDF again updates it, except the time it was first seen, and removes the papers it no longer lists. A date Odoo cannot read is kept empty; any other unreadable value refuses the whole report, and the answer names the PDF at fault. An empty list is a valid report. |
| `GET /hio/receiving/photos/pending` | The documents whose photo is still in Odoo: id, time, supplier label, md5, size. |
| `GET /hio/receiving/photos/<id>` | The JPEG. |
| `POST /hio/receiving/photos/<id>/stored` | `md5`, Drive link, path. Odoo empties its column only if the md5 equals its own. |

### In the pipeline

A new file, `receiving.py`. Every call into it from a run is wrapped so that
no failure of its own reaches the invoice run, and it is off unless
`config.json` has `receiving.enabled: true` with a usable address, the new
key and a plain folder name. A setting that is unusable turns it off, with
one warning that names the setting and never its value.

A run, in order:

1. **Every folder's new PDFs are identified, and reported at once.** The
   run script passes `--no-drain`, so nothing is extracted yet. What is
   reported: rows of `files` that are not a duplicate (`duplicate_of` empty)
   and whose reported content changed. "Changed" is kept per row as a
   fingerprint of what was last sent (a new column), so a row is sent again
   when its status, supplier, path or Drive link changes. The papers of a
   PDF come from `qr_codes`. Exact-copy duplicates have no row and are not
   reported.
2. **The run is closed.** The `drain` step at the end of every run first
   sends its report, empty or not, marked as closing the run, with the time
   the run started. `process_invoices.sh` notes that time when it starts.
3. **Extraction**, as before, now for every folder at once.
4. **The photos are collected.** For each pending photo: download, check
   the md5, write it to `Rececao/AAAA/MM/AAAAMMDD_HHMM_Fornecedor_<id>.jpg`,
   ask Drive itself for the file's id and md5, and confirm to Odoo only when
   Drive's md5 is the photo's. Until then (rclone still uploading) the
   confirmation waits for the next run; the file is not written twice.
5. **Drive links of a few scans** that Odoo cannot link by itself (held,
   parked, unrecognised) are looked up and kept; the next report carries
   them. The lookups rotate, so a scan that cannot be found does not keep
   the others waiting.

What keeps it out of the way and honest:

- **Only the report runs before extraction.** It waits at most 10 seconds
  for Odoo, sends at most 200 PDFs per request, and gives up after 20
  refusals. Collecting photos has a time budget (60 seconds by default) and
  runs after the invoices.
- **A scan counts as reported only on Odoo's own answer**: status 200 with
  `ok` true and the number of PDFs sent. Anything else marks nothing, and the
  scan is sent again on the next run.
- **A PDF Odoo refuses by name is set aside** and the rest are reported. It
  is sent again only when it changes.
- **Photos are written only to a real Drive.** The Drive must be a mount
  point and hold the scans folder; otherwise nothing is fetched or written,
  so a lost mount cannot leave files on the server's own disk.
- **A supplier's name cannot place a file outside the photo folder**, and
  the key is never logged.

`Rececao/` is a folder of its own at the top of the same Drive, next to
`ScanSnap/` and outside it. `ScanSnap/` is the scans' folder and stays
theirs: the pipeline and QA_Faturas read and move what is in it. The
pipeline can write outside it because it mounts the whole Drive as its
owner. The folder's name is a setting in `config.json`.

When the new column is added, the rows already in `files` are marked as
sent. Only scans from that moment on go to Odoo.

### Known limits

- **A paper with no QR code, fed in one scan job with another paper.** The
  pipeline sees one PDF and the codes in it; it cannot see the paper without
  a code. Its photo stays waiting and is named in the message. Scanning such
  a paper as its own job avoids it; otherwise the admin resolves it.
- **A scan the pipeline could not attribute to a supplier** is paired by
  rule 4 only. So a lost scan of a paper with no QR code can be hidden by an
  unrelated unattributed scan of the same day that nobody photographed. It
  takes both at once. Those still unpaired are counted in the message. A
  supplier later corrected in QA_Faturas does not reach the pipeline's
  ledger, so it does not reach Odoo either.
- **A paper with no code scanned twice** counts as two scans of that
  supplier that day, and can answer two photos. With a code, the two scans
  are one paper.
- **A photo taken after the second shift's message** is in the next
  morning's.
- **A scan the pipeline recognises as a duplicate** of one it already has is
  not reported. A paper scanned again more than 7 days after its first scan
  therefore does not answer a new photo, and a person resolves it.
- **A very long extraction** (over about 25 minutes) delays the next run, so
  papers scanned meanwhile can miss a shift message. That message then
  starts with the warning that the pipeline has not reported.

### Order of building and of going live

Build: Odoo first (the other two need it to test against), then the
pipeline, then the app. One plan per codebase, written when its turn comes,
so that each is planned against what the one before really built. The plans
are kept next to this document, which is the one design for all three; the
Odoo and pipeline work carry a copy of it into their own repositories.

Going live, each step harmless by itself:

1. Odoo: install `hio_receiving`, set the key, put the app's API user in
   the group, check that Management recipients exist.
2. Pipeline: deploy with `receiving.enabled` and the key. It starts
   reporting scans.
3. App: the version with Receção. Before step 1 the tile says Odoo is not
   ready. Before step 2 the shift message leads with the silent
   pipeline.

To check when going live: the proxy in front of Odoo must accept a request
body of a few MB (nginx's default is 1 MB).

### How it is checked

- **Odoo:** tests for pairing (each rule, the refusals, the same result
  whatever the order of arrival, a PDF with several papers), for the message
  (its text, sent with both shifts, the warning when no run has reported
  since the shift began, not sent when nothing waits), for the four HTTP
  requests with a right, a wrong and a missing key, and for the photo
  leaving the column only on an equal md5.
- **Pipeline:** tests with a fake Odoo for reporting before extraction,
  sending again on a change, the closing report, collecting twice, a wrong
  md5, a Drive id that is late, and for a failure here leaving the invoice
  run untouched.
- **App:** the decisions behind the screens with fakes; the screens that
  have no camera as widgets; the exchanges with Odoo recorded from a real
  Odoo 19 and replayed, as `test/contract` and `tool/odoo_contract` do for
  the admin code.
- **By hand, on a real phone.** This cannot be tested otherwise and is the
  main risk of the design: is the QR code found in a photo of a whole page?
  With invoices from several suppliers, a thermal receipt, poor light. Then:
  is the reduced photo readable; wifi off while saving; camera permission
  refused. If the code is rarely found in the photo, the flow still works
  through **Ler código QR**, and the order of the two can be swapped.

## Phase 2, as far as it touches this

Nothing here stands in its way. A document knows its supplier. A scanned
paper and an `import.ocr.invoice` share an md5, and `import.ocr.invoice`
already carries `matched_po_id`. Phase 2 can start from the document and
reach the purchase order through the scan.

## My calls

Not asked of the owner; each can be changed.

1. Receção is open to every employee.
2. One photo per document; a delivery with three papers is three entries.
3. The list on the phone shows everyone's documents of today.
4. A second photo of a document with the same identity is refused.
5. The message is sent with both shifts whenever something is waiting, so
   a document missing in the morning and still missing in the evening is
   named twice.
6. The message carries a warning when no pipeline run that started after
   the shift began has reported by the time it goes out.
7. A document photographed in the last 15 minutes is not yet reported.
8. Older waiting documents are counted in every message until resolved.
9. The message goes to the recipients with the role Management.
10. A PDF with several QR codes is several scanned papers.
11. Pairings are worked out again each time, so an exact match can take a
    scan from a same-supplier pairing, and a document can go back to
    waiting.
12. The late-scan rule, and its 7 days.
13. Rule 4 pairs within the same day only, and never a document whose QR
    code was read.
14. A day is the calendar day in the company's timezone, not the bar day
    that changes at 06:00.
15. Photos go to `Rececao/AAAA/MM/`, a folder of their own next to
    `ScanSnap/`, and stay there.
16. No queue of unsent entries; the screen holds the photo until it is sent
    or discarded.
17. The camera inside the app (the `camera` package), not the phone's camera
    app: it does not depend on what the phones' management allows.
18. Odoo reads the QR code; the app only recognises its shape.
19. The pipeline talks to Odoo over HTTP with a new key of its own.
20. Scans are sent to Odoo again when they change; their Drive links come
    when they can, and Odoo shows the path meanwhile.
21. Only scans from the day of deployment on are reported.
22. A new Odoo module, `hio_receiving`, depending on `hio_messaging` and
    `hio_purchase_management`.

## Left to the builder

- Names of files, classes, fields, routes and XML ids.
- The package and settings that reduce the photo, within the two limits
  given.
- The layout of the four phone screens, in the app's existing style.
- Which partners `app_suppliers()` returns, as long as every supplier the
  pipeline knows is there, and the order of the list.
- How the group and the access rules are written in Odoo.
- Where the Odoo menu sits.
- The shape of the JSON bodies beyond the fields listed.
- How many Drive links the pipeline looks up per run, and the time limit.
- Whether the pipeline identifies every folder before extracting anything.
- Timeouts, within: a save on the phone may take as long as a large upload
  on wifi takes, and says so while it waits.
