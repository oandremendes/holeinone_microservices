"""Rececao: tell Odoo about every scan the pipeline sees, so that it can check
each against the photo taken when the paper arrived.

Standalone, like odoo_send: the I/O (HTTP, clock) is injectable.
"""
import hashlib
import json
import logging
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import odoo_send
import qr
import state

logger = logging.getLogger(__name__)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect comes back as its status: following it would take the key to
    another address and could answer 200 without Odoo having read anything."""

    def redirect_request(self, *args):
        return None


def default_http(method, url, headers, body=None, timeout=30):
    """One request; (status, body). An HTTP error status is returned, a network
    failure raises."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        with err:
            return err.code, err.read()


def pdf_payload(row, qrs, drive_url=None):
    """The `pdf` object of the contract, from a row of `files` and the parsed
    fields of its fiscal QRs."""
    path = str(row['current_path'])
    name = Path(path).name
    key = row['supplier_key']
    if not key or key.lower().removesuffix('_nc') == 'unknown':
        key = None
    payload = {
        'md5': row['md5'],
        'supplier_key': key,
        'id_source': row['id_source'],
        'status': row['status'],
        'file_name': name,
        'path': path.partition('/ScanSnap/')[2] or name,
        'seen_at': row['created_at'],
        'papers': [{
            'nif': f.get('A'),
            'atcud': f.get('H'),
            'doc_ref': f.get('G'),
            'doc_type': f.get('D'),
            'doc_date': qr.qr_date(f),
        } for f in qrs],
    }
    if drive_url:
        payload['drive_url'] = drive_url
    return payload


def fingerprint(payload):
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _unreported(conn, since):
    """{md5: (row, payload)} of the files Odoo has not seen in their present
    form, nor refused in it."""
    rows = {}
    for row in state.receiving_candidates(conn, since):
        drive_id = row['receiving_drive_id']
        payload = pdf_payload(
            row, state.qr_fields(conn, row['id']),
            drive_url=odoo_send.drive_preview_url(drive_id) if drive_id else None)
        mark = fingerprint(payload)
        if row['receiving_sent'] not in (mark, 'refused:' + mark):
            rows[row['md5']] = (row, payload)
    return rows


def _error_text(raw):
    try:
        return str(json.loads(raw)['error'])
    except (ValueError, TypeError, KeyError):
        return ''


def report(conn, cfg, run_started_at, closing, http=default_http, now=None):
    """Send Odoo the scans that are new or changed; a closing report goes even
    when there is none. A PDF that Odoo cannot read is set aside until it
    changes and the others are sent again. Network failures propagate.

    Returns {'reported': int, 'refused': int, 'ok': bool}.
    """
    now = now or datetime.now(timezone.utc)
    # same form as files.created_at, so that the text comparison works
    since = (now.astimezone(timezone.utc)
             - timedelta(days=cfg['days'])).isoformat(timespec='seconds')
    url = cfg['url'].rstrip('/') + '/hio/receiving/scans'
    headers = {'X-API-Key': cfg['api_key'], 'Content-Type': 'application/json'}
    rows = _unreported(conn, since)
    result = {'reported': 0, 'refused': 0, 'ok': True}
    while rows or closing:
        body = {'run_started_at': run_started_at, 'closing': closing,
                'pdfs': [payload for _, payload in rows.values()]}
        status, raw = http('POST', url, headers, json.dumps(body).encode())
        if status == 200:
            for row, payload in rows.values():
                state.set_receiving_sent(conn, row['id'], fingerprint(payload))
            result['reported'] = len(rows)
            break
        error = _error_text(raw) if status == 400 else ''
        named = re.match(r'pdf (\w+):', error)
        if not named or named[1] not in rows:
            logger.error('receiving: Odoo did not accept the scan report (HTTP %s)', status)
            result['ok'] = False
            break
        row, payload = rows.pop(named[1])
        logger.error('receiving: Odoo refused %s: %s', payload['file_name'], error)
        state.set_receiving_sent(conn, row['id'], 'refused:' + fingerprint(payload))
        result['refused'] += 1
    return result
