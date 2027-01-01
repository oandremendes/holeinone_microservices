# Invoice Classification System

Automated invoice processing for scanned documents from ScanSnap ix-1600. Identifies suppliers from the Portuguese fiscal QR code (with OCR fallback), renames and organizes the PDFs, extracts line-item data with Claude, validates it against the QR, and delivers validated invoices to Odoo plus JSON artifacts.

## Features

- **QR-First Identification**: Reads the Portuguese e-Fatura QR code (via `zxing-cpp`) as the primary identification signal, with Tesseract OCR/NIF/keyword matching as fallback when no QR code is present or decodable
- **Claude Extraction**: Structured invoice data (supplier, date, totals, line items) is extracted by Claude (`claude-opus-5`) instead of the legacy OCR APIs
- **SQLite Retry Queue**: Extraction and delivery failures are queued in `state.db` and retried automatically, capped at 5 attempts before being marked permanently failed
- **QR-Gated Odoo Delivery**: Only invoices whose extraction agrees with the fiscal QR (totals/IVA ±2c, reference confirmed by the ATCUD, date, line sums, base+IVA consistency, per-supplier quirk table) are sent to Odoo as draft bills — with `document_url` (Drive preview) filled at processing time. Everything else is **held with a human-readable reason** (`validation.reason`) for second approval
- **Second Approval loop (QA_Faturas)**: held invoices surface in the QA_Faturas queue; a human OK writes a `ScanSnap/APPROVED/<md5>.json` marker that the next 5-minute tick consumes — the stored extraction (plus any header `overrides` the human resolved: ref, totals, base — open contract in `pipeline._OVERRIDABLE_FIELDS`) goes to Odoo without re-extraction. A `nao_fatura` marker instead retires the row and moves the PDF to `ScanSnap/QA/Nao Fatura/`
- **Meal receipts**: restaurants/cafés (`claude_extract.MEAL_SUPPLIERS`) extract lines as the receipt's IVA summary — one line per rate named `Despesa Refeição 6%/13%/23%` (the products Odoo matches) — instead of the individual items
- **Non-invoice documents**: QR doc types RG (recibos), GR/GT (guias) are auto-parked into `ScanSnap/<ano>/Outros Documentos fiscais/` at identification time — no extraction, no Odoo, dedup still applies
- **No-QR date prefill**: documents held for lacking a readable QR are renamed `2026XXXX_` → `YYYYMMDD_` from the extracted date, so the manual queue sorts by real dates
- **JSON Artifacts**: Every processed invoice writes its extracted data to `EXTRACTED/*.json` alongside the PDF for auditability
- **Date-Based Filing**: `INTEGRATED/YYYY/MM/` is the **single canonical archive** — machine-validated, human-approved and QA_Faturas-reviewed invoices all file there by invoice date
- **Dedup with Supersede**: Duplicate detection by md5 hash and QR payload; a re-scanned invoice supersedes the previously queued/sent record instead of creating a duplicate entry
- **Legacy APIs Neutralized**: Parseur and Docupipe integrations are preserved in code but disabled by default; re-enable via `legacy_apis.enabled` in `config.json`
- **File Organization**: Renames files to `YYYYMMDD_Supplier.pdf` and moves to appropriate folders
- **Automatic Processing**: Systemd timer monitors Google Drive folders and processes new files

## Supported Suppliers

Known suppliers are seeded into the `state.db` supplier registry (NIF → key); QR codes with unknown NIFs are auto-registered on first sight. The OCR fallback additionally uses the keyword/template profiles in `classifier.py`.

### Invoices

| Supplier | NIF | Type |
|----------|-----|------|
| Teófilo | 500099871 | Beverages/CO2 |
| Garrafeira Soares | 501496912 | Wine & Spirits |
| Garcias | 501141243 | Wine & Spirits |
| Jose Maria Vieira (JMV) | 503858471 | Coffee/Beverages |
| Justdrinks | 508976464 | Beer/Beverages |
| Novadis | 504350900 | Beer (Heineken/Guinness) |
| Absolutly Vintage | 516001906 | Spirits |

Restaurant/café/snack suppliers listed in `claude_extract.MEAL_SUPPLIERS` get the per-rate `Despesa Refeição` extraction (add a key there to enrol a new one). Exception: `claude_extract.RESALE_FOOD_SUPPLIERS` (Plate — business name of Sofian) sell food we RESELL, so their bills always extract fully itemized for the purchased-vs-sold reconciliation; never move those keys into `MEAL_SUPPLIERS`. Supplier hints live in `claude_extract.SUPPLIER_HINTS`; IVA quirks (Teófilo doubled-N, Oriental/Semino/GoldenMarina base-in-N) in `validation.IVA_QUIRKS`.

### Receipts

| Category | Suppliers |
|----------|-----------|
| **Supplier Docs** | Magnibéria, Teófilo Guia Devolução, Teófilo Nota Crédito |
| **Supermarkets** | Intermarché, Continente, Overseas, Makro*, Pingo Doce*, Lidl |
| **Utilities** | Inframoura (water/sewage) |
| **Gas Stations** | Galp, Cepsa, Moeve, BP, Makro Gas |
| **Retail** | Worten, IKEA, Leroy Merlin, Staples, Action, Note, Wells |
| **Fast Food** | McDonald's, Burger King, Pizza Hut, Domino's |
| **Restaurants** | Mourapão, MatchPoint, Tribulum, Zorba, A Paisagem, Eurolatina, + more |
| **Hardware** | Constamarina, Constantino, Papelnet, Gilda da Silva |
| **Tolls/Parking** | Brisa, Alparques |
| **Shopping** | Partyland, Oriental Shopping, Semino Shopping |

## VPS Deployment (One-Click)

The `deploy.sh` script handles full production deployment to a VPS. It creates a dedicated `invclassificator` service user, installs all dependencies, configures systemd services, and sets up Google Drive mounting.

### First Deployment

```bash
# Clone the repo on the VPS
cd /root
git clone <repo-url> holeinone_microservices

# Deploy
cd holeinone_microservices/invoice_classification
sudo ./deploy.sh
```

The script will:
1. Create system user `invclassificator`
2. Install system packages (tesseract-ocr, poppler-utils, rclone, fuse3, etc.)
3. Deploy app files to `/home/invclassificator/invoice_classification/`
4. Set up Python venv with headless OpenCV (no GUI dependencies)
5. Copy `config.json` and `drivek.json` if present in source, or create from template
6. Configure rclone for Google Drive mounting
7. Create and enable system-level systemd services:
   - `rclone-gdrive-invclassificator.service` - Google Drive FUSE mount
   - `invoice-classifier.service` - oneshot invoice processor
   - `invoice-classifier.timer` - runs every 5 minutes (configurable)
8. Start all services

### Deploying Updates

After adding features or fixing bugs:

```bash
cd /root/holeinone_microservices
git pull
sudo ./invoice_classification/deploy.sh
```

The script is **idempotent** - it skips what's already done (user, packages), syncs code changes, updates dependencies, and preserves configuration files (`config.json`, `drivek.json`).

### Configurable Timer Interval

```bash
# Default: 5 minutes
sudo ./deploy.sh

# Override with environment variable
TIMER_INTERVAL=1min sudo ./deploy.sh
TIMER_INTERVAL=15min sudo ./deploy.sh
```

### Post-Deploy Manual Steps

If `config.json` or `drivek.json` weren't available during deployment:

```bash
# Edit API keys
sudo nano /home/invclassificator/invoice_classification/config.json

# Copy Google Service Account key
sudo cp /path/to/drivek.json /home/invclassificator/invoice_classification/drivek.json
sudo chown invclassificator:invclassificator /home/invclassificator/invoice_classification/drivek.json
sudo chmod 600 /home/invclassificator/invoice_classification/drivek.json
sudo systemctl restart rclone-gdrive-invclassificator
```

### Service Management

```bash
# Check status
systemctl status rclone-gdrive-invclassificator    # Google Drive mount
systemctl status invoice-classifier.timer           # Timer status
systemctl list-timers invoice-classifier.timer      # Next run time

# View logs
journalctl -t invoice-classifier -f                 # Classifier logs
journalctl -u rclone-gdrive-invclassificator -f     # rclone logs
tail -f /var/log/rclone-invclassificator.log         # rclone file log

# Manual trigger
sudo systemctl start invoice-classifier.service      # Run once now
```

## Local Installation (Development)

```bash
# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install Python dependencies
pip install -r requirements.txt

# Install system dependencies (Ubuntu/Debian)
sudo apt-get install tesseract-ocr tesseract-ocr-por poppler-utils

# Configure API keys
cp config.example.json config.json
# Edit config.json with the Anthropic key and Odoo webhook settings
# (Parseur/Docupipe keys only matter if legacy_apis.enabled is turned on)
```

## Usage

### Classify Only (Preview)
```bash
source venv/bin/activate
python classifier.py
```
Shows classification results without moving files.

### Process with Dry Run
```bash
python classifier.py process --dry-run
```
Shows what would happen without actually moving files.

### Process (Phase A + Phase B)
```bash
python classifier.py process
```
Identifies (QR first, OCR fallback), renames, moves and enqueues files:
- **INTEGRATED/**: Identified invoices → `YYYYMMDD_Supplier[_nc].pdf`, queued in `state.db` for extraction
- **REVIEW/**: Unidentified invoices → original filename (a better rescan supersedes them)
- **Duplicados/**: Duplicate scans (same md5 or same fiscal identity)

The run ends with a Phase B drain: each queued invoice is extracted with Claude, validated against its QR (±2c, supplier quirks), filed into `INTEGRATED/YYYY/MM/`, written to `EXTRACTED/*.json`, and POSTed to Odoo when validation passes. Failures are retried on later runs (capped at 5 attempts).

### Drain Only (Phase B)
```bash
python classifier.py drain [--dry-run]
```
Retries the extraction/Odoo queue without classifying any new files. The production timer runs this on every tick, even when no new PDFs arrived.

### Generate Templates (Optional)
```bash
python classifier.py generate-templates
```
Creates reference template images from sample invoices for visual matching.

## File Naming Convention

- **With date**: `20250227_Soares.pdf`
- **Without date**: `2026XXXX_Soares.pdf` (current year + XXXX)
- **Duplicates**: `20250227_Soares_1.pdf`, `20250227_Soares_2.pdf`

## Project Structure

```
invoice_classification/
├── classifier.py          # CLI + OCR fallback classification
├── pipeline.py            # v2 pipeline: Phase A (identify/dedup/enqueue), Phase B (drain)
├── qr.py                  # Fiscal QR decoding (PyMuPDF + zxing-cpp + WeChat CNN)
├── state.py               # SQLite ledger/queue (state.db)
├── claude_extract.py      # Claude line-item extraction (Pydantic schema)
├── validation.py          # QR ↔ extraction validation gate (±2c, quirks)
├── odoo_send.py           # Odoo webhook payload + Drive preview link
├── receiving.py           # Receção: scan reports to Odoo, photos to Drive
├── artifacts.py           # Atomic EXTRACTED/*.json writes
├── api_config.py          # config.json access (Anthropic/Odoo/legacy keys)
├── parseur_client.py      # Legacy Parseur client (neutralized)
├── docupipe_client.py     # Legacy Docupipe client (neutralized)
├── process_invoices.sh    # Auto-processing script for systemd
├── deploy.sh              # One-click VPS deployment script
├── config.json            # API keys (not in git)
├── config.example.json    # Config template
├── drivek.json            # Google Service Account key (not in git)
├── state.db               # Pipeline ledger (not in git)
├── requirements.txt       # Python dependencies
├── venv/                  # Virtual environment
└── templates/             # Reference templates (optional)
```

Each scan folder gets `INTEGRATED/` (filed into `YYYY/MM/` after validation), `REVIEW/` and a `Duplicados/` sibling; the ScanSnap root holds the shared `EXTRACTED/` artifact folder.

## How It Works

Phase A — per new PDF at the top level of a scan folder:
1. **md5 dedup**: Exact rescans go to `Duplicados/` (a rescan of a failed/unidentified original supersedes it instead)
2. **QR decode**: All fiscal QRs (Portaria 195/2020) are read; supplier by NIF, date from field F, `_nc` from D, identity dedup on (NIF, ATCUD)
3. **Non-invoice park**: QR doc types RG/GR/GT (`pipeline.NON_INVOICE_DOC_TYPES`) go straight to `<ano>/Outros Documentos fiscais/` — recorded for dedup, never extracted
4. **OCR fallback**: When no QR decodes, the Tesseract pipeline (NIF substring, keywords, templates, date regexes) identifies the file
5. **File + enqueue**: Identified files are renamed `YYYYMMDD_Supplier[_nc].pdf`, moved to `INTEGRATED/` and queued; unknown files go to `REVIEW/`

Phase B — every run (including quiet ticks):
0. **Approval markers**: `ScanSnap/APPROVED/*.json` from QA_Faturas are consumed first — `action: ok` sends the stored extraction (with the human's header `overrides`) to Odoo, gate bypassed; `action: nao_fatura` retires the row and moves the PDF to `QA/Nao Fatura/`. Transient Odoo failures keep the marker for the next tick
1. **Claude extraction**: Whole PDF, structured line items in integer cents; meal suppliers get per-rate `Despesa Refeição` lines (resale-food suppliers — Plate/Sofian — stay fully itemized); `invoice_type` is resolved in Odoo from the supplier's partner category (`import.ocr.match.partner.invoice_type`) — the payload only carries the `makro` bootstrap hint; the payload also carries the QR doc type (field D, `doc_type`) — Odoo's primary credit-note signal — and the buyer NIF (field B, `customer_NIF`), which is the safeguard that lets gated invoices process before their e-Fatura line exists
2. **Validation gate**: total/IVA vs QR (±2c, quirk table), reference (exact, token-based, or ATCUD-confirmed near-miss), date, line sums (rounding-tolerant), base+IVA consistency
3. **Delivery**: Pass → file into `INTEGRATED/YYYY/MM/`, write `EXTRACTED/<name>.json` (carries `md5` and, when held, a human-readable `validation.reason`), POST to Odoo with the Drive `document_url` and the document's `atcud` (the QR's H field — Odoo's Monthly Reconciliation joins on it exactly); the webhook's `products_unknown` reply lands in the artifact for the QA_Faturas badge. Fail → JSON written, held as `needs_review` for second approval in QA_Faturas; no-QR holds get the extracted date prefilled into the filename. Transient errors retry on later runs

The `EXTRACTED/` artifacts double as the **integration channel with QA_Faturas**
(which reads them at startup, pairs by md5, and surfaces held invoices in its
review queue), and `APPROVED/` is the return channel for human decisions.

## Receção: scans reported to Odoo, photos carried to Drive

- Every scan the pipeline sees is reported to Odoo, which checks it against the photo taken when the paper arrived. A scan the pipeline recognises as a duplicate of one it already has is not reported again.
- The photos Odoo is holding are copied into Google Drive, under `Rececao/<year>/<month>/`.
- Odoo lets go of a photo only once Drive holds the very same file.
- It is **off** unless `config.json` turns it on; off, it does nothing and logs nothing.

It needs the Odoo module **Hole in One Receiving** (`hio_receiving`), whose own README explains the phone app, the pairing and the message to management.

### Settings

The `receiving` block of `config.json`:

```json
"receiving": {
  "enabled": true,
  "api_key": "THE_KEY_SET_IN_ODOO",
  "folder": "Rececao"
}
```

| Setting | Default | What it is |
|---------|---------|------------|
| `enabled` | off | Must be `true` (not `"true"`). |
| `api_key` | none | Required. A **new** key, used for nothing else (not `odoo.api_key`), set in Odoo as the system parameter `hio_receiving.pipeline_key`. |
| `url` | `odoo.webhook_url` | Address of Odoo, without a path. Leave it out to use the default. |
| `folder` | `Rececao` | Folder for the photos, outside `ScanSnap/`. A plain folder name at the top of the Drive, not a path: only letters without accents, digits, `_` and `-`. |
| `drive_remote` | `gdrive:<folder>` | The same folder as `rclone` names it. |
| `timezone` | `Europe/Lisbon` | Timezone of the date and time in a photo's file name. |
| `days` | `14` | A scan is reported, or reported again when it changes, for this many days. |
| `link_lookups` | `3` | Drive links looked up per run, for scans Odoo gets no link for otherwise. |
| `collect_seconds` | `60` | No new photo is started after this long; the rest wait for the next run. |

A new key can be made with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`.

**Wrong settings.** The feature stays off, with one line in the log naming the settings at fault (see the table below), when:

- there is no `api_key`, or no address at all;
- the `api_key` or the `url` is not text, or has spaces inside or characters outside plain ASCII (blanks around them are ignored);
- a `url` is given but unusable, even an empty one (`odoo.webhook_url` is used only when there is no `url`);
- `folder` is not a plain name.

`days`, `link_lookups` and `collect_seconds` must be whole numbers, zero or more, without quotes; anything else is replaced by the default, without a line in the log.

**If nothing happens** and the log has no `receiving:` lines at all, the feature is not turned on: check that `enabled` is exactly `true`, without quotes.

### Deploying

**Before deploying**

- The Drive must be mounted with the **owner's token** (see *Drive authentication* below). A service account cannot create the photo files.
- The server needs the `tzdata` system package, for the timezone of the photos' file names. This must print nothing:
  ```bash
  python3 -c "import zoneinfo; zoneinfo.ZoneInfo('Europe/Lisbon')"
  ```
  If it ends in `ZoneInfoNotFoundError`, run `sudo apt-get install tzdata`.
- Stop the timer, and wait for a run in progress to end:
  ```bash
  sudo systemctl stop invoice-classifier.timer
  systemctl is-active invoice-classifier.service    # repeat until it says "inactive"
  ```
- Copy the ledger. The first run with the new code adds two columns to it:
  ```bash
  sudo mkdir -p /root/ledger-backup
  sudo sh -c 'cp -a /home/invclassificator/invoice_classification/state.db* /root/ledger-backup/'
  ```
  This takes `state.db` and, if they are there, `state.db-wal` and `state.db-shm`. Keep them together.

**Deploy with it off first**

1. In Odoo, install `hio_receiving` and create the system parameter `hio_receiving.pipeline_key` with the new key.
2. On the VPS, pull and deploy, with no `receiving` block in `config.json` yet. This also regenerates `process_invoices.sh` and starts the timer again:
   ```bash
   cd /root/holeinone_microservices
   git pull
   sudo ./invoice_classification/deploy.sh
   ```
   Watch one run (`journalctl -t invoice-classifier -f`) end with its `Drain:` line and `Processing complete`. Only then go on.
3. Add the `receiving` block to the existing `config.json` by hand, since `deploy.sh` keeps that file as it is:
   ```bash
   sudo nano /home/invclassificator/invoice_classification/config.json
   ```
   Then check that the file is still valid JSON, because a syntax error makes the pipeline read no settings at all, the invoice ones included, without an error:
   ```bash
   sudo python3 -m json.tool /home/invclassificator/invoice_classification/config.json > /dev/null && echo ok
   ```
   The next run picks it up. Turn it on within a day or two of deploying: the first report carries every scan recorded since the deploy (at most 14 days of them, 200 per request), so a long wait only makes that first report larger.
4. The folder `Rececao/` appears at the top of the Drive with the first photo.
5. Once the first photo is there, check **once** that Drive answers with an id and a checksum for it:
   ```bash
   sudo -u invclassificator -H rclone lsf --hash MD5 --format ih --separator ";" gdrive:Rececao/<year>/<month>/<file>
   ```
   It must print one line, `<Drive id>;<md5>`. That pairing is what lets Odoo release a photo, and it has only been tried on a local folder, not on the real Drive. If it prints nothing, or no md5, photos stay `waiting` and Odoo keeps them.

Only scans recorded from the moment this version is deployed are reported, never the history before it.

**Turning it off:** set `"enabled": false`. The next run picks it up, and nothing else changes.

**Going back to the old code** is safe with the changed ledger: the old code ignores the two new columns.

### What a run does

The order of a run is below. Invoices follow it whether the feature is on or off; steps that talk to Odoo or carry photos happen only when it is on.

1. Each scan folder's new files are identified and filed, and reported to Odoo folder by folder.
2. At the end of the run the closing report is sent (this is how Odoo knows the pipeline is alive).
3. Extraction and delivery of invoices run.
4. The photos are collected, and a few Drive links are looked up.

A failure here never stops invoices: it is logged, and the run carries on. What was not reported or collected is tried again on a later run.

### Reading the log

```bash
journalctl -t invoice-classifier -f
journalctl -t invoice-classifier | grep -i receiving
```

A healthy run shows lines like these:

```
receiving: report {'reported': 2, 'refused': 0, 'ok': True}
receiving: photos {'stored': 1, 'waiting': 0, 'failed': 0}
receiving: Drive links found: 0
```

- **report**: `reported` scans Odoo took, `refused` scans it could not read, `ok` false if the report, or part of it, did not get through. Scans go 200 to a request, and what Odoo accepted before a failure is not sent again. A report with `reported: 0` from a scan folder sends nothing, so it says nothing about Odoo; the closing report is always sent.
- **photos**: `stored` are in Drive and released by Odoo; `waiting` are not in Drive yet, or ran out of time, and go on a later run; `failed` have an error line above.
- If the photos line keeps showing `waiting` run after run with no error line, the photo has been written but Drive does not report it yet, or reports no checksum: do the `rclone lsf` check under Deploying.

| Line | Meaning | What to do |
|------|---------|------------|
| `turned on but not usable (<settings>); nothing will be reported` | The settings named are missing or wrong. | Correct them in `config.json` (see Settings). |
| `Odoo did not accept the scan report (HTTP 403)` or `no list of pending photos from Odoo (HTTP 403)` | Wrong key. | Make `receiving.api_key` and `hio_receiving.pipeline_key` the same. |
| The same two lines with another code, such as `(HTTP 404)` or `(HTTP 502)` | The `url` is wrong, the module is not installed, or Odoo is down. | Check Odoo and the `url`. It is retried on the next run. |
| The same two lines with `(HTTP 200)` | Something answered, but not as Odoo does: a maintenance page, a proxy or another server. | Check that the `url` leads to Odoo itself. It is retried on the next run. |
| `Odoo refused <file>: pdf <md5>: <reason>` | Odoo cannot read that scan. The others are still sent. | Read the reason. The file is not sent again until something about it changes. |
| `Odoo refused too many scans (20 set aside), the rest wait for the next run` | So many refusals in one report point to a fault that is not in the scans. | Read the reasons in the lines above it. Check that the versions of `hio_receiving` and of this pipeline match. |
| `photo <id> could not be fetched (HTTP <code>)` | Odoo listed the photo but did not hand it over. 404 means it no longer holds it. | Nothing, unless it repeats: then check Odoo's own log. |
| `photo <id> arrived with another checksum` | The photo was damaged or cut short on the way. It is not written. | Nothing, unless it repeats for the same photo: then check that photo in Odoo. |
| `Odoo did not confirm photo <id> (HTTP <code>)` | The photo is in Drive but Odoo keeps its copy. 409 means Odoo's copy is not the one that was stored. | It is retried on the next run. If a 409 repeats, compare the photo in Odoo with the file in Drive. |
| `photo <id> failed (<ErrorType>)` | Something else went wrong with that photo, such as no connection or a full disk. The others go on. | It is retried on the next run. `ZoneInfoNotFoundError` means `tzdata` is missing or `timezone` is wrong. |
| `the Drive is not mounted at <path>` | No photo is written without the Drive. | `systemctl status rclone-gdrive-invclassificator` |
| `<step> failed (<ErrorType>: <text>)`, where the step is `the report`, `collecting the photos`, `looking up the Drive links` or `reading the settings` | The whole step stopped. `URLError` or a timeout means Odoo cannot be reached. For `reading the settings`, the `receiving` block is not written as in the example. | Check Odoo and the `url`, or the block in `config.json`. It is retried on the next run. |
| `photo <id> is not in Drive yet as it was taken` | The upload has not finished. | Nothing, unless it repeats for the same photo: then do the `rclone lsf` check above. |

## OCR Fallback Classification Methods

| Method | Confidence | Description |
|--------|------------|-------------|
| NIF | 0.95 | Portuguese tax ID match (most reliable) |
| Keywords | 0.50-0.90 | Company names, addresses, domains |
| Template | 0.40-1.00 | Visual logo/header matching |
| Hybrid | 0.90+ | Multiple methods agree |

## Adding New Suppliers

Edit `classifier.py` and add to `SUPPLIERS` dict:

```python
'newsupplier': SupplierProfile(
    name='newsupplier',
    display_name='New Supplier Lda',
    nif='123456789',  # Portuguese tax ID
    keywords=['newsupplier', 'unique', 'keywords'],
    header_region=(0, 0, 300, 150),  # Logo region for template matching
),
```

## ScanSnap Integration with Google Drive

The classifier integrates with ScanSnap via Google Drive using rclone. ScanSnap saves scans to Google Drive, rclone mounts the drive locally, and the classifier processes files directly.

### Drive authentication: use the OWNER's OAuth token

**Google no longer lets service accounts create files in a personal My Drive**
(`403 storageQuotaExceeded`) — a service-account mount can move/rename PDFs but
every NEW file (the `EXTRACTED/*.json` artifacts) fails to upload and rots in
the VFS cache. Production therefore authenticates as the Drive **owner**:

1. On any machine with a browser: `rclone authorize "drive"` (log in as the
   account that owns ScanSnap, e.g. info@…) and copy the token JSON.
2. On the VPS, write `/home/invclassificator/.config/rclone/rclone.conf`:
   ```ini
   [gdrive]
   type = drive
   scope = drive
   token = {"access_token":"...","refresh_token":"...",...}
   ```
   then `systemctl restart rclone-gdrive-invclassificator`.

`deploy.sh` **never overwrites a token config** with the service-account one,
and only adds `--drive-shared-with-me` to the mount unit for service-account
setups (the owner sees ScanSnap in its own My Drive; the flag would hide it).
The legacy service-account setup (`drivek.json`) still works read/move-only:

5. **Create systemd service for auto-mount** (`~/.config/systemd/user/rclone-gdrive.service`):
   ```ini
   [Unit]
   Description=rclone mount for Google Drive
   After=network-online.target

   [Service]
   Type=notify
   ExecStartPre=/bin/mkdir -p %h/GoogleDrive
   ExecStart=/usr/bin/rclone mount gdrive: %h/GoogleDrive \
       --drive-shared-with-me \
       --vfs-cache-mode full \
       --vfs-cache-max-age 1h \
       --poll-interval 30s
   ExecStop=/bin/fusermount -u %h/GoogleDrive
   Restart=on-failure

   [Install]
   WantedBy=default.target
   ```

6. **Enable and start**:
   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now rclone-gdrive.service
   loginctl enable-linger $USER  # Auto-start on boot
   ```

### Process invoices from Google Drive

```bash
# Dry run (preview)
python classifier.py process ~/GoogleDrive/ScanSnap --dry-run

# Process, move and drain (extraction + Odoo)
python classifier.py process ~/GoogleDrive/ScanSnap
```

### Alternative: Manual mount (without systemd)

```bash
rclone mount gdrive: ~/GoogleDrive --drive-shared-with-me --vfs-cache-mode full --daemon
```

## Automatic Processing (Systemd Timer)

The classifier can run automatically via a systemd timer, processing new files as they appear in Google Drive.

### Setup

1. **Timer and service files** are in `~/.config/systemd/user/`:
   - `invoice-classifier.timer` - Runs every N minutes
   - `invoice-classifier.service` - Executes the processing script

2. **Enable and start**:
   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now invoice-classifier.timer
   ```

3. **Check status**:
   ```bash
   systemctl --user list-timers invoice-classifier.timer
   journalctl --user -t invoice-classifier -f  # Watch logs
   ```

4. **Change interval**: Edit the timer file and reload:
   ```bash
   # Edit OnUnitActiveSec in ~/.config/systemd/user/invoice-classifier.timer
   systemctl --user daemon-reload
   ```

### Monitored Folders

The auto-processor monitors:
- `~/GoogleDrive/ScanSnap/` - Main invoice folder
- `~/GoogleDrive/ScanSnap/Receipts/` - Receipts subfolder

Each folder has its own `INTEGRATED/` and `REVIEW/` subfolders for output, and the extraction queue is drained on every run even when neither folder has new PDFs.

## Dependencies

- **pymupdf** + **zxing-cpp**: PDF rendering and fiscal QR decoding
- **opencv-contrib-python-headless**: Image processing + WeChat QR CNN fallback
- **anthropic** + **pydantic**: Claude extraction with a typed schema
- **pdf2image** / **pytesseract**: OCR fallback pipeline
- **scikit-image**: Template matching (SSIM)

System requirements:
- **poppler-utils**: PDF rendering (`pdftoppm`)
- **tesseract-ocr**: OCR engine
- **tesseract-ocr-por**: Portuguese language pack

## Acceptance test (manual)

1. Copy 3-5 PDFs from the reserved QA test set into a scratch folder.
2. `python classifier.py process /path/to/scratch --dry-run` — verify intended
   actions in the log (no moves, no API calls).
3. `python classifier.py process /path/to/scratch` — verify: files land in
   INTEGRATED/YYYY/MM/, EXTRACTED/*.json written, Odoo drafts created,
   `sqlite3 state.db "SELECT id,status,supplier_key FROM files"` shows 'sent'.
4. Re-copy one of the same PDFs and re-run: it must land in Duplicados/ with
   status 'duplicate'.
