# Order Automation Backfill Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `hio_automate_orders` safe to run — kill switch (off by
default), age-based insurance gate, no stock-corrupting fallbacks, chunked
XML-RPC-drivable execution, correct dating and category handling — then
dress-rehearse the 2025 replay on a snapshot copy.

**Architecture:** All changes inside `hio_automate_orders` (Odoo 19,
local dev env `~/odoo19`). The orchestrator (`hio.automate.orders`) gains
the kill switch, the age-based gate and `process_next_days`; the day line
(`hio.automate.orders.line`) loses every force-state write and gains
category-aware PO processing; a new `hio.automate.orders.log` model
replaces the O(n²) text log. A scratchpad XML-RPC driver runs the
rehearsal against a local server on a snapshot copy.

**Tech Stack:** Odoo 19, Python 3.12, XML-RPC, psql.

**Spec:** `docs/superpowers/specs/2026-08-25-order-automation-backfill-design.md`

## Global Constraints

- LOCAL ONLY until the owner deploys. Never touch a DB named `holeinone`.
  The prod XML-RPC key is revoked — no prod calls in this plan at all.
- Odoo test command (from `~/odoo19`), used at every test step:
  `psql -d postgres -t -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='test_hio_pm'" >/dev/null; dropdb --if-exists test_hio_pm; venv/bin/python odoo/odoo-bin -c odoo.conf -d test_hio_pm -i hio_purchase_management,hio_automate_orders --test-tags /hio_automate_orders --stop-after-init --http-port=8071`
  Success = `0 failed, 0 error(s)`. At the end of the plan also rerun
  `--test-tags /hio_purchase_management` (must stay green).
- Kill switch = the rolling `ir.cron` ships `active=False` (noupdate);
  manual/XML-RPC operation is always allowed. Gate horizon:
  `hio_automate_orders.gate_horizon_days`, default `42`.
- Stock-flow categories are exactly `('beverage', 'makro', 'stock',
  'resale_food')` (spec 2026-08-25 categories; `expense` never creates a
  PO here).
- Commit style `[TAG] hio_automate_orders: summary` + Claude trailer.
- Test classes extend `TestHioPurchaseCommon` from
  `odoo.addons.hio_purchase_management.tests.common` (partners, products,
  taxes, match rows already set up); tag them
  `@tagged('post_install', '-at_install')`.

---

### Task 1: Test scaffolding + rolling cron shipped inactive (kill switch)

**Files:**
- Create: `~/odoo19/addons-hio/hio_automate_orders/tests/__init__.py`
- Create: `~/odoo19/addons-hio/hio_automate_orders/tests/common.py`
- Create: `~/odoo19/addons-hio/hio_automate_orders/tests/test_gate.py`
- Create: `~/odoo19/addons-hio/hio_automate_orders/data/ir_cron.xml`
- Modify: `~/odoo19/addons-hio/hio_automate_orders/models/hio_automate_orders.py` (add `cron_rolling_replay`)
- Modify: `~/odoo19/addons-hio/hio_automate_orders/__manifest__.py` (version `19.0.1.0.0` → `19.0.2.0.0`, data entry)

**Interfaces:**
- Produces: `ReplayCase` (test base with `set_horizon()` and
  `make_automation(days_ago_from, days_ago_to, **kw)` helpers); ir.cron
  `hio_automate_orders.ir_cron_rolling_replay` (active=False, noupdate)
  calling `model.cron_rolling_replay()` — the method builds/advances one
  rolling automation over the horizon window (yesterday backwards, only
  days no automation covers) and processes it. Later tasks' tests build
  on `ReplayCase`.

- [ ] **Step 1: Write the scaffolding and the failing tests**

```python
# tests/__init__.py
from . import test_gate
```

```python
# tests/common.py
from datetime import date, timedelta

from odoo.tests import tagged
from odoo.addons.hio_purchase_management.tests.common import TestHioPurchaseCommon


class ReplayCase(TestHioPurchaseCommon):
    """Base for hio_automate_orders tests."""

    def set_horizon(self, horizon_days):
        self.env['ir.config_parameter'].sudo().set_param(
            'hio_automate_orders.gate_horizon_days', str(horizon_days))

    def make_automation(self, days_ago_from, days_ago_to, **kw):
        """Automation whose range is expressed relative to today, because
        the age-based gate compares against today."""
        today = date.today()
        vals = {
            'date_from': today - timedelta(days=days_ago_from),
            'date_to': today - timedelta(days=days_ago_to),
        }
        vals.update(kw)
        return self.env['hio.automate.orders'].create(vals)
```

```python
# tests/test_gate.py
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import ReplayCase


@tagged('post_install', '-at_install')
class TestKillSwitch(ReplayCase):

    def test_rolling_cron_ships_inactive(self):
        cron = self.env.ref('hio_automate_orders.ir_cron_rolling_replay')
        self.assertFalse(cron.active)

    def test_validate_works_without_activation(self):
        # manual/XML-RPC operation is always allowed (rehearsal needs it)
        auto = self.make_automation(3, 1)   # young days: gate-exempt (Task 2)
        auto.action_validate()
        self.assertEqual(len(auto.line_ids), 3)
```

- [ ] **Step 2: Run tests to verify they fail**

Run the Odoo test command. Expected: `test_rolling_cron_ships_inactive`
ERRORS (no cron xml id yet); `test_validate_works_without_activation`
may fail on the gate (fixed by Task 2's age rule; if it fails here only
for that reason, note it and continue — it is Task 2's red test).

- [ ] **Step 3: Implement the inactive cron**

`data/ir_cron.xml`:

```xml
<odoo noupdate="1">
    <record id="ir_cron_rolling_replay" model="ir.cron">
        <field name="name">HIO: rolling order replay (daily)</field>
        <field name="model_id" ref="model_hio_automate_orders"/>
        <field name="code">model.cron_rolling_replay()</field>
        <field name="interval_number">1</field>
        <field name="interval_type">days</field>
        <field name="active" eval="False"/>
    </record>
</odoo>
```

In `models/hio_automate_orders.py`:

```python
    @api.model
    def cron_rolling_replay(self):
        """Daily rolling execution — THE automation the kill switch
        governs; its cron ships inactive. Covers yesterday backwards
        within the horizon, only days no automation already covers."""
        from datetime import timedelta
        yesterday = fields.Date.today() - timedelta(days=1)
        start = yesterday  # Task 2 widens this to self._gate_cutoff()
        covered = self.search([
            ('date_to', '>=', start), ('date_from', '<=', yesterday)])
        if covered:
            start = max(start, max(covered.mapped('date_to'))
                        + timedelta(days=1))
        if start > yesterday:
            return True
        auto = self.create({'date_from': start, 'date_to': yesterday})
        auto.action_validate()
        auto.action_process()  # Task 4 swaps this to process_next_days
        return True
```

Register the data file in `__manifest__.py` (`'data': [...,
'data/ir_cron.xml']`) and set `'version': '19.0.2.0.0',`.

- [ ] **Step 4: Run tests**

Expected: `test_rolling_cron_ships_inactive` PASSES.
(`test_validate_works_without_activation` passes only after Task 2 —
acceptable interim state; do NOT weaken anything to force it green.)

- [ ] **Step 5: Commit**

```bash
cd ~/odoo19/addons-hio && git add hio_automate_orders && git commit -m "[ADD] hio_automate_orders: kill switch (disabled by default) + test scaffolding"
```

---

### Task 2: Age-based insurance gate (F4)

**Files:**
- Modify: `~/odoo19/addons-hio/hio_automate_orders/models/hio_automate_orders.py` (`_compute_beverage_reconciliation`, `action_validate`)
- Modify: `~/odoo19/addons-hio/hio_automate_orders/models/hio_automate_orders_line.py` (new field `gate_exempt`)
- Modify: `~/odoo19/addons-hio/hio_automate_orders/views/hio_automate_orders_views.xml` (show `gate_exempt` in the line list)
- Test: `tests/test_gate.py`

**Interfaces:**
- Consumes: `ReplayCase`, kill switch (Task 1).
- Produces: `HioAutomateOrders._gate_cutoff()` → `date` (today −
  horizon); day lines carry `gate_exempt: bool`; the month gate only
  covers months containing at least one non-exempt day and also fails on
  a month whose reconciliation has zero lines while OCR invoices exist in
  it.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_gate.py`)

```python
@tagged('post_install', '-at_install')
class TestAgeBasedGate(ReplayCase):

    def _old_range(self):
        # 80..78 days ago: solidly beyond the 42-day horizon
        return self.make_automation(80, 78)

    def test_young_days_are_exempt(self):
        auto = self.make_automation(3, 1)
        auto.action_validate()
        self.assertTrue(all(auto.line_ids.mapped('gate_exempt')))

    def test_old_days_without_reconciliation_block(self):
        auto = self._old_range()
        with self.assertRaisesRegex(UserError, 'reconciliation'):
            auto.action_validate()

    def test_horizon_zero_gates_everything(self):
        self.set_horizon(0)
        auto = self.make_automation(3, 1)
        with self.assertRaisesRegex(UserError, 'reconciliation'):
            auto.action_validate()

    def test_old_days_pass_with_full_beverage_match(self):
        auto = self._old_range()
        d = auto.date_from
        recon = self.create_monthly_reconciliation(
            month=str(d.month), year=d.year)
        line = self.create_reconciliation_line(
            recon, invoice_number='FT GATE/1', at_code='AT-GATE-1')
        inv = self.create_ocr_invoice(
            partner_name='Test Beverage Supplier', invoice_type='beverage',
            origin='claude', status='matched', emission_date=d,
            invoice_number='FT GATE/1')
        line.write({'match_status': 'matched', 'ocr_invoice_id': inv.id})
        recon._compute_statistics()
        auto.action_validate()
        self.assertFalse(auto.line_ids[0].gate_exempt)

    def test_empty_month_with_invoices_blocks(self):
        auto = self._old_range()
        d = auto.date_from
        self.create_monthly_reconciliation(month=str(d.month), year=d.year)
        # reconciliation exists but has ZERO lines, while an invoice exists
        self.create_ocr_invoice(
            partner_name='Test Beverage Supplier', invoice_type='beverage',
            origin='claude', status='matched', emission_date=d,
            invoice_number='FT EMPTY/1')
        with self.assertRaisesRegex(UserError, 'reconciliation'):
            auto.action_validate()
```

Note: `create_monthly_reconciliation`/`create_reconciliation_line` come
from `TestHioPurchaseCommon`. If `_compute_statistics` needs no manual
call (stored compute), drop that line. If the beverage percentage needs
`is_beverage_invoice` on the line, set `line.is_beverage_invoice = True`
— read `_compute_statistics` in
`hio_purchase_management/models/invoice_reconciliation.py:82` first and
adapt the fixture so `beverage_match_percentage` reaches 1.0.

- [ ] **Step 2: Run tests to verify the new ones fail**

Expected: `gate_exempt` unknown field; young/exempt tests fail.

- [ ] **Step 3: Implement**

`models/hio_automate_orders_line.py` — add near the other fields:

```python
    gate_exempt = fields.Boolean(
        string='Gate Exempt', readonly=True,
        help="Day is younger than the e-Fatura horizon: the 100% beverage "
             "reconciliation insurance does not apply; the per-invoice QR "
             "buyer-NIF safeguard and the post-horizon recheck cover it.")
```

`models/hio_automate_orders.py`:

```python
    def _gate_cutoff(self):
        from datetime import timedelta
        horizon = int(self.env['ir.config_parameter'].sudo().get_param(
            'hio_automate_orders.gate_horizon_days', '42'))
        return fields.Date.today() - timedelta(days=horizon)
```

Rework `_compute_beverage_reconciliation`: iterate months as today, but a
month participates in the gate ONLY if it contains at least one day of
the range with `day <= cutoff`. For each gated month keep the existing
missing/incomplete checks and ADD: if the month record exists but has no
`line_ids` while `import.ocr.invoice` has records with `emission_date`
inside (month ∩ range ∩ ≤cutoff), report it as
`f"{y}-{m:02d} uploaded but empty (invoices exist)"` in
`incomplete_months`. If NO month is gated (whole range young), set
`beverage_reconciliation_ok = True` with message
`"All days inside the e-Fatura horizon — gate exempt (rolling mode)"`.

Rework `action_validate`: after the existing
checks, create lines with the flag:

```python
        cutoff = self._gate_cutoff()
        current_date = self.date_from
        while current_date <= self.date_to:
            self.env['hio.automate.orders.line'].create({
                'automation_id': self.id,
                'date': current_date,
                'state': 'pending',
                'gate_exempt': current_date > cutoff,
            })
            current_date += timedelta(days=1)
```

View: add `<field name="gate_exempt"/>` to the day-line list in
`hio_automate_orders_views.xml`.

- [ ] **Step 4: Run tests** — all Task 1+2 tests green.

- [ ] **Step 5: Commit**

```bash
cd ~/odoo19/addons-hio && git add hio_automate_orders && git commit -m "[ADD] hio_automate_orders: age-based insurance gate (42-day horizon, gate_exempt lines, empty-month guard)"
```

---

### Task 3: Category-aware PO step + emission-date report (F10)

**Files:**
- Modify: `~/odoo19/addons-hio/hio_automate_orders/models/hio_automate_orders_line.py` (`_process_purchase_orders` domain)
- Modify: `~/odoo19/addons-hio/hio_automate_orders/models/hio_automate_orders.py` (`action_validate` reports date-less invoices)
- Test: `tests/test_replay_day.py` (new; add `from . import test_replay_day` to `tests/__init__.py`)

**Interfaces:**
- Consumes: `ReplayCase`; stock-flow category tuple from Global Constraints.
- Produces: `_process_purchase_orders` only touches stock-flow invoices;
  `action_validate` logs `WARNING` for invoices in range with no
  `emission_date`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_replay_day.py
from odoo.tests import tagged

from .common import ReplayCase


@tagged('post_install', '-at_install')
class TestReplayDay(ReplayCase):

    def test_expense_invoice_creates_no_po(self):
        auto = self.make_automation(3, 3)
        auto.action_validate()
        line = auto.line_ids[0]
        self.create_ocr_invoice(
            partner_name='Pizzahut', invoice_type='expense',
            origin='claude', status='matched', emission_date=line.date,
            invoice_number='FS EXP/1')
        line._process_purchase_orders()
        self.assertEqual(line.po_count, 0)

    def test_dateless_invoice_reported_at_validate(self):
        inv = self.create_ocr_invoice(
            partner_name='Test Beverage Supplier', invoice_type='beverage',
            origin='claude', status='matched',
            invoice_number='FT NODATE/1')
        inv.emission_date = False
        auto = self.make_automation(3, 1)
        auto.action_validate()
        self.assertIn('emission_date', auto.log_text or '')
```

- [ ] **Step 2: Run to verify both fail** (first: a PO gets created via
`action_process_invoice` on the expense record — exactly the bug; second:
no report yet).

- [ ] **Step 3: Implement**

`_process_purchase_orders` and `_validate_ocr_invoices` PO-side domain
(only the PO search — the all-matched day check keeps covering every
category):

```python
        STOCK_FLOW = ('beverage', 'makro', 'stock', 'resale_food')
        invoices = OcrInvoice.search([
            ('emission_date', '=', self.date),
            ('status', '=', 'matched'),
            ('invoice_type', 'in', STOCK_FLOW),
        ])
```

In `action_validate`, before creating lines:

```python
        dateless = self.env['import.ocr.invoice'].search_count([
            ('emission_date', '=', False),
            ('status', 'not in', ('done', 'donewarning')),
        ])
        if dateless:
            self._add_log(
                f"{dateless} invoice(s) without emission_date can never be "
                "picked up by any day — fix their dates before relying on "
                "this replay.", 'WARNING')
```

- [ ] **Step 4: Run tests** — green.

- [ ] **Step 5: Commit**

```bash
cd ~/odoo19/addons-hio && git add hio_automate_orders && git commit -m "[FIX] hio_automate_orders: PO step is category-aware (expense never becomes a PO); date-less invoices reported"
```

---

### Task 4: Chunked execution + log model (F2, F8)

**Files:**
- Create: `~/odoo19/addons-hio/hio_automate_orders/models/hio_automate_orders_log.py` (+ import in `models/__init__.py`)
- Modify: `~/odoo19/addons-hio/hio_automate_orders/models/hio_automate_orders.py` (`_add_log`, new `process_next_days`, `action_process` wrapper, `action_check_reconciliation` returns string)
- Modify: `~/odoo19/addons-hio/hio_automate_orders/security/ir.model.access.csv` (access line for the log model)
- Modify: `~/odoo19/addons-hio/hio_automate_orders/views/hio_automate_orders_views.xml` (log tab reads the one2many)
- Test: `tests/test_process_chunked.py` (add to `tests/__init__.py`)

**Interfaces:**
- Produces: `hio.automate.orders.log` (`automation_id`, `date`, `level`,
  `message`, `create_date`); `process_next_days(batch=7)` →
  `{'processed': int, 'remaining': int, 'state': str, 'failed_day':
  str|False, 'error': str|False}` — NEVER raises for a day failure;
  `log_text` kept as a non-stored compute over the log lines so old
  views/tests keep working.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_process_chunked.py
from odoo.tests import tagged

from .common import ReplayCase


@tagged('post_install', '-at_install')
class TestChunkedProcess(ReplayCase):

    def _validated(self, n_days=5):
        auto = self.make_automation(n_days, 1)
        auto.action_validate()
        return auto

    def test_batch_processes_only_n(self):
        auto = self._validated(5)
        res = auto.process_next_days(batch=2)
        self.assertEqual(res['processed'], 2)
        self.assertEqual(res['remaining'], 3)
        self.assertEqual(
            len(auto.line_ids.filtered(lambda l: l.state == 'done')), 2)

    def test_runs_to_completion(self):
        auto = self._validated(3)
        while True:
            res = auto.process_next_days(batch=2)
            if res['remaining'] == 0 or res['error']:
                break
        self.assertEqual(auto.state, 'done')

    def test_day_error_is_returned_not_raised(self):
        auto = self._validated(2)
        # an unprocessed draft invoice on day 1 makes _validate_ocr_invoices fail
        self.create_ocr_invoice(
            partner_name='Test Beverage Supplier', invoice_type='beverage',
            origin='claude', status='draft', emission_date=auto.date_from,
            invoice_number='FT BLOCK/1')
        res = auto.process_next_days(batch=5)
        self.assertTrue(res['error'])
        self.assertEqual(res['failed_day'], str(auto.date_from))
        self.assertEqual(auto.state, 'error')
        line = auto.line_ids.sorted('date')[0]
        self.assertEqual(line.state, 'error')
        self.assertIn('FT BLOCK/1', line.error_message)

    def test_log_lines_recorded(self):
        auto = self._validated(1)
        auto.process_next_days(batch=1)
        self.assertTrue(auto.log_ids)
        self.assertIn('Starting', auto.log_text)
```

- [ ] **Step 2: Run to verify they fail** (`process_next_days` missing).

- [ ] **Step 3: Implement**

```python
# models/hio_automate_orders_log.py
from odoo import models, fields


class HioAutomateOrdersLog(models.Model):
    _name = 'hio.automate.orders.log'
    _description = 'Order Automation Log Line'
    _order = 'id'

    automation_id = fields.Many2one('hio.automate.orders', required=True,
                                    ondelete='cascade', index=True)
    date = fields.Date(string='Replay Date')
    level = fields.Selection([('INFO', 'Info'), ('WARNING', 'Warning'),
                              ('ERROR', 'Error')], default='INFO')
    message = fields.Text(required=True)
```

Access line (`security/ir.model.access.csv`):
```
access_hio_automate_orders_log,hio.automate.orders.log,model_hio_automate_orders_log,base.group_user,1,1,1,1
```

In `hio_automate_orders.py`:
- `log_ids = fields.One2many('hio.automate.orders.log', 'automation_id')`
- `log_text` becomes `fields.Text(compute='_compute_log_text')` joining
  `f"[{l.create_date}] {l.level}: {l.message}"` lines.
- `_add_log(message, level='INFO', date=False)` creates a log row (and
  keeps the `_logger` call).
- The line model's `_log` passes its `self.date` through.

```python
    def process_next_days(self, batch=7):
        """Process up to `batch` pending day-lines. Returns a progress
        dict and NEVER raises on a day failure — XML-RPC drivers loop on
        it. Each day runs in its own savepoint; on failure the day rolls
        back, the line records the error and the automation stops in
        'error' until fixed + resumed."""
        self.ensure_one()
        if not self.line_ids:
            self.action_validate()
        self.state = 'processing'
        processed = 0
        error = failed_day = False
        for line in self.line_ids.sorted('date'):
            if line.state == 'done':
                continue
            if processed >= batch:
                break
            self._add_log(f"Processing {line.date}", date=line.date)
            try:
                with self.env.cr.savepoint():
                    line.state = 'processing'
                    line.process_day()
                    line.state = 'done'
                processed += 1
            except Exception as e:
                line.state = 'error'
                line.error_message = str(e)
                self._add_log(str(e), 'ERROR', date=line.date)
                error, failed_day = str(e), str(line.date)
                break
        remaining = len(self.line_ids.filtered(
            lambda l: l.state not in ('done',)))
        if error:
            self.state = 'error'
        elif remaining == 0:
            self.state = 'done'
        return {'processed': processed, 'remaining': remaining,
                'state': self.state, 'failed_day': failed_day,
                'error': error}
```

- `action_process` becomes: `res = self.process_next_days(batch=7)` and
  raises `UserError` with `res['error']` when set (UI path keeps its
  error dialog; RPC drivers call `process_next_days` directly).
- `action_resume`: reset the errored line to 'pending', state to
  'processing', return `self.process_next_days()`.
- `action_check_reconciliation`: `return message` instead of
  `raise UserError(message)`.
- View: log tab lists `log_ids` (`create_date`, `date`, `level`,
  `message`).

Note on commits: day-atomicity uses savepoints; actual `cr.commit()`
between days is deliberately NOT called so the method stays test-safe —
the RPC driver achieves durability by calling `process_next_days` in
small batches (one transaction per RPC call).

- [ ] **Step 4: Run tests** — green (plus all earlier tasks).

- [ ] **Step 5: Commit**

```bash
cd ~/odoo19/addons-hio && git add hio_automate_orders && git commit -m "[ADD] hio_automate_orders: chunked process_next_days + log model (XML-RPC drivable)"
```

---

### Task 5: Stock integrity — no force-state writes (F1)

**Files:**
- Modify: `~/odoo19/addons-hio/hio_automate_orders/models/hio_automate_orders_line.py` (`_process_manufacturing_orders`, `_switch_mo_bom`)
- Test: `tests/test_integrity.py` (add to `tests/__init__.py`)

**Interfaces:**
- Consumes: nothing new.
- Produces: `_switch_mo_bom(mo, new_bom)` → returns the MO to use
  (cancels the old draft/confirmed MO, creates a fresh one on `new_bom`);
  MO completion failures raise with the MO name; the file contains no
  `write({'state'` and no direct `state =` assignment on stock/MRP
  records.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_integrity.py
from pathlib import Path

from odoo.tests import tagged

from .common import ReplayCase

LINE_MODEL = Path(__file__).resolve().parent.parent / 'models' / 'hio_automate_orders_line.py'


@tagged('post_install', '-at_install')
class TestNoForceStateWrites(ReplayCase):

    def test_no_state_surgery_in_source(self):
        """The one guarantee that never regresses: no direct state writes
        on stock/MRP records anywhere in the day-line model."""
        src = LINE_MODEL.read_text()
        self.assertNotIn("write({'state'", src)
        self.assertNotIn('mo.state =', src)

    def test_switch_mo_bom_recreates(self):
        product = self.env['product.product'].create({
            'name': 'Caipirinha', 'type': 'consu'})
        component = self.env['product.product'].create({
            'name': 'Cachaça', 'type': 'consu'})
        bom1 = self.env['mrp.bom'].create({
            'product_tmpl_id': product.product_tmpl_id.id,
            'product_qty': 1, 'type': 'normal', 'sequence': 1,
            'bom_line_ids': [(0, 0, {'product_id': component.id,
                                     'product_qty': 1})]})
        bom2 = self.env['mrp.bom'].create({
            'product_tmpl_id': product.product_tmpl_id.id,
            'product_qty': 1, 'type': 'normal', 'sequence': 2,
            'bom_line_ids': [(0, 0, {'product_id': component.id,
                                     'product_qty': 2})]})
        mo = self.env['mrp.production'].create({
            'product_id': product.id, 'product_qty': 3, 'bom_id': bom1.id})
        mo.action_confirm()
        new_mo = self.env['hio.automate.orders.line']._switch_mo_bom(mo, bom2)
        self.assertEqual(mo.state, 'cancel')
        self.assertEqual(new_mo.bom_id, bom2)
        self.assertEqual(new_mo.product_qty, 3)
        self.assertNotEqual(new_mo.state, 'draft')  # confirmed
```

(`_switch_mo_bom` becomes a model-level helper — `@api.model`, callable
without a day line — per Task 5 Step 3.)

- [ ] **Step 2: Run to verify failure** (source still contains
`write({'state'`; `_switch_mo_bom` mutates in place and returns None).

- [ ] **Step 3: Implement**

`_switch_mo_bom` — full replacement:

```python
    @api.model
    def _switch_mo_bom(self, mo, new_bom):
        """Replace an MO with a fresh one on `new_bom` (supported path:
        cancel + create + confirm — never state surgery)."""
        if mo.bom_id == new_bom:
            return mo
        vals = {
            'product_id': mo.product_id.id,
            'product_qty': mo.product_qty,
            'bom_id': new_bom.id,
            'origin': mo.origin,
            'date_start': mo.date_start,
            'company_id': mo.company_id.id,
        }
        mo.action_cancel()
        new_mo = self.env['mrp.production'].create(vals)
        new_mo.action_confirm()
        return new_mo
```

In `_process_manufacturing_orders`:
- the BoM-selection phase uses `mo = self._switch_mo_bom(mo, optimal_bom)`
  and works with the returned record (rebuild the `mos` recordset after
  the phase: `mos = mos.filtered(lambda m: m.state != 'cancel') | new_mos`).
- DELETE both force fallback blocks — everywhere the code currently does
  `(mo.move_raw_ids | mo.move_finished_ids).filtered(...).write({'state': 'done'})`
  and `mo.write({'state': 'done', ...})`, replace with:

```python
                            raise UserError(_(
                                "MO %s did not complete cleanly "
                                "(state=%s). Refusing to force stock "
                                "state — fix the MO and resume."
                            ) % (mo.name, mo.state))
```

  The `skip_consumption`/`skip_backorder` context calls and the explicit
  move-line creation stay — those go through Odoo's own engine.

- [ ] **Step 4: Run tests** — green; whole module suite green.

- [ ] **Step 5: Commit**

```bash
cd ~/odoo19/addons-hio && git add hio_automate_orders && git commit -m "[FIX] hio_automate_orders: no force-state writes — MO failures raise; BoM switch recreates the MO"
```

---

### Task 6: Dating, all imports, BoM sufficiency, overlap (F3, F5, F6, F7)

**Files:**
- Modify: `~/odoo19/addons-hio/hio_automate_orders/models/hio_automate_orders_line.py` (`_create_sales_order`, `_get_optimal_bom`; field `so_ids`)
- Modify: `~/odoo19/addons-hio/hio_automate_orders/models/hio_automate_orders.py` (overlap constraint)
- Test: `tests/test_dating_and_guards.py` (add to `tests/__init__.py`)

**Interfaces:**
- Produces: `so_ids` (m2m, replaces single-SO assumption; `so_id` kept as
  the last one for view compat); overlap `@api.constrains`; sufficiency
  rule in `_get_optimal_bom`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_dating_and_guards.py
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import ReplayCase


@tagged('post_install', '-at_install')
class TestGuards(ReplayCase):

    def test_overlapping_automations_refused(self):
        self.make_automation(5, 1)
        with self.assertRaises(ValidationError):
            self.make_automation(3, 2)

    def test_done_automations_do_not_block(self):
        a = self.make_automation(5, 4)
        a.state = 'done'
        self.make_automation(4, 3)   # touches a['date_to']? no: 4..3 vs 5..4 overlap on day 4
        # -> adjust: a covers days 5..4 ago; new covers 3..2 ago (no overlap)

    def test_so_backdated_to_import_date(self):
        self.env.company.backdate_for_sale_order = True
        auto = self.make_automation(3, 3)
        auto.action_validate()
        line = auto.line_ids[0]
        imp = self.env['import.hio.sale'].create({
            'date': line.date, 'state': 'matched'})
        line._create_sales_order()
        for so in line.so_ids:
            self.assertEqual(so.date_order.date(), line.date)
```

Adjust `test_done_automations_do_not_block` to genuinely non-overlapping
ranges and assert no exception. For `test_so_backdated_to_import_date`:
read `import.hio.sale` required fields first
(`hio_sales_import/models/import_hio_sales.py:8-30`) and give the create
whatever minimum it demands; if `action_create_sale_orders` requires
lines, create one `import.hio.sale.line` with a matched product — mirror
an existing `hio_sales_import` test if the module has one; if it has
none, build the minimal line by reading `action_create_sale_orders`
(`:740`). If a truly empty import makes `order_id` stay unset, assert on
the empty `so_ids` case separately and cover the dating rule by calling
the date-setting branch directly.

- [ ] **Step 2: Run to verify failures.**

- [ ] **Step 3: Implement**

- `so_ids = fields.Many2many('sale.order', string='Sales Orders')` on the
  line; `_create_sales_order` drops `limit=1`, loops every import of the
  date, and right after `action_create_sale_orders`:

```python
                if sale_import.order_id:
                    from datetime import datetime, time as dtime
                    sale_import.order_id.date_order = datetime.combine(
                        self.date, dtime.min)
                    self.so_ids |= sale_import.order_id
                    self.so_id = sale_import.order_id
                    ...confirm as today...
```

- `_process_deliveries` / `_process_manufacturing_orders` iterate
  `self.so_ids` instead of `self.so_id` (`origin in so names` for MOs:
  `('origin', 'in', self.so_ids.mapped('name'))`).
- `_get_optimal_bom(product, required_qty, location)` sufficiency:

```python
            line_qty = sum(l.product_qty for l in bom.bom_line_ids
                           if l.product_id == bom.key_product_id)
            needed = line_qty * (required_qty / (bom.product_qty or 1.0))
            if available >= needed and needed > 0:
```

- Overlap constraint on the automation model:

```python
    @api.constrains('date_from', 'date_to')
    def _check_overlap(self):
        for rec in self:
            clash = self.search([
                ('id', '!=', rec.id),
                ('state', '!=', 'done'),
                ('date_from', '<=', rec.date_to),
                ('date_to', '>=', rec.date_from),
                ('company_id', '=', rec.company_id.id),
            ], limit=1)
            if clash:
                raise ValidationError(_(
                    "Range overlaps automation %s (%s → %s).") % (
                    clash.name, clash.date_from, clash.date_to))
```

- [ ] **Step 4: Run tests** — module green.

- [ ] **Step 5: Commit**

```bash
cd ~/odoo19/addons-hio && git add hio_automate_orders && git commit -m "[IMP] hio_automate_orders: SO backdating, all imports per day, BoM sufficiency, overlap guard"
```

---

### Task 7: README + full local verification

**Files:**
- Create: `~/odoo19/addons-hio/hio_automate_orders/README.md`
- Test: whole module + `hio_purchase_management` regression.

- [ ] **Step 1: Write README.md** — document: what the module is (replay
engine), the kill switch and how to enable, the age-based gate + horizon
parameter + `gate_exempt`, the XML-RPC lifecycle (`create` →
`action_validate` → loop `process_next_days(batch)` → read
`log_ids`/ledgers), category-aware PO step, dating via the backdate
module (and the sale/MRP company toggles it needs), the
no-force-state guarantee, and the rollout order from the spec.

- [ ] **Step 2: Run the full module suite** (test command) — expect
`0 failed, 0 error(s)`.

- [ ] **Step 3: Regression** — rerun with
`--test-tags /hio_purchase_management` — must stay green (116 tests).

- [ ] **Step 4: Commit**

```bash
cd ~/odoo19/addons-hio && git add hio_automate_orders && git commit -m "[MOD] hio_automate_orders: README (kill switch, age gate, XML-RPC lifecycle)"
```

---

### Task 8: Dress rehearsal on a snapshot copy (2025 gated + 2026 exempt)

**Files:**
- Create: `<scratchpad>/replay_driver.py` (not committed — session tool)
- Create: `<scratchpad>/replay_checks.sql` (not committed)

- [ ] **Step 1: Stand up the rehearsal DB and server**

```bash
psql -d postgres -t -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('holeinone_20260824','test_replay')" >/dev/null
dropdb --if-exists test_replay && createdb -T holeinone_20260824 test_replay
cd ~/odoo19 && venv/bin/python odoo/odoo-bin -c odoo.conf -d test_replay -u hio_automate_orders --stop-after-init --http-port=8075
venv/bin/python odoo/odoo-bin shell -c odoo.conf -d test_replay --http-port=8075 <<'EOF'
env['res.users'].browse(2).password = 'replay-rehearsal'
env['res.company'].search([]).write({'backdate_for_sale_order': True})
env.cr.commit()
EOF
(venv/bin/python odoo/odoo-bin -c odoo.conf -d test_replay --http-port=8075 --max-cron-threads=0 &)
```

- [ ] **Step 2: Write and run the driver** — `replay_driver.py`
authenticates on `http://localhost:8075` (`admin` login of the snapshot,
password `replay-rehearsal`), then:
1. kill-switch check: `ir.cron` `ir_cron_rolling_replay` is inactive on
   the rehearsal DB (search_read) — the automation cannot self-run.
2. gated path: 1-week window inside a 100%-beverage 2025 month (2025-02
   per snapshot data) → `action_validate` → loop
   `process_next_days(batch=2)` until `remaining == 0` or `error`; print
   every log line and the ledgers.
3. gate negative: a range including 2025-01 → expect validate refusal.
4. exempt path: a recent window (today−7 → today−1) → lines all
   `gate_exempt`; horizon 0 → same range refuses.
Handle `error` results by printing and stopping — an error here is a
FINDING to fix, not to force through.

- [ ] **Step 3: Acceptance checks** — `replay_checks.sql` run via psql:
- integrity: every done move's move-line sum equals its quantity; no done
  MO without finished move lines.
- dating: no PO/SO/picking/`stock_valuation_layer` created by the replay
  dated at run time (all inside their windows).
- counts: POs == stock-flow matched invoices of the window; 0 POs from
  expense; SOs == sales imports of the window; shortage rows == forced
  negatives.

- [ ] **Step 4: Report** — rehearsal findings to the owner: what
processed, what blocked (expected blockers: unmapped products, drafts),
whether the engine held its guarantees. Fixes discovered → new red tests
→ loop. Deploy only after the owner reads the report — and the kill
switch keeps prod inert regardless.
