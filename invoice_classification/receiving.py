"""Rececao: tell Odoo about every scan the pipeline sees, so that it can check
each against the photo taken when the paper arrived, and carry those photos from
Odoo to Drive.

Standalone, like odoo_send: the I/O (HTTP, clock) is injectable.
"""
import functools
import hashlib
import itertools
import json
import logging
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import odoo_send
import qr
import state

logger = logging.getLogger(__name__)

# the scans folder, at the top of the Drive
MOUNT_MARKER = 'ScanSnap'

# the report runs before the invoices are extracted: its requests, and how long it
# waits for an answer, are bounded
REPORT_TIMEOUT = 10
REPORT_BATCH = 200
MAX_REFUSED = 20


class _NotMounted(Exception):
    pass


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


def _since(cfg, now):
    """The oldest files.created_at still reported, in the same form, so that the
    text comparison works."""
    now = now or datetime.now(timezone.utc)
    return (now.astimezone(timezone.utc)
            - timedelta(days=cfg['days'])).isoformat(timespec='seconds')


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


def _accepted(status, raw, sent):
    """Whether Odoo says it took the `sent` PDFs of a request. The status is not
    enough: a proxy or another server can answer 200 to anything."""
    if status != 200:
        return False
    try:
        answer = json.loads(raw)
    except ValueError:
        return False
    return (isinstance(answer, dict) and answer.get('ok') is True
            and type(answer.get('pdfs')) is int and answer['pdfs'] == sent)


def report(conn, cfg, run_started_at, closing,
           http=functools.partial(default_http, timeout=REPORT_TIMEOUT), now=None):
    """Send Odoo the scans that are new or changed, REPORT_BATCH to a request; a
    closing report goes even when there is none, and only its last request says
    it is closing. A PDF that Odoo cannot read is set aside until it changes and
    the others are sent again, up to MAX_REFUSED of them in one call. Each
    request is marked on its own acceptance; any other answer ends the call.
    Network failures propagate.

    Returns {'reported': int, 'refused': int, 'ok': bool}.
    """
    url = cfg['url'].rstrip('/') + '/hio/receiving/scans'
    headers = {'X-API-Key': cfg['api_key'], 'Content-Type': 'application/json'}
    rows = _unreported(conn, _since(cfg, now))
    result = {'reported': 0, 'refused': 0, 'ok': True}
    while rows or closing:
        batch = dict(itertools.islice(rows.items(), REPORT_BATCH))
        last = len(batch) == len(rows)
        body = {'run_started_at': run_started_at, 'closing': closing and last,
                'pdfs': [payload for _, payload in batch.values()]}
        status, raw = http('POST', url, headers, json.dumps(body).encode())
        if _accepted(status, raw, len(batch)):
            for md5, (row, payload) in batch.items():
                state.set_receiving_sent(conn, row['id'], fingerprint(payload))
                del rows[md5]
            result['reported'] += len(batch)
            if last:
                break
            continue
        error = _error_text(raw)
        named = re.match(r'pdf (\w+):', error) if status == 400 else None
        if not named or named[1] not in batch:
            logger.error('receiving: Odoo did not accept the scan report (HTTP %s), '
                         'the answer was not the expected one: %s',
                         status, error or 'no error text')
            result['ok'] = False
            break
        if result['refused'] == MAX_REFUSED:
            logger.error('receiving: Odoo refused too many scans (%s set aside), '
                         'the rest wait for the next run', MAX_REFUSED)
            result['ok'] = False
            break
        row, payload = rows.pop(named[1])
        logger.error('receiving: Odoo refused %s: %s', payload['file_name'], error)
        state.set_receiving_sent(conn, row['id'], 'refused:' + fingerprint(payload))
        result['refused'] += 1
    return result


def resolve_links(conn, cfg, resolver=None, now=None):
    """Look up in Drive a few of the reported scans that Odoo gets no link for
    otherwise (only a sent invoice takes one there), newest first; the next
    report carries what is found. Each 5 minutes the start moves on by one scan,
    so that those never found do not keep the others from being asked about.

    `resolver(remote_path)` answers a Drive id or None. Returns how many were
    found.
    """
    now = now or datetime.now(timezone.utc)
    resolver = resolver or (lambda remote: odoo_send.resolve_drive_id(remote, timeout=10))
    unlinked = [row for row in reversed(state.receiving_candidates(conn, _since(cfg, now)))
                if not row['receiving_drive_id'] and row['status'] != 'sent'
                and '/ScanSnap/' in row['current_path']]
    if unlinked:
        offset = int(now.timestamp()) // 300 % len(unlinked)
        unlinked = unlinked[offset:] + unlinked[:offset]
    found = 0
    for row in unlinked[:max(cfg['link_lookups'], 0)]:
        inside = row['current_path'].partition('/ScanSnap/')[2]
        try:
            drive_id = resolver(f'{cfg["scans_remote"]}/{inside}')
        except Exception as err:
            # only the kind of error, as for the photos
            logger.error('receiving: no Drive link for file %s (%s)',
                         row['id'], type(err).__name__)
            continue
        if drive_id:
            state.set_receiving_drive_id(conn, row['id'], drive_id)
            found += 1
    return found


def photo_name(photo, tz):
    """(year, month, file name) of a pending photo, dated in the timezone `tz`."""
    taken = datetime.fromisoformat(photo['taken_at'].replace('Z', '+00:00')).astimezone(tz)
    plain = ''.join(c for c in unicodedata.normalize('NFKD', photo['supplier'] or '')
                    if not unicodedata.combining(c))
    supplier = re.sub(r'[^A-Za-z0-9]+', '_', plain)[:40].strip('_') or 'Sem_fornecedor'
    return (f'{taken:%Y}', f'{taken:%m}',
            f'{taken:%Y%m%d_%H%M}_{supplier}_{photo["id"]}.jpg')


def _md5(data):
    return hashlib.md5(data).hexdigest()


def _mounted(mount_root, is_mount):
    """The marker alone is not enough: the pipeline can leave a folder of that
    name in the bare mount point, when the mount drops while it files scans."""
    # os.path and not Path: a dead mount answers False instead of raising
    return is_mount(mount_root) and os.path.isdir(os.path.join(mount_root, MOUNT_MARKER))


def _write(file, data):
    """Through a temporary name beside it, so that the file is never half there."""
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(file.name + '.tmp')
    try:
        temporary.write_bytes(data)
        os.replace(temporary, file)
    finally:
        temporary.unlink(missing_ok=True)


def _collect_one(cfg, mount_root, photo, base, http, resolver, is_mount):
    """Carry one photo to Drive; 'stored', 'waiting' or 'failed'."""
    # it goes into a path and a URL
    photo = {**photo, 'id': int(photo['id'])}
    year, month, name = photo_name(photo, ZoneInfo(cfg['timezone']))
    path = f'{cfg["folder"]}/{year}/{month}/{name}'
    file = Path(mount_root) / path
    url = f'{base}/{photo["id"]}'
    headers = {'X-API-Key': cfg['api_key']}
    if not (file.is_file() and _md5(file.read_bytes()) == photo['md5']):
        status, data = http('GET', url, headers)
        if status != 200:
            logger.error('receiving: photo %s could not be fetched (HTTP %s)', photo['id'], status)
            return 'failed'
        if _md5(data) != photo['md5']:
            logger.error('receiving: photo %s arrived with another checksum', photo['id'])
            return 'failed'
        # a file written in a bare mount point keeps rclone from mounting again
        if not _mounted(mount_root, is_mount):
            raise _NotMounted
        _write(file, data)
    found = resolver(f'{cfg["drive_remote"]}/{year}/{month}/{name}')
    if found is None:
        return 'waiting'
    # Odoo drops its copy on this checksum: only Drive's own proves what Drive holds
    drive_id, md5 = found
    if md5.lower() != photo['md5'].lower():
        logger.info('receiving: photo %s is not in Drive yet as it was taken', photo['id'])
        return 'waiting'
    # Odoo compares exactly: its own spelling goes back
    body = {'md5': photo['md5'], 'drive_url': odoo_send.drive_preview_url(drive_id), 'path': path}
    status, _ = http('POST', url + '/stored',
                     {**headers, 'Content-Type': 'application/json'}, json.dumps(body).encode())
    if status != 200:
        logger.error('receiving: Odoo did not confirm photo %s (HTTP %s)', photo['id'], status)
        return 'failed'
    return 'stored'


def collect(cfg, mount_root, http=default_http, resolver=None, clock=time.monotonic,
            is_mount=os.path.ismount):
    """Write the photos Odoo is holding into the mounted Drive and tell it so.

    `resolver(remote_path)` answers (Drive id, md5 in Drive) or None. A photo
    whose bytes are not in Drive yet waits for a later run. A failure on one
    photo does not hold back the others; one to fetch the list propagates.
    No photo is started once cfg['collect_seconds'] have passed since the call
    began; those left are counted as waiting.

    Returns {'stored': int, 'waiting': int, 'failed': int}.
    """
    resolver = resolver or (lambda remote: odoo_send.resolve_drive_file(remote, timeout=10))
    deadline = clock() + cfg.get('collect_seconds', 60)
    base = cfg['url'].rstrip('/') + '/hio/receiving/photos'
    result = {'stored': 0, 'waiting': 0, 'failed': 0}
    if not _mounted(mount_root, is_mount):
        logger.error('receiving: the Drive is not mounted at %s', mount_root)
        return result
    status, raw = http('GET', base + '/pending', {'X-API-Key': cfg['api_key']})
    try:
        photos = json.loads(raw)['photos'] if status == 200 else None
    except (ValueError, TypeError, KeyError):
        photos = None
    if not isinstance(photos, list):
        logger.error('receiving: no list of pending photos from Odoo (HTTP %s)', status)
        return result
    for started, photo in enumerate(photos):
        if clock() >= deadline:
            left = len(photos) - started
            logger.info('receiving: out of time, %s photo(s) left for the next run', left)
            result['waiting'] += left
            break
        try:
            outcome = _collect_one(cfg, mount_root, photo, base, http, resolver, is_mount)
        except _NotMounted:
            logger.error('receiving: the Drive is not mounted at %s any more; '
                         'photo %s and those after it wait', mount_root, photo['id'])
            result['failed'] += 1
            break
        except Exception as err:
            # only the kind of error: its text can carry the key or the photo
            photo_id = photo.get('id') if isinstance(photo, dict) else None
            logger.error('receiving: photo %s failed (%s)', photo_id, type(err).__name__)
            outcome = 'failed'
        result[outcome] += 1
    return result
