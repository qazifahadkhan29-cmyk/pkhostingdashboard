"""Automated off-site backups: zip -> checksum -> copy off-site -> verify -> retention -> auto-retry."""
import hashlib
import json
import os
import secrets
import shutil
import threading
import zipfile
from datetime import datetime

import config
import db


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _site(domain):
    return os.path.join(config.SITES_DIR, domain)


def create_backup(conn, account_id, kind="manual"):
    acc = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not acc:
        raise ValueError("Account not found")
    domain = acc["domain"]
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    fname = f"{domain}-{ts}-{secrets.token_hex(2)}.zip"
    local_dir = os.path.join(config.BACKUP_DIR, domain)
    os.makedirs(local_dir, exist_ok=True)
    local_path = os.path.join(local_dir, fname)

    with zipfile.ZipFile(local_path, "w", zipfile.ZIP_DEFLATED) as z:
        site = _site(domain)
        for root, _, files in os.walk(site):
            for f in files:
                full = os.path.join(root, f)
                z.write(full, os.path.join("site", os.path.relpath(full, site)))
        for folder, ext in ((config.VHOST_DIR, ".conf"), (config.DNS_DIR, ".zone"), (config.SSL_DIR, ".json")):
            p = os.path.join(folder, domain + ext)
            if os.path.exists(p):
                z.write(p, "config/" + domain + ext)
        dbf = os.path.join(config.DBFILES_DIR, acc["db_name"] + ".sqlite")
        if os.path.exists(dbf):
            z.write(dbf, "database/" + acc["db_name"] + ".sqlite")
        meta = {k: acc[k] for k in ("customer_name", "email", "domain", "username", "db_name", "created_at")}
        z.writestr("account.json", json.dumps(meta, indent=2))

    cur = conn.execute(
        "INSERT INTO backups(account_id,domain,filename,kind,size_bytes,sha256,local_path,status,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (account_id, domain, fname, kind, os.path.getsize(local_path), sha256_of(local_path), local_path, "local_only", now()),
    )
    bid = cur.lastrowid
    conn.commit()
    push_offsite(conn, bid)
    apply_retention(conn, account_id)
    return bid


def push_offsite(conn, backup_id):
    b = conn.execute("SELECT * FROM backups WHERE id=?", (backup_id,)).fetchone()
    try:
        dest_dir = os.path.join(config.OFFSITE_DIR, b["domain"])
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, b["filename"])
        shutil.copy2(b["local_path"], dest)
        if sha256_of(dest) != b["sha256"]:
            os.remove(dest)
            raise IOError("Checksum mismatch after upload")
        conn.execute("UPDATE backups SET status='protected', offsite_path=?, error=NULL WHERE id=?", (dest, backup_id))
    except Exception as exc:  # noqa: BLE001
        conn.execute("UPDATE backups SET status='offsite_pending', error=? WHERE id=?", (str(exc), backup_id))
    conn.commit()


def apply_retention(conn, account_id):
    rows = conn.execute("SELECT * FROM backups WHERE account_id=? ORDER BY id DESC", (account_id,)).fetchall()
    for b in rows[config.BACKUP_RETENTION:]:
        _remove_files(b)
        conn.execute("DELETE FROM backups WHERE id=?", (b["id"],))
    conn.commit()


def _remove_files(b):
    for p in (b["local_path"], b["offsite_path"]):
        if p and os.path.exists(p):
            os.remove(p)


def purge_account(conn, acc):
    for b in conn.execute("SELECT * FROM backups WHERE account_id=?", (acc["id"],)).fetchall():
        _remove_files(b)
    conn.execute("DELETE FROM backups WHERE account_id=?", (acc["id"],))
    for base in (config.BACKUP_DIR, config.OFFSITE_DIR):
        shutil.rmtree(os.path.join(base, acc["domain"]), ignore_errors=True)
    conn.commit()


def restore_backup(conn, backup_id):
    b = conn.execute("SELECT * FROM backups WHERE id=?", (backup_id,)).fetchone()
    if not b:
        raise ValueError("Backup not found")
    src = b["offsite_path"] if b["offsite_path"] and os.path.exists(b["offsite_path"]) else b["local_path"]
    if not os.path.exists(src):
        raise IOError("Backup file is missing")
    if sha256_of(src) != b["sha256"]:
        raise IOError("Backup is corrupted (checksum mismatch) - restore aborted")
    site = _site(b["domain"])
    shutil.rmtree(site, ignore_errors=True)
    os.makedirs(site, exist_ok=True)
    with zipfile.ZipFile(src) as z:
        for m in z.namelist():
            if not m.startswith("site/") or m.endswith("/"):
                continue
            target = os.path.abspath(os.path.join(site, m[len("site/"):]))
            if not target.startswith(os.path.abspath(site) + os.sep):
                continue  # path-traversal guard
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(m) as fin, open(target, "wb") as fout:
                shutil.copyfileobj(fin, fout)
    return b["domain"]


# ---------------------------------------------------------------- scheduler
def run_scheduler_cycle(conn):
    for acc in conn.execute("SELECT * FROM accounts WHERE status='active'").fetchall():
        last = conn.execute("SELECT MAX(created_at) AS t FROM backups WHERE account_id=?", (acc["id"],)).fetchone()["t"]
        due = True
        if last:
            age = (datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds()
            due = age >= config.BACKUP_INTERVAL_SECONDS
        if due:
            create_backup(conn, acc["id"], kind="scheduled")
    for b in conn.execute("SELECT id FROM backups WHERE status='offsite_pending'").fetchall():
        push_offsite(conn, b["id"])  # automatic retry of failed uploads


def scheduler_loop(stop_event):
    while not stop_event.is_set():
        conn = db.connect()
        try:
            run_scheduler_cycle(conn)
        except Exception as exc:  # noqa: BLE001
            print("[backup-scheduler]", exc)
        finally:
            conn.close()
        stop_event.wait(config.BACKUP_CHECK_SECONDS)
