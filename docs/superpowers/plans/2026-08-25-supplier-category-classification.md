# Supplier Category Classification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the supplier's partner record the single source of truth for
`invoice_type` (five categories), retire `ticket`, and stop the webhook/
pipeline guessing — so beverage stock, tracked goods, Plate's resale food
and plain expenses each route to their correct channel automatically.

**Architecture:** Odoo (`hio_purchase_management`) owns the category on
`import.ocr.match.partner.invoice_type` (a dormant field, already present);
the Claude webhook resolves it per vendor at import; a migration retires
`ticket`; the pipeline only adjusts its extraction profile (Plate must stay
itemized). A one-time seed script classifies the ~131 known vendors.

**Tech Stack:** Odoo 19 (local dev env `~/odoo19`), Python 3.12, XML-RPC,
pytest (pipeline repo).

**Spec:** `docs/superpowers/specs/2026-08-25-supplier-category-classification-design.md`

## Global Constraints

- Odoo work is LOCAL ONLY until the owner deploys: develop against
  `~/odoo19`, test DB `test_hio_pm`, snapshot `holeinone_20260824`.
  NEVER run tests against a DB named `holeinone`.
- Odoo test command (from `~/odoo19`):
  `psql -d postgres -t -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='test_hio_pm'" >/dev/null; dropdb --if-exists test_hio_pm; venv/bin/python odoo/odoo-bin -c odoo.conf -d test_hio_pm -i hio_purchase_management --test-tags /hio_purchase_management --stop-after-init --http-port=8071`
  Success = log line `0 failed, 0 error(s) of N tests`.
- Pipeline tests (from `invoice_classification/`): `python3 -m pytest tests/ -q`.
- The XML-RPC key lives ONLY in the session scratchpad
  (`odoo_xmlrpc_key.txt`); scripts take a `--keyfile` path. Never commit
  keys or hardcode them.
- Category values, exactly: `beverage`, `stock`, `resale_food`, `expense`,
  `makro`. `ticket` is retired (migrated to `expense`).
- Reconciliation gate and PO matching stay restricted to
  `('beverage', 'makro')` — do not widen the gate.
- Commit messages use the repo convention `[TAG] module: summary`
  (TAG ∈ ADD/MOD/FIX/IMP) and end with the Claude Co-Authored-By trailer.
- `done`/`donewarning` records are never modified by migrations or seeds.

---

### Task 1: Selections + `ticket` retirement (model, migration, legacy controllers)

**Files:**
- Modify: `~/odoo19/addons-hio/hio_purchase_management/models/import_ocr_invoice.py:182-189` (match.partner selection), `:245-251` (invoice selection), `:1305-1311` (remove `action_process_ticket`)
- Modify: `~/odoo19/addons-hio/hio_purchase_management/controllers/import_docupipe.py:200`
- Modify: `~/odoo19/addons-hio/hio_purchase_management/__manifest__.py:3` (version `19.0.1.4.1` → `19.0.1.5.0`)
- Create: `~/odoo19/addons-hio/hio_purchase_management/migrations/19.0.1.5.0/post-migration.py`
- Modify: `~/odoo19/addons-hio/hio_purchase_management/views/import_ocr_invoice_views.xml:45-49` (remove the Process Ticket button), `:225` (menu domain)
- Test: `~/odoo19/addons-hio/hio_purchase_management/tests/test_invoice_types.py` (new)

**Interfaces:**
- Consumes: `TestHioPurchaseCommon.create_ocr_invoice(partner_name=, invoice_type=, origin=, status=)` from `tests/common.py`.
- Produces: selection values `beverage|stock|resale_food|expense|makro` on
  both models (later tasks rely on `stock` and `resale_food` being valid);
  `ticket` invalid everywhere.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_invoice_types.py
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import TestHioPurchaseCommon


@tagged('post_install', '-at_install')
class TestInvoiceTypeSelections(TestHioPurchaseCommon):

    def test_new_categories_are_valid(self):
        for t in ('beverage', 'stock', 'resale_food', 'expense', 'makro'):
            inv = self.create_ocr_invoice(
                partner_name='Any Vendor', invoice_type=t, origin='claude')
            self.assertEqual(inv.invoice_type, t)

    def test_ticket_is_retired(self):
        with self.assertRaises(ValueError):
            self.create_ocr_invoice(
                partner_name='Any Vendor', invoice_type='ticket',
                origin='docupipe')

    def test_partner_default_is_expense(self):
        mp = self.env['import.ocr.match.partner'].create({
            'partner_import': 'somevendor',
            'partner_id': self.partner_a.id,
        })
        self.assertEqual(mp.invoice_type, 'expense')
```

Note: `partner_a` comes from `AccountTestInvoicingCommon`; if the base
class in `common.py` names its demo partner differently, use any
`res.partner` created with
`self.env['res.partner'].create({'name': 'Seed'})`.

- [ ] **Step 2: Run the suite to verify the new tests fail**

Run the Odoo test command from Global Constraints.
Expected: FAIL — `ticket`/default assertions fail, `stock`/`resale_food`
raise `ValueError` (invalid selection value).

- [ ] **Step 3: Implement**

In `models/import_ocr_invoice.py`, both selection fields become (keep each
field's other attributes exactly as they are):

```python
    # on ImportOcrMatchPartner (~line 182): default flips to 'expense'
    invoice_type = fields.Selection([
        ('beverage', 'Beverage'),
        ('stock', 'Trackable Goods'),
        ('resale_food', 'Resale Food'),
        ('expense', 'Expense'),
        ('makro', 'Makro'),
    ], string='Invoice Type', default='expense',
        help='Category of this supplier; the webhook applies it to every '
             'incoming document from the vendor'
    )

    # on ImportOcrInvoice (~line 245): default flips to 'expense'
    invoice_type = fields.Selection([
        ('beverage', 'Beverage'),
        ('stock', 'Trackable Goods'),
        ('resale_food', 'Resale Food'),
        ('expense', 'Expense'),
        ('makro', 'Makro')
    ], string="Invoice Type", required=True, default='expense')
```

Delete `action_process_ticket` (lines 1305-1311) and its button in
`views/import_ocr_invoice_views.xml` (the `<button name="action_process_ticket" .../>` block).
In the same view file change line 225's domain to:

```xml
        <field name="domain">[('invoice_type', 'in', ['stock', 'resale_food', 'expense', 'makro'])]</field>
```

In `controllers/import_docupipe.py:200` change `'invoice_type': 'ticket',`
to `'invoice_type': 'expense',`.

(UI note: the spec's "classification picker" needs no view work — the
match.partner list/form views at `views/import_ocr_invoice_views.xml:337-364`
already expose `invoice_type`; the selection change above updates their
options automatically.)

Bump `__manifest__.py` version to `'19.0.1.5.0'` and create
`migrations/19.0.1.5.0/post-migration.py`:

```python
def migrate(cr, version):
    """Retire the 'ticket' category: it was DocuPipe-era residue and its
    semantics are 'expense'. The classification seed (run later, with the
    owner) re-categorises specific partners (e.g. Lidl -> stock)."""
    cr.execute("""
        UPDATE import_ocr_invoice SET invoice_type = 'expense'
        WHERE invoice_type = 'ticket'
          AND status NOT IN ('done', 'donewarning')
    """)
    cr.execute("""
        UPDATE import_ocr_match_partner SET invoice_type = 'expense'
        WHERE invoice_type = 'ticket' OR invoice_type IS NULL
    """)
```

(`done` records keep their historical value; the selection field tolerates
stored legacy values — they only lose their label.)

- [ ] **Step 4: Run the suite to verify everything passes**

Run the Odoo test command. Expected: `0 failed, 0 error(s)`; count grows
by 3. If legacy tests create `ticket` invoices, update them to `expense`
(they assert flow behaviour, not the label).

- [ ] **Step 5: Verify the migration on a snapshot copy**

```bash
psql -d postgres -t -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('holeinone_20260824','test_migr')" >/dev/null
dropdb --if-exists test_migr && createdb -T holeinone_20260824 test_migr
cd ~/odoo19 && venv/bin/python odoo/odoo-bin -c odoo.conf -d test_migr -u hio_purchase_management --stop-after-init --http-port=8073 2>&1 | grep -E 'migrations|ERROR' | head
psql -d test_migr -t -c "SELECT invoice_type, count(*) FROM import_ocr_match_partner GROUP BY 1;"
dropdb test_migr
```

Expected: migration `[19.0.1.5.0>]` runs; partner counts show the 2
former-`ticket` rows as `expense`; no ERROR lines.

- [ ] **Step 6: Commit**

```bash
cd ~/odoo19/addons-hio && git add -A hio_purchase_management && git commit -m "[MOD] hio_purchase_management: five supplier categories; retire 'ticket' (19.0.1.5.0)"
```

---

### Task 2: Webhook resolves the category from the partner

**Files:**
- Modify: `~/odoo19/addons-hio/hio_purchase_management/models/import_ocr_invoice.py` (new method on `ImportOcrInvoice`, near `action_process_invoice` ~line 1100)
- Modify: `~/odoo19/addons-hio/hio_purchase_management/controllers/import_claude.py:36` (`_process_invoice`), `:198-205` (route)
- Test: `~/odoo19/addons-hio/hio_purchase_management/tests/test_invoice_types.py`

**Interfaces:**
- Consumes: `ImportOcrMatchPartner._find_for_vendor(vendor_name)` (existing;
  returns a match.partner recordset or empty), selection values from Task 1.
- Produces: `ImportOcrInvoice.resolve_invoice_type(vendor_name, payload_type)
  -> str` — model-level so it is unit-testable without HTTP; the controller
  is a thin caller.

- [ ] **Step 1: Write the failing tests** (append to `TestInvoiceTypeSelections`)

```python
    def test_resolve_type_partner_wins_over_payload(self):
        partner = self.env['res.partner'].create({'name': 'Soares Lda'})
        self.env['import.ocr.match.partner'].create({
            'partner_import': 'soares', 'partner_id': partner.id,
            'invoice_type': 'beverage'})
        Inv = self.env['import.ocr.invoice']
        # payload says expense; the partner says beverage: partner wins
        self.assertEqual(Inv.resolve_invoice_type('Soares', 'expense'),
                         'beverage')

    def test_resolve_type_unknown_vendor_defaults_to_expense(self):
        Inv = self.env['import.ocr.invoice']
        self.assertEqual(Inv.resolve_invoice_type('Never Seen Lda', None),
                         'expense')
        self.assertEqual(Inv.resolve_invoice_type('Never Seen Lda', 'ticket'),
                         'expense')   # legacy payload value maps forward
        self.assertEqual(Inv.resolve_invoice_type('Never Seen Lda', 'makro'),
                         'makro')     # bootstrap hint honoured when unknown
        self.assertEqual(Inv.resolve_invoice_type('Never Seen Lda', 'junk'),
                         'expense')   # garbage never crashes ingestion
```

- [ ] **Step 2: Run the suite to verify the new tests fail**

Expected: FAIL — `AttributeError: resolve_invoice_type`.

- [ ] **Step 3: Implement**

On `ImportOcrInvoice` (place directly above `action_process_invoice`):

```python
    @api.model
    def resolve_invoice_type(self, vendor_name, payload_type):
        """The supplier's category (import.ocr.match.partner.invoice_type)
        is the single source of truth; the payload value only bootstraps
        never-seen vendors. Unknown vendor + no usable hint -> 'expense'
        (inert: no reconciliation gate, no stock impact)."""
        mp = self.env['import.ocr.match.partner']._find_for_vendor(vendor_name)
        if mp and mp.invoice_type:
            return mp.invoice_type
        if payload_type == 'ticket':
            return 'expense'
        valid = dict(self._fields['invoice_type'].selection)
        return payload_type if payload_type in valid else 'expense'
```

In `controllers/import_claude.py`:
- route `claude_invoice_webhook`: replace the type extraction/validation
  (lines 201-203) with `invoice_type = data.get('invoice_type')` (no
  validation — the resolver sanitises) and keep
  `return self._process_invoice(data, invoice_type)`.
- top of `_process_invoice`, right after the `vendor_name` guard:

```python
        invoice_type = request.env['import.ocr.invoice'].sudo() \
            .resolve_invoice_type(vendor_name, invoice_type)
```

Also update the two secondary routes (`.../ticket`, `.../expense`): they
keep working but pass `'expense'` as the payload type (ticket is retired).
Update the route docstring (lines 190-192) to name the five values and
the `expense` default.

- [ ] **Step 4: Run the suite to verify everything passes**

Expected: `0 failed, 0 error(s)`.

- [ ] **Step 5: Commit**

```bash
cd ~/odoo19/addons-hio && git add -A hio_purchase_management && git commit -m "[ADD] hio_purchase_management: webhook resolves invoice_type from the partner (payload only bootstraps)"
```

---

### Task 3: Flow for the new categories (buttons, cron, PO attempt) + README

**Files:**
- Modify: `~/odoo19/addons-hio/hio_purchase_management/models/import_ocr_invoice.py:1412-1414` (PO-match condition), `:1444-1449` (cron domain)
- Modify: `~/odoo19/addons-hio/hio_purchase_management/views/import_ocr_invoice_views.xml:40-44` (main process button)
- Modify: `~/odoo19/addons-hio/hio_purchase_management/README.md`
- Test: `~/odoo19/addons-hio/hio_purchase_management/tests/test_invoice_types.py`

**Interfaces:**
- Consumes: `resolve_invoice_type` (Task 2), categories (Task 1),
  `create_ocr_invoice` helper.
- Produces: `stock`/`resale_food` invoices process through
  `action_process_invoice` ungated (no reconciliation requirement), with
  product matching and a PO-link attempt; the 6h prematch cron covers all
  categories.

- [ ] **Step 1: Write the failing test** (append to the test class)

```python
    def test_stock_invoice_processes_without_reconciliation(self):
        partner = self.env['res.partner'].create({'name': 'Lidl'})
        self.env['import.ocr.match.partner'].create({
            'partner_import': 'lidl', 'partner_id': partner.id,
            'invoice_type': 'stock'})
        inv = self.create_ocr_invoice(
            partner_name='Lidl', invoice_type='stock', origin='claude',
            lines=[{'designation': 'Hortelã fresca', 'quantity': 2.0,
                    'unit_price': 1.5, 'total_price': 3.0}])
        inv.action_process_invoice()
        # ungated: no reconciliation error; product unmapped is NOT an error
        self.assertNotEqual(inv.status, 'error')
        self.assertIn(inv.status, ('prematched', 'po_matched'))
```

If `create_ocr_invoice` uses a different key for lines, mirror the shape
used by `tests/test_product_matching.py` (read it first — it creates lines
the same way this suite must).

- [ ] **Step 2: Run the suite; verify the new test's status**

Expected: this test may already PASS for the gate part (the gate only
checks `('beverage','makro')`); it exists as the regression lock for the
spec's "gate follows category" rule. If it passes immediately, continue —
the remaining edits below are still required for cron/PO coverage.

- [ ] **Step 3: Implement**

`models/import_ocr_invoice.py` — PO-link attempt covers the stock-flow
categories (line ~1413):

```python
                if match_partner and inv.unmatched_product_count == 0 \
                        and inv.invoice_type in ('beverage', 'makro',
                                                 'stock', 'resale_food'):
```

Cron (line ~1444): drop the type filter so every pending import gets
partner/product prematching (expense restaurants need product matching for
the Despesa Refeição lines too):

```python
        invoices = self.search([
            ('status', '=', 'draft'),
            ('origin', '!=', False),
        ])
```

View (line ~40): the main button covers the stock-flow categories, string
becomes neutral:

```xml
                    <button name="action_process_invoice"
                            type="object"
                            string="Process Invoice"
                            class="btn-primary"
                            invisible="invoice_type not in ('beverage', 'stock', 'resale_food') or status in ['done', 'donewarning']"/>
```

(The reconciliation gate inside `action_process_invoice` line 1124 stays
`('beverage', 'makro')` — untouched, per Global Constraints.)

README.md: in the import-flow section, document: the five categories, the
partner as source of truth, expense default, ticket retired, gate scope
unchanged, cron now covers all categories.

- [ ] **Step 4: Run the full suite**

Expected: `0 failed, 0 error(s)`. Watch `test_invoice_reconciliation.py`
and `test_po_matching.py` for assumptions about the cron domain; if a
legacy test asserts the cron skips non-beverage, update the test to the
documented new behaviour.

- [ ] **Step 5: Commit**

```bash
cd ~/odoo19/addons-hio && git add -A hio_purchase_management && git commit -m "[IMP] hio_purchase_management: stock/resale_food flow ungated; prematch cron covers all categories"
```

---

### Task 4: Classification seed tool (dry-run first, owner applies)

**Files:**
- Create: `tools/seed_partner_categories.py` (repo `holeinone_microservices`)
- Create: `tools/partner_categories.py` (the mapping, importable)
- Test: `tools/test_partner_categories.py` (pure pytest, no network)

**Interfaces:**
- Consumes: spec appendix (the vendor→category mapping, owner-reviewed).
- Produces: `partner_categories.CATEGORIES: dict[str, str]` mapping
  lowercase vendor key → category; `seed_partner_categories.plan_changes
  (existing_matches, existing_partners, categories) -> (updates, creates,
  unresolved)` pure function; CLI
  `python3 tools/seed_partner_categories.py --url URL --db DB --login L
  --keyfile PATH [--apply]`.

- [ ] **Step 1: Write the mapping module**

`tools/partner_categories.py` — transcribe the spec appendix verbatim
(keys are the pipeline supplier keys / lowercase vendor names):

```python
"""Vendor -> category seed (spec 2026-08-25, appendix). '?' marks from the
spec were resolved with the owner before running --apply."""
CATEGORIES = {
    # beverage
    'soares': 'beverage', 'teofilo': 'beverage', 'novadis': 'beverage',
    'justdrinks': 'beverage', 'garcias': 'beverage', 'aguia': 'beverage',
    'jmv': 'beverage', 'overseas': 'beverage',
    'absolutlyvintage': 'beverage', 'sumolcompal': 'beverage',
    'winecastle': 'beverage', 'garrafeiranacional': 'beverage',
    'marina': 'beverage',
    # stock (trackable goods)
    'lidl': 'stock', 'spar': 'stock', 'intermarche': 'stock',
    'continente': 'stock', 'pingodoce': 'stock', 'pingo_doce': 'stock',
    'auchan': 'stock', 'orientalshopping': 'stock',
    'seminoshopping': 'stock', 'goldenmarina': 'stock',
    'negociodachina': 'stock', 'yuanhua': 'stock', 'chengzongfei': 'stock',
    'quarteirashopping': 'stock', 'sulcones': 'stock', 'mourapao': 'stock',
    'prosaaromaticas': 'stock', 'delta': 'stock',
    # resale food (Plate is the business name of Sofian)
    'plate': 'resale_food', 'sofian': 'resale_food',
    # makro
    'makro': 'makro', 'makro_gas': 'makro',
}
DEFAULT = 'expense'   # every vendor not listed above
```

- [ ] **Step 2: Write the failing tests**

```python
# tools/test_partner_categories.py
from partner_categories import CATEGORIES, DEFAULT
from seed_partner_categories import plan_changes


def test_mapping_values_are_valid():
    valid = {'beverage', 'stock', 'resale_food', 'expense', 'makro'}
    assert set(CATEGORIES.values()) <= valid
    assert DEFAULT == 'expense'


def test_plan_updates_existing_match_rows():
    existing = [{'id': 1, 'partner_import': 'lidl', 'invoice_type': 'expense'}]
    updates, creates, unresolved = plan_changes(existing, [], CATEGORIES)
    assert updates == [(1, 'lidl', 'stock')]
    assert not creates and not unresolved


def test_plan_creates_rows_when_partner_resolves():
    partners = [{'id': 7, 'name': 'Plate - Sofian Unip. Lda'}]
    updates, creates, unresolved = plan_changes([], partners,
                                                {'plate': 'resale_food'})
    assert creates == [('plate', 7, 'resale_food')]


def test_plan_reports_unresolved_vendors():
    updates, creates, unresolved = plan_changes([], [], {'plate': 'resale_food'})
    assert unresolved == ['plate']
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `cd tools && python3 -m pytest test_partner_categories.py -q`
Expected: FAIL — `seed_partner_categories` not found.

- [ ] **Step 4: Implement `seed_partner_categories.py`**

```python
"""Seed supplier categories into import.ocr.match.partner (one-time).

Dry-run by default: prints planned updates/creates and the vendors that
need a res.partner created by hand. --apply writes via XML-RPC and then
recomputes invoice_type on pending records from their partner.
Never touches records in status done/donewarning.
"""
import argparse
import xmlrpc.client

from partner_categories import CATEGORIES


def plan_changes(existing_matches, existing_partners, categories):
    """Pure planning: (updates, creates, unresolved).
    updates: (match_id, key, category) for rows whose category differs.
    creates: (key, partner_id, category) when a res.partner name contains
             the key (case-insensitive) — unambiguous longest-name match.
    unresolved: keys with no match row and no resolvable partner."""
    by_key = {m['partner_import'].lower(): m for m in existing_matches}
    updates, creates, unresolved = [], [], []
    for key, cat in sorted(categories.items()):
        m = by_key.get(key)
        if m:
            if m.get('invoice_type') != cat:
                updates.append((m['id'], key, cat))
            continue
        cands = [p for p in existing_partners
                 if key.replace('_', ' ') in p['name'].lower()
                 or key in p['name'].lower().replace(' ', '')]
        if len(cands) == 1:
            creates.append((key, cands[0]['id'], cat))
        else:
            unresolved.append(key)
    return updates, creates, unresolved


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', required=True)
    ap.add_argument('--db', required=True)
    ap.add_argument('--login', required=True)
    ap.add_argument('--keyfile', required=True)
    ap.add_argument('--apply', action='store_true')
    a = ap.parse_args()
    key = open(a.keyfile).read().strip()
    common = xmlrpc.client.ServerProxy(f'{a.url}/xmlrpc/2/common')
    uid = common.authenticate(a.db, a.login, key, {})
    models = xmlrpc.client.ServerProxy(f'{a.url}/xmlrpc/2/object')

    def call(model, meth, *args, **kw):
        return models.execute_kw(a.db, uid, key, model, meth, list(args), kw)

    matches = call('import.ocr.match.partner', 'search_read', [],
                   fields=['partner_import', 'invoice_type'])
    partners = call('res.partner', 'search_read',
                    [('supplier_rank', '>', 0)], fields=['name'])
    updates, creates, unresolved = plan_changes(matches, partners, CATEGORIES)
    for mid, k, cat in updates:
        print(f'UPDATE match {mid} ({k}) -> {cat}')
    for k, pid, cat in creates:
        print(f'CREATE match {k} -> partner {pid} ({cat})')
    for k in unresolved:
        print(f'UNRESOLVED {k}: create the res.partner first')
    if not a.apply:
        print(f'\n(dry-run) {len(updates)} updates, {len(creates)} creates,'
              f' {len(unresolved)} unresolved — rerun with --apply to write')
        return
    for mid, _k, cat in updates:
        call('import.ocr.match.partner', 'write', [mid],
             {'invoice_type': cat})
    for k, pid, cat in creates:
        call('import.ocr.match.partner', 'create',
             {'partner_import': k, 'partner_id': pid, 'invoice_type': cat})
    # recompute pending records from their (now categorised) partner
    pend = call('import.ocr.invoice', 'search_read',
                [('status', 'in', ('draft', 'prematched', 'error'))],
                fields=['vendor_name', 'invoice_type'])
    n = 0
    for inv in pend:
        t = call('import.ocr.invoice', 'resolve_invoice_type',
                 inv['vendor_name'], inv['invoice_type'])
        if t != inv['invoice_type']:
            call('import.ocr.invoice', 'write', [inv['id']],
                 {'invoice_type': t})
            n += 1
    print(f'applied; {n} pending invoices re-typed')


if __name__ == '__main__':
    main()
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd tools && python3 -m pytest test_partner_categories.py -q`
Expected: 4 passed.

- [ ] **Step 6: Dry-run against the local snapshot** (proof, no writes)

Start a throwaway local server on a snapshot copy and point the script at
it (`--url http://localhost:8074`), or skip if the local env has no HTTP
setup — in that case state explicitly in the commit message that the
dry-run happens at session time with the owner.

- [ ] **Step 7: Commit**

```bash
cd /home/jolteon/github/holeinone_microservices && git add tools/ && git commit -m "[ADD] tools: supplier category seed script (dry-run + apply, owner-run)"
```

---

### Task 5: Pipeline — Plate stays itemized + READMEs

**Files:**
- Modify: `invoice_classification/claude_extract.py:27-35` (`MEAL_SUPPLIERS`)
- Modify: `invoice_classification/README.md`
- Test: `invoice_classification/tests/test_claude_extract.py`

**Interfaces:**
- Consumes: `build_content(pdf_path, supplier=None)` — appends
  `MEAL_PROMPT` when the supplier key is in `MEAL_SUPPLIERS`.
- Produces: `RESALE_FOOD_SUPPLIERS = {'plate', 'sofian'}` module constant;
  `MEAL_SUPPLIERS` no longer contains `plate`.

- [ ] **Step 1: Write the failing test** (append to `tests/test_claude_extract.py`, following its existing style for building content — read the file's current meal-prompt test first and mirror its fixture usage)

```python
def test_resale_food_supplier_is_never_meal_collapsed(tmp_path):
    pdf = tmp_path / 'x.pdf'
    pdf.write_bytes(b'%PDF-1.4 test')
    from claude_extract import (MEAL_PROMPT, MEAL_SUPPLIERS,
                                RESALE_FOOD_SUPPLIERS, build_content)
    assert 'plate' in RESALE_FOOD_SUPPLIERS
    assert not (RESALE_FOOD_SUPPLIERS & MEAL_SUPPLIERS)
    blocks = build_content(pdf, supplier='plate')
    text = next(b['text'] for b in blocks if b.get('type') == 'text')
    assert MEAL_PROMPT not in text
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd invoice_classification && python3 -m pytest tests/test_claude_extract.py -q`
Expected: FAIL — `ImportError: RESALE_FOOD_SUPPLIERS` (and `plate` still
in `MEAL_SUPPLIERS`).

- [ ] **Step 3: Implement**

In `claude_extract.py`: remove `'plate',` from `MEAL_SUPPLIERS` and add,
directly below it:

```python
# Fornecedores cuja comida REVENDEMOS: a fatura tem de ficar totalmente
# itemizada (nunca colapsar em "Despesa Refeição") para a reconciliação
# comprado-vs-vendido. Plate é o nome comercial do Sofian.
RESALE_FOOD_SUPPLIERS = {'plate', 'sofian'}
```

(No behaviour hook is needed beyond removal from `MEAL_SUPPLIERS` —
full itemization is the extractor's default. The constant exists so the
rule is explicit and guarded by the test above.)

- [ ] **Step 4: Run the pipeline suite**

Run: `cd invoice_classification && python3 -m pytest tests/ -q`
Expected: all pass.

- [ ] **Step 5: Update READMEs**

`invoice_classification/README.md`: in the Odoo-send section state that
`invoice_type` is resolved from the partner in Odoo (pipeline sends only
the `makro` bootstrap hint), and in the meal-receipt section note the
resale-food exception (Plate/Sofian always itemized).

- [ ] **Step 6: Commit**

```bash
cd /home/jolteon/github/holeinone_microservices && git add invoice_classification && git commit -m "[MOD] invoice_classification: Plate/Sofian (resale food) always itemized, never meal-collapsed"
```

---

### Task 6: Full local verification pass

**Files:** none new — verification only.

- [ ] **Step 1: Odoo suite from scratch** — run the full Odoo test command
(Global Constraints). Expected `0 failed, 0 error(s)`.

- [ ] **Step 2: Migration end-to-end on a fresh snapshot copy** — repeat
Task 1 Step 5; additionally verify webhook typing on the upgraded copy via
odoo shell:

```bash
cd ~/odoo19 && venv/bin/python odoo/odoo-bin shell -c odoo.conf -d test_migr --http-port=8073 <<'EOF'
Inv = env['import.ocr.invoice']
print(Inv.resolve_invoice_type('Soares', None))        # -> beverage
print(Inv.resolve_invoice_type('Pizzahut', None))      # -> expense
print(Inv.resolve_invoice_type('Lidl', None))          # -> expense until seed runs (partner row still 'expense' from migration)
EOF
```

- [ ] **Step 3: Pipeline suite** — `cd invoice_classification && python3 -m pytest tests/ -q`, all green.

- [ ] **Step 4: Report** — summarise to the owner: what changed, what the
deploy will do (module upgrade runs the ticket migration), and the two
owner-run steps that follow (seed script `--apply` after confirming the
`?` vendors; then Odoo reconciliation recheck).
