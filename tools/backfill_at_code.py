"""Backfill at_code (ATCUD) onto existing import.ocr.invoice records.

The pipeline knows each document's ATCUD from the fiscal QR (field H) and
stamps the md5 into both the artifact and the Odoo record — this joins
them for records imported before the webhook carried `atcud`.

Dry-run by default; --apply writes via XML-RPC. Records already carrying
an at_code are never touched. Map file: JSON {md5: atcud} built from the
ScanSnap EXTRACTED artifacts.

Usage:
    python3 backfill_at_code.py --url https://... --db holeinone \
        --login user@example.com --keyfile /path/key.txt \
        --map /path/md5_atcud_map.json [--apply]
"""
import argparse
import json
import xmlrpc.client


def plan_backfill(records, md5_map):
    """Pure planning: (updates, unmapped).
    updates: (record_id, atcud) for records whose md5 resolves.
    unmapped: record_ids with an md5 the artifacts do not know."""
    updates, unmapped = [], []
    for r in records:
        atcud = md5_map.get(r.get('md5') or '')
        if atcud:
            updates.append((r['id'], atcud))
        else:
            unmapped.append(r['id'])
    return updates, unmapped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', required=True)
    ap.add_argument('--db', required=True)
    ap.add_argument('--login', required=True)
    ap.add_argument('--keyfile', required=True)
    ap.add_argument('--map', required=True)
    ap.add_argument('--apply', action='store_true')
    a = ap.parse_args()
    key = open(a.keyfile).read().strip()
    md5_map = json.load(open(a.map))
    common = xmlrpc.client.ServerProxy(f'{a.url}/xmlrpc/2/common')
    uid = common.authenticate(a.db, a.login, key, {})
    if not uid:
        raise SystemExit('autenticação XML-RPC falhou')
    models = xmlrpc.client.ServerProxy(f'{a.url}/xmlrpc/2/object')

    def call(model, meth, *args, **kw):
        return models.execute_kw(a.db, uid, key, model, meth, list(args), kw)

    records = call('import.ocr.invoice', 'search_read',
                   ['&', ('md5', '!=', False),
                    '|', ('at_code', '=', False), ('at_code', '=', '')],
                   fields=['md5'])
    updates, unmapped = plan_backfill(records, md5_map)
    print(f'{len(records)} records lack at_code and carry an md5')
    print(f'{len(updates)} backfillable from artifacts; {len(unmapped)} unmapped')
    if not a.apply:
        print('(dry-run) rerun with --apply to write')
        return
    for rid, atcud in updates:
        call('import.ocr.invoice', 'write', [rid], {'at_code': atcud})
    print(f'applied: {len(updates)} records stamped')


if __name__ == '__main__':
    main()
