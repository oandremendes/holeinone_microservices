"""What the tests of the scan report and of its Drive links share."""
import json
from datetime import datetime, timedelta, timezone

import state

CFG = {'enabled': True, 'url': 'https://odoo.example/', 'api_key': 'K', 'days': 14}
NOW = datetime(2027, 1, 4, 18, 5, tzinfo=timezone.utc)
RUN = '2027-01-04T18:03:00Z'


class FakeOdoo:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, headers, body=None):
        self.calls.append((method, url, headers, json.loads(body)))
        status, answer = self.answers[min(len(self.calls), len(self.answers)) - 1]
        return status, json.dumps(answer).encode()


def scan(conn, md5, created_at=NOW - timedelta(hours=8), **fields):
    """A file in the ledger, dated relative to NOW and not to the real clock."""
    fields.setdefault('original_name', 'scan.pdf')
    fields.setdefault('current_path', '/somewhere/scan.pdf')
    fid = state.insert_file(conn, md5=md5, **fields)
    conn.execute("UPDATE files SET created_at=? WHERE id=?",
                 (created_at.isoformat(timespec='seconds'), fid))
    conn.commit()
    return fid
