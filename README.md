# holeinone_microservices

Back-office automation services for the **Hole In One** bar, built around the company's Odoo ERP. The main service is the invoice classification pipeline; the `tools/` folder holds one-off scripts that maintain data in Odoo.

## Layout

| Path | What it is |
|---|---|
| `invoice_classification/` | Production service. Watches the ScanSnap folder on Google Drive, identifies each scanned PDF by its Portuguese fiscal QR code, extracts line items with Claude, validates against the QR, and delivers draft supplier bills to Odoo. Has its own detailed [README](invoice_classification/README.md) with deployment and operations |
| `tools/` | Owner-run maintenance scripts against Odoo via XML-RPC (see below) |
| `docs/superpowers/specs/` | Design documents for each feature (invoice classification v2, supplier categories, product matching, monthly reconciliation, order automation) |
| `docs/superpowers/plans/` | Step-by-step implementation plans derived from the specs |
| `.worktrees/` | Local git worktrees used during feature work (ignored) |

## Tools

All scripts are **dry-run by default** and only write when `--apply` is passed. They authenticate with an Odoo login and an API key read from a file.

| Script | Purpose |
|---|---|
| `seed_partner_categories.py` | One-time seed of supplier categories (`beverage`, `stock`, `resale_food`, `expense`, `makro`) into `import.ocr.match.partner`. Resolves partners by NIF before falling back to name matching, then recomputes `invoice_type` on pending invoices. Never touches done records |
| `partner_categories.py` | The vendor → category mapping used by the seed script. Edit here when a supplier is reclassified |
| `backfill_at_code.py` | Backfills the ATCUD (`at_code`) onto existing `import.ocr.invoice` records from a `{md5: atcud}` JSON map built from the `EXTRACTED/` artifacts. Records that already have a code are skipped |

Example:

```bash
cd tools
python3 seed_partner_categories.py --url https://odoo.example.com --db holeinone \
    --login user@example.com --keyfile ~/odoo_key.txt          # preview
python3 seed_partner_categories.py ... --apply                  # write
```

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r invoice_classification/requirements.txt
pytest tools invoice_classification/tests
```

The pipeline's own setup (Tesseract, poppler, rclone, systemd timer, VPS deploy) is documented in `invoice_classification/README.md`.

## Related repositories

- `../QA_Faturas` — human review queue for invoices the pipeline holds back; communicates through the `EXTRACTED/` and `APPROVED/` folders on Drive
- `../claudeprojects/verifica_faturas` — cross-check of e-Fatura exports against scanned PDFs

## Conventions

- Commit messages: `[ADD|FIX|MOD|IMP] <area>: <summary>`.
- Features start with a spec in `docs/superpowers/specs/`, then a plan, then TDD implementation.
- `config.json`, `drivek.json`, `state.db` and API keys are never committed.
