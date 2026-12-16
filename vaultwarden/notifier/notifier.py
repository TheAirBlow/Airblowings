"""Telegram alerts for Vaultwarden emergency access (PostgreSQL)."""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta
from pathlib import Path

import psycopg  # connection settings come from PGHOST, PGUSER, PGPASSWORD, PGDATABASE

INITIATED, APPROVED = 3, 4  # Vaultwarden EmergencyAccessStatus
API = os.environ["TG_API_BASE"].rstrip("/")
TOKEN = os.environ["TG_TOKEN"]
CHAT_ID = os.environ["TG_CHAT_ID"]
INTERVAL = float(os.environ.get("CHECK_INTERVAL_SECONDS", "60"))
REPEAT = float(os.environ.get("REPEAT_HOURS", "24")) * 3600
DB_WARN_AFTER = float(os.environ.get("DB_WARN_AFTER_SECONDS", "900"))
STATE = Path(os.environ.get("STATE_DIR", "/state")) / "state.json"
HEARTBEAT = STATE.with_name("heartbeat")

QUERY = """
SELECT ea.uuid, ea.status, ea.atype, ea.wait_time_days, ea.recovery_initiated_at,
       owner.email, COALESCE(contact.email, ea.email, 'unknown')
FROM emergency_access ea
JOIN users owner ON owner.uuid = ea.grantor_uuid
LEFT JOIN users contact ON contact.uuid = ea.grantee_uuid
WHERE ea.status IN (3, 4)
"""


class SendError(Exception):
    pass


def log(text):
    print(text, flush=True)


def send(text):
    data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text, "parse_mode": "Markdown"}).encode()
    try:
        with urllib.request.urlopen(f"{API}/bot{TOKEN}/sendMessage", data=data, timeout=20) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        raise SendError(f"gateway returned {e.code}: {e.read()[:300]!r}") from None
    except OSError as e:
        raise SendError(f"cannot reach gateway: {e}") from None
    try:
        ok = json.loads(body).get("ok") is True
    except (ValueError, AttributeError):
        ok = False
    if not ok:
        raise SendError(f"unexpected gateway reply: {body[:300]!r}")


def save(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE)


def fetch():
    with psycopg.connect(connect_timeout=10) as con:
        return con.execute(QUERY).fetchall()


def process(rows, state):
    """Send what is new. State is saved only after a send, so failures are retried."""
    now = time.time()
    active = set()
    for uuid, status, atype, days, started, owner, contact in rows:
        active.add(uuid)
        old = state.get(uuid, {})
        same = old.get("status") == status and old.get("started") == str(started)
        kind = "takeover" if atype == 1 else "view"

        if status == INITIATED and (not same or now - old["sent"] >= REPEAT):
            # Vaultwarden stores UTC without a time zone.
            deadline = f"{started + timedelta(days=days):%Y-%m-%d %H:%M} UTC" if started else "unknown"
            send(f"🚨 *Vaultwarden*: {contact} requested emergency access ({kind}) "
                 f"to {owner}'s vault.\nGranted automatically after: {deadline}")
        elif status == APPROVED and not same:
            send(f"🔓 *Vaultwarden*: emergency access ({kind}) to {owner}'s vault "
                 f"is now GRANTED to {contact}.")
        else:
            continue
        state[uuid] = {"status": status, "started": str(started), "sent": now,
                       "owner": owner, "contact": contact}
        save(state)
        log(f"alert sent: {uuid} status={status}")

    for uuid in set(state) - active:
        s = state[uuid]
        send(f"✅ *Vaultwarden*: emergency access by {s['contact']} to "
             f"{s['owner']}'s vault was rejected or removed.")
        del state[uuid]
        save(state)
        log(f"alert sent: {uuid} cleared")


def main():
    if "--test" in sys.argv:
        rows = fetch()
        send(f"✅ Vaultwarden emergency alerts are working. Active requests or grants: {len(rows)}")
        log("Database and gateway both OK.")
        return

    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    db_down_since, db_warned = None, False
    log("notifier started")
    while True:
        try:
            try:
                rows = fetch()
            except psycopg.Error as e:
                log(f"database error: {e}")
                db_down_since = db_down_since or time.monotonic()
                if not db_warned and time.monotonic() - db_down_since >= DB_WARN_AFTER:
                    send("⚠️ Vaultwarden emergency alerts are NOT working: "
                         "the notifier cannot read the database.")
                    db_warned = True
            else:
                if db_warned:
                    send("✅ Vaultwarden emergency alerts are working again.")
                db_down_since, db_warned = None, False
                process(rows, state)
                HEARTBEAT.touch()
        except SendError as e:
            log(f"send failed, will retry: {e}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
