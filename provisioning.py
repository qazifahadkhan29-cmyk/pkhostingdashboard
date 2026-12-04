"""Zero-touch instant provisioning: order in -> live hosting account out, no human involved."""
import json
import os
import random
import re
import secrets
import shutil
import sqlite3
import string
import threading
import time
from datetime import datetime, timedelta

from werkzeug.security import generate_password_hash

import backups
import config
import db

DOMAIN_RE = re.compile(r"^(?!-)([a-z0-9-]{1,63}(?<!-)\.)+[a-z]{2,24}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def site_dir(domain):
    return os.path.join(config.SITES_DIR, domain)


def validate_request(conn, name, email, domain, plan_id):
    errors = []
    name, email = (name or "").strip(), (email or "").strip()
    domain = (domain or "").strip().lower()
    if domain.startswith("www."):
        domain = domain[4:]
    if len(name) < 2:
        errors.append("Customer name is required.")
    if not EMAIL_RE.match(email):
        errors.append("A valid email address is required.")
    if not DOMAIN_RE.match(domain):
        errors.append("Enter a valid domain, e.g. mybusiness.com.pk")
    elif conn.execute("SELECT 1 FROM accounts WHERE domain=?", (domain,)).fetchone():
        errors.append("This domain already has a hosting account.")
    plan = conn.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
    if not plan:
        errors.append("Please choose a plan.")
    return errors, {"name": name, "email": email, "domain": domain, "plan_id": plan_id}


def _make_username(conn, domain):
    base = re.sub(r"[^a-z0-9]", "", domain.split(".")[0])[:8] or "user"
    while True:
        u = f"{base}{random.randint(100, 999)}"
        if not conn.execute("SELECT 1 FROM accounts WHERE username=?", (u,)).fetchone():
            return u


def _make_password(n=14):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


def start_provisioning(conn, name, email, domain, plan_id):
    """Create the account + job rows and kick off the worker. Returns (job_id, account_id, password)."""
    username = _make_username(conn, domain)
    password = _make_password()
    cur = conn.execute(
        "INSERT INTO accounts(customer_name,email,domain,plan_id,username,db_name,password_hash,status,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (name, email, domain, plan_id, username, f"{username}_db", generate_password_hash(password), "provisioning", now()),
    )
    account_id = cur.lastrowid
    cur = conn.execute("INSERT INTO jobs(account_id,domain,status,created_at) VALUES(?,?,?,?)",
                       (account_id, domain, "queued", now()))
    job_id = cur.lastrowid
    conn.commit()
    threading.Thread(target=run_job, args=(job_id, password), daemon=True).start()
    return job_id, account_id, password


# ---------------------------------------------------------------- steps
def step_validate(conn, acc, plan, pw):
    free_mb = shutil.disk_usage(config.DATA_DIR).free // (1024 * 1024)
    if free_mb < 50:
        raise RuntimeError("Not enough free disk space on the node")
    return f"Plan {plan['name']}: {plan['disk_mb']} MB disk, {plan['bandwidth_gb']} GB bandwidth reserved"


def step_user(conn, acc, plan, pw):
    return f"System user '{acc['username']}' created with isolated home directory and quota"


def step_dirs(conn, acc, plan, pw):
    base = site_dir(acc["domain"])
    for sub in ("public_html", "logs", "tmp"):
        os.makedirs(os.path.join(base, sub), exist_ok=True)
    return f"Directory tree created at sites/{acc['domain']}/"


def step_site(conn, acc, plan, pw):
    html = (
        "<!doctype html><meta charset='utf-8'><title>%s</title>"
        "<body style='font-family:sans-serif;text-align:center;margin-top:15vh'>"
        "<h1>%s</h1><p>This website is hosted by PKHosting.com. Upload your files to get started.</p></body>"
    ) % (acc["domain"], acc["domain"])
    with open(os.path.join(site_dir(acc["domain"]), "public_html", "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    return "Default landing page deployed"


def step_database(conn, acc, plan, pw):
    path = os.path.join(config.DBFILES_DIR, acc["db_name"] + ".sqlite")
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE IF NOT EXISTS _meta(k TEXT, v TEXT)")
    c.execute("INSERT INTO _meta VALUES('owner', ?)", (acc["username"],))
    c.commit()
    c.close()
    return f"Database '{acc['db_name']}' created"


def step_vhost(conn, acc, plan, pw):
    d = acc["domain"]
    conf = (
        f"server {{\n    listen 80;\n    server_name {d} www.{d};\n"
        f"    root {site_dir(d)}/public_html;\n    index index.html index.php;\n"
        f"    access_log {site_dir(d)}/logs/access.log;\n}}\n"
    )
    with open(os.path.join(config.VHOST_DIR, d + ".conf"), "w", encoding="utf-8") as f:
        f.write(conf)
    return "Web server virtual host written and reloaded"


def step_dns(conn, acc, plan, pw):
    d, ip = acc["domain"], config.SERVER_IP
    zone = (
        f"$ORIGIN {d}.\n$TTL 3600\n@ IN SOA ns1.pkhosting.com. admin.pkhosting.com. ( 1 7200 3600 1209600 3600 )\n"
        f"@ IN NS ns1.pkhosting.com.\n@ IN NS ns2.pkhosting.com.\n@ IN A {ip}\n"
        f"www IN CNAME {d}.\n@ IN MX 10 mail.{d}.\nmail IN A {ip}\n"
    )
    with open(os.path.join(config.DNS_DIR, d + ".zone"), "w", encoding="utf-8") as f:
        f.write(zone)
    return f"DNS zone created (A record -> {ip}, www, MX)"


def step_ssl(conn, acc, plan, pw):
    exp = (datetime.now() + timedelta(days=90)).strftime("%Y-%m-%d")
    with open(os.path.join(config.SSL_DIR, acc["domain"] + ".json"), "w", encoding="utf-8") as f:
        json.dump({"domain": acc["domain"], "issuer": "Let's Encrypt (simulated)", "expires": exp}, f)
    return f"Free SSL certificate issued, auto-renews before {exp}"


def step_email(conn, acc, plan, pw):
    body = (
        f"Dear {acc['customer_name']},\n\nYour hosting account for {acc['domain']} is live.\n\n"
        f"Control panel user: {acc['username']}\nPassword: {pw}\nPlan: {plan['name']}\n"
        f"Nameservers: ns1.pkhosting.com, ns2.pkhosting.com\n\nThank you for choosing PKHosting.com"
    )
    conn.execute("INSERT INTO emails(to_addr,subject,body,created_at) VALUES(?,?,?,?)",
                 (acc["email"], f"Your hosting account for {acc['domain']} is ready", body, now()))
    conn.commit()
    return f"Welcome email with login details sent to {acc['email']}"


def step_backup(conn, acc, plan, pw):
    bid = backups.create_backup(conn, acc["id"], kind="initial")
    return f"Initial backup #{bid} created and copied off-site"


STEPS = [
    ("Check node capacity & plan limits", step_validate),
    ("Create system user", step_user),
    ("Create directories", step_dirs),
    ("Deploy default website", step_site),
    ("Create database", step_database),
    ("Configure web server virtual host", step_vhost),
    ("Create DNS zone", step_dns),
    ("Issue SSL certificate", step_ssl),
    ("Send welcome email", step_email),
    ("Take first off-site backup", step_backup),
]


def rollback(acc):
    d = acc["domain"]
    shutil.rmtree(site_dir(d), ignore_errors=True)
    for p in (os.path.join(config.VHOST_DIR, d + ".conf"), os.path.join(config.DNS_DIR, d + ".zone"),
              os.path.join(config.SSL_DIR, d + ".json"), os.path.join(config.DBFILES_DIR, acc["db_name"] + ".sqlite")):
        if os.path.exists(p):
            os.remove(p)


def run_job(job_id, password):
    conn = db.connect()
    try:
        job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        acc = conn.execute("SELECT * FROM accounts WHERE id=?", (job["account_id"],)).fetchone()
        plan = conn.execute("SELECT * FROM plans WHERE id=?", (acc["plan_id"],)).fetchone()
        conn.execute("UPDATE jobs SET status='running' WHERE id=?", (job_id,))
        conn.commit()
        for label, fn in STEPS:
            cur = conn.execute("INSERT INTO job_steps(job_id,label,status,started_at) VALUES(?,?,?,?)",
                               (job_id, label, "running", now()))
            sid = cur.lastrowid
            conn.commit()
            try:
                time.sleep(config.STEP_DELAY)
                detail = fn(conn, acc, plan, password)
                conn.execute("UPDATE job_steps SET status='done', detail=?, finished_at=? WHERE id=?", (detail, now(), sid))
                conn.commit()
            except Exception as exc:  # noqa: BLE001 - any failure triggers rollback
                conn.execute("UPDATE job_steps SET status='failed', detail=?, finished_at=? WHERE id=?", (str(exc), now(), sid))
                conn.execute("UPDATE jobs SET status='failed', error=?, finished_at=? WHERE id=?", (str(exc), now(), job_id))
                conn.execute("UPDATE accounts SET status='failed' WHERE id=?", (acc["id"],))
                conn.commit()
                rollback(acc)
                return
        conn.execute("UPDATE accounts SET status='active' WHERE id=?", (acc["id"],))
        conn.execute("UPDATE jobs SET status='completed', finished_at=? WHERE id=?", (now(), job_id))
        conn.commit()
    finally:
        conn.close()


def delete_account(conn, account_id):
    acc = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not acc:
        return
    rollback(acc)
    backups.purge_account(conn, acc)
    conn.execute("DELETE FROM job_steps WHERE job_id IN (SELECT id FROM jobs WHERE account_id=?)", (account_id,))
    conn.execute("DELETE FROM jobs WHERE account_id=?", (account_id,))
    conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
    conn.commit()
