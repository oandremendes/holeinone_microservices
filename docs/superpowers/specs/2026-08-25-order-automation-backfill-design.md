# Order automation (hio_automate_orders): backfill hardening — design

Date: 2026-08-25
Status: **spec written; awaiting owner review. Implementation not started.**
Repo: `addons-hio/hio_automate_orders` (+ small touches in
`hio_sales_import` if SO dating needs it). Local-only until the owner
deploys.

## Context (verified 2026-08-25 on prod snapshot)

`hio_automate_orders` is a historical replay engine: per day, it turns the
day's OCR invoices into confirmed POs+receipts, the day's POS sales import
into one SO, runs MOs from BoMs (brand-substitution via `key_product_id`),
and forces deliveries with shortage ledgers. It has **never run**: 0
automation records, 0 SOs, 0 MOs, 1 test PO — while 281 daily sales
imports (2025-02-15 → 2026-02-20, all draft) and 1 462 OCR invoices wait.
102 BoMs exist; 1 has a key-product trigger. The module has no tests.

## Owner decisions (2026-08-25)

1. The month-level reconciliation gate (100% beverage matched for every
   month in range) and the all-invoices-matched day check are **hard
   insurance that all stock is loaded before executing** — they stay
   exactly as strict. The work goes into making their inputs satisfiable
   (mapping, recheck), never into weakening them.
2. Every lifecycle step must be **operable over XML-RPC**, so the full
   2025 replay can be dress-rehearsed on a snapshot copy before deploying.

## Fix list

- **F1 — stock integrity (critical).** Remove every force-state fallback:
  no `stock.move.write({'state': 'done'})`, no
  `mrp.production.write({'state': 'done'})`, no `mo.state = 'draft'` BoM
  hack. If `button_mark_done`/`button_validate` returns a wizard or leaves
  the record unfinished, the day FAILS with a precise error naming the
  document. Forced consumption/delivery happens only through Odoo's own
  paths (move lines with explicit quantities + `skip_consumption`/
  `skip_backorder` context). BoM switching reuses Odoo's supported flow
  (unlink+recreate the MO, or `action_update_bom` equivalent) instead of
  state surgery.
- **F2 — chunked execution.** `action_process` no longer loops the whole
  range in one transaction. New `process_next_days(batch=7)` processes up
  to N pending day-lines and commits per day (savepoint per day; a day is
  atomic). Repeated calls advance until done. `log_text` string-append is
  replaced by a `hio.automate.orders.log` one2many (day, level, message)
  — no O(n²) rewrites, readable over RPC.
- **F3 — dating (backdate everywhere).** POs already inherit the invoice
  emission date. The sales leg must match: SO `date_order` = import date
  (set in `_create_sales_order`, before confirm, so
  `sh_sale_backdate` propagates), MOs dated the day, delivery
  `date_done` the day. Company backdate toggles for sale/MRP verified ON
  as part of rollout. Acceptance: after a rehearsal, no
  SO/MO/picking/valuation layer dated at run time.
- **F4 — gate stays; add the missing month guard.** Keep both hard checks
  verbatim. Add one omission: the gate must also fail on months in range
  with **zero reconciliation lines for a date that has invoices** (today a
  month record missing entirely is caught, but an uploaded-empty month
  passes). Prerequisites that make the gate satisfiable are sequenced in
  Rollout, not coded around.
- **F5 — all sales imports of the day.** `_create_sales_order` drops
  `limit=1`: every `import.hio.sale` of the date is processed; more than
  one is logged, not skipped.
- **F6 — BoM trigger sufficiency.** Key-product selection requires
  `free_qty >= required component qty` for the MO quantity, not `> 0`.
- **F7 — overlap guard.** SQL/api constraint: two non-done automations
  cannot have overlapping date ranges; a processed day-line for a date
  refuses re-creation in another automation.
- **F8 — XML-RPC operability.** The whole lifecycle via public model
  methods, no UI dependency:
  - `create({'date_from', 'date_to', 'force_delivery', 'force_manufacture'})`
  - `action_validate()` → creates day lines (raises with the gate message)
  - `process_next_days(batch=7)` → `{'processed': n, 'remaining': m,
    'state': …, 'last_error': …}` (returns, never raises, so a driver
    script can loop)
  - progress/log readable via `read`/`search_read` on the automation, its
    lines and its log model; shortage ledgers likewise.
  - `action_check_reconciliation` returns its report string instead of
    raising `UserError`.
- **F9 — tests.** The module gets its first test suite: gate blocks on
  incomplete month; day fails loudly on a non-matched invoice; PO/SO/MO/
  delivery happy path on fixtures; F1 (wizard leftover ⇒ day error, no
  state writes); F3 dates; F5 multiple imports; F7 overlap.

## Dress rehearsal (2025 on a snapshot copy — before any deploy)

1. `createdb -T holeinone_20260824 test_replay`; start local odoo on it
   (`--max-cron-threads=0`, throwaway HTTP port); create a throwaway API
   key for a local user via `odoo-bin shell` (the prod key does not and
   must not work here).
2. Drive everything over XML-RPC with a driver script in the session
   scratchpad: create automation for a **1-week** 2025 window with 100%
   beverage months (2025-02…) → validate → loop `process_next_days` →
   read logs/ledgers. Then a full month; then all satisfiable 2025.
3. Acceptance checks (SQL, scripted):
   - integrity: every `done` stock move has move lines summing to its
     quantity; quants reconcile with the move ledger; no MO/move reached
     `done` outside Odoo's own methods (spot-check via valuation layers).
   - dating: all documents and `stock.valuation.layer`s dated inside the
     replay window.
   - counts: 1 PO per processed invoice, SOs per import, shortage ledger
     rows == forced negatives.
   - gate: a range including 2025-01 (0% beverage) refuses to validate.
4. Only after the rehearsal passes: deploy, run prerequisites, replay on
   prod with the same driver, chunked, month by month, stock count at the
   end.

## Rollout order (prod, after deploy)

1. Prerequisites that satisfy the insurance gate: category seed +
   product mapping (purchase ~625 pending; sales-side mapping across the
   281 imports), `at_code` backfill, reconciliation recheck, resolve
   2025-01 (match it or the replay range starts at 2025-02).
2. Replay 2025-02 → present, month by month, shortage review after each.
3. Physical stock count to true up; then decide phase 2.

## Out of scope (phase 2, separate spec)

The go-forward daily automation (cron: yesterday's sales → SO+MO+
delivery). Purchases already flow day-of-scan via the pipeline + NIF
safeguard; the PO leg of this module is then redundant for new days.

## Decision log

- 2026-08-25: spec written after code+data study and owner rulings (hard
  gate = stock-loading insurance; XML-RPC operability for a 2025
  snapshot rehearsal before deploy).
