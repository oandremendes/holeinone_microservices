"""Seed supplier categories into import.ocr.match.partner (one-time).

Dry-run by default: prints planned updates/creates and the vendors that
need a res.partner created by hand. --apply writes via XML-RPC and then
recomputes invoice_type on pending records from their partner.
Never touches records in status done/donewarning.

Usage:
    python3 seed_partner_categories.py --url https://... --db holeinone \
        --login user@example.com --keyfile /path/to/key.txt [--apply]
"""
import argparse
import xmlrpc.client

from partner_categories import CATEGORIES


def plan_changes(existing_matches, existing_partners, categories,
                 supplier_nifs=None):
    """Pure planning: (updates, creates, unresolved).
    updates: (match_id, key, category) for rows whose category differs.
    creates: (key, partner_id, category) — partner resolved by NIF
             (supplier registry vs res.partner.vat digits, deterministic)
             or, failing that, by unambiguous name containment.
    unresolved: keys with no match row and no resolvable partner."""
    import re
    by_key = {m['partner_import'].lower(): m for m in existing_matches}
    by_vat = {}
    for p in existing_partners:
        digits = re.sub(r'\D', '', p.get('vat') or '')[-9:]
        if len(digits) == 9:
            by_vat.setdefault(digits, []).append(p)
    supplier_nifs = supplier_nifs or {}
    updates, creates, unresolved = [], [], []
    for key, cat in sorted(categories.items()):
        m = by_key.get(key)
        if m:
            if m.get('invoice_type') != cat:
                updates.append((m['id'], key, cat))
            continue
        cands = []
        for nif in supplier_nifs.get(key, []):
            cands = by_vat.get(nif, [])
            if len(cands) == 1:
                break
        if len(cands) != 1:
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
    ap.add_argument('--nifs', help='supplier_key|nif file (from state.db)')
    ap.add_argument('--apply', action='store_true')
    a = ap.parse_args()
    key = open(a.keyfile).read().strip()
    common = xmlrpc.client.ServerProxy(f'{a.url}/xmlrpc/2/common')
    uid = common.authenticate(a.db, a.login, key, {})
    if not uid:
        raise SystemExit('autenticação XML-RPC falhou')
    models = xmlrpc.client.ServerProxy(f'{a.url}/xmlrpc/2/object')

    def call(model, meth, *args, **kw):
        return models.execute_kw(a.db, uid, key, model, meth, list(args), kw)

    matches = call('import.ocr.match.partner', 'search_read', [],
                   fields=['partner_import', 'invoice_type'])
    partners = call('res.partner', 'search_read',
                    [('is_company', '=', True)], fields=['name', 'vat'])
    supplier_nifs = {}
    if a.nifs:
        for line in open(a.nifs):
            if '|' in line:
                k, nif = line.strip().split('|', 1)
                supplier_nifs.setdefault(k, []).append(nif.strip())
    updates, creates, unresolved = plan_changes(
        matches, partners, CATEGORIES, supplier_nifs)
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
