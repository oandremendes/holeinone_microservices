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

## Owner decisions (2026-08-25, amended after spec review)

1. The month-level reconciliation gate (100% beverage matched) is **hard
   insurance that all stock is loaded before executing** — for the past.
   It is **age-based**: a day older than the e-Fatura horizon (6 weeks,
   configurable `hio_automate_orders.gate_horizon_days` = 42) can only be
   processed when its month passes the 100% beverage gate. Days younger
   than the horizon are **exempt** (Daily/Weekly rolling execution keeps
   stock current); their insurance is the per-invoice QR buyer-NIF
   safeguard already in `hio_purchase_management`, plus the
   post-verification duty below. The all-invoices-of-the-day-matched
   check stays for every day, gated or not.
2. **Post-verification (rolling mode's insurance):** when a
   rolling-processed month crosses the horizon, the reconciliation
   recheck must reach 100% beverage. Anything the e-Fatura reveals as
   missing is scanned and processed late — backdated by the installed
   backdate module — with a compensating stock adjustment when a count
   already absorbed the goods (backdate fixes dates, not quantities).
3. Every lifecycle step must be **operable over XML-RPC**, so the full
   2025 replay can be dress-rehearsed on a snapshot copy before deploying.
4. **Off by default (kill switch).** The automation ships disabled:
   `ir.config_parameter` `hio_automate_orders.enabled` (absent/'False' =
   off). `action_validate` and `process_next_days` refuse with a clear
   message while off — UI and XML-RPC alike. It is turned on explicitly
   («we are ready to go»), after the rehearsal and the prerequisites.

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
  (set in `_create_sales_order` before confirm — standard Odoo resets
  `date_order` to now in `_prepare_confirmation_values`; `sh_sale_backdate`
  overrides that ONLY when the company toggle `backdate_for_sale_order`
  is on — verified for purchase, still UNVERIFIED for sale/MRP), MOs
  dated the day, delivery `date_done` the day. Verifying/enabling the
  sale+MRP toggles is a rollout step and a rehearsal acceptance check:
  no SO/MO/picking/valuation layer dated at run time.
- **F4 — age-based insurance gate.** `action_validate` evaluates per
  day-line against `cutoff = today − gate_horizon_days` (default 42):
  days ≤ cutoff require their month at 100% beverage match **and** fail
  on months with zero reconciliation lines while invoices exist for them
  (today an uploaded-empty month passes); days > cutoff are exempt and
  the automation records them as `gate_exempt` (visible per line, so the
  post-verification duty has an audit trail). One automation may span the
  cutoff: old days gated, young days exempt. The day-level
  all-invoices-matched check applies to every day. Prerequisites that
  make the gate satisfiable are sequenced in Rollout, not coded around.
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
  incomplete old month; young day exempt (age rule, both sides of the
  cutoff in one automation); day fails loudly on a non-matched invoice;
  PO/SO/MO/delivery happy path on fixtures; F1 (wizard leftover ⇒ day
  error, no state writes); F3 dates; F5 multiple imports; F7 overlap;
  F10 (expense invoice ⇒ no PO); kill switch off ⇒ validate/process
  refuse, on ⇒ proceed.
- **F10 — category-aware PO step (found in spec review).** The replay's
  `_process_purchase_orders` currently calls `action_process_invoice` on
  EVERY matched invoice of the day — after the five-category change that
  would turn expense restaurant receipts into purchase orders. It must
  filter to the stock-flow categories (`beverage`, `makro`, `stock`,
  `resale_food`); `expense` invoices only need their 'matched' status for
  the day check (no document until the expense-bill design lands).
  Additionally, invoices without `emission_date` are invisible to every
  day-line — `action_validate` reports any such invoice in range instead
  of silently never replaying it.

## Dress rehearsal (2025 on a snapshot copy — before any deploy)

1. `createdb -T holeinone_20260824 test_replay`; start local odoo on it
   (`--max-cron-threads=0`, throwaway HTTP port); create a throwaway API
   key for a local user via `odoo-bin shell` (the prod key does not and
   must not work here).
2. Drive everything over XML-RPC with a driver script in the session
   scratchpad: create automation for a **1-week** 2025 window with 100%
   beverage months (2025-02…) → validate → loop `process_next_days` →
   read logs/ledgers. Then a full month; then all satisfiable 2025. Also
   rehearse the **exempt path**: a recent window inside the horizon (the
   snapshot has 2026-08 invoices; its sales imports stop at 2026-02, so
   the SO leg is a no-op there — the PO leg and gate exemption are what's
   under test), plus the negative test that the same days WOULD be gated
   with the horizon set to 0.
3. Acceptance checks (SQL, scripted):
   - integrity: every `done` stock move has move lines summing to its
     quantity; quants reconcile with the move ledger; no MO/move reached
     `done` outside Odoo's own methods (spot-check via valuation layers).
   - dating: all documents and `stock.valuation.layer`s dated inside the
     replay window.
   - counts: 1 PO per stock-flow invoice, ZERO POs from expense
     invoices, SOs per import, shortage ledger rows == forced negatives.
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
- 2026-08-25 (review): owner amended the gate to be age-based — exempt
  inside the 6-week e-Fatura horizon (rolling Daily/Weekly execution),
  enforced beyond it — with post-verification when months age past the
  cutoff. Spec review also caught F10: the PO step must be
  category-aware or expense receipts become POs.
