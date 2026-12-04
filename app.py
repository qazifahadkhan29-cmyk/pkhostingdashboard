"""PKHosting.com - Hosting Management Dashboard (Flask).
Features: Automated Server Provisioning, Automated Off-site Backups, Self-healing Monitoring."""
import os
import threading
from datetime import datetime

from flask import (Flask, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for)

import backups
import config
import db
import monitor
import provisioning

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
_stop = threading.Event()
_started = False


def get_db():
    if "db" not in g:
        g.db = db.connect()
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def start_background():
    """Start the backup scheduler and the self-healing monitor (once)."""
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=backups.scheduler_loop, args=(_stop,), daemon=True).start()
    threading.Thread(target=monitor.monitor_loop, args=(_stop,), daemon=True).start()


# ------------------------------------------------------------ template helpers
@app.template_global()
def spark(values, w=240, h=48):
    if len(values) < 2:
        return ""
    step = w / (len(values) - 1)
    return " ".join(f"{i * step:.1f},{h - (min(max(v, 0), 100) / 100) * h:.1f}" for i, v in enumerate(values))


@app.template_filter("filesize")
def filesize(n):
    n = n or 0
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


@app.template_filter("pkr")
def pkr(n):
    return f"Rs {n:,}"


# ------------------------------------------------------------ auth
@app.before_request
def guard():
    if request.endpoint in (None, "login", "static"):
        return None
    if request.path.startswith("/api/"):
        if session.get("user") or request.headers.get("X-API-Key") == config.API_KEY:
            return None
        return jsonify(error="unauthorized - send a valid X-API-Key header"), 401
    if not session.get("user"):
        return redirect(url_for("login"))
    return None


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if request.form.get("username") == config.ADMIN_USER and request.form.get("password") == config.ADMIN_PASSWORD:
            session["user"] = config.ADMIN_USER
            return redirect(url_for("dashboard"))
        flash("Wrong username or password.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ------------------------------------------------------------ dashboard
@app.route("/")
def dashboard():
    c = get_db()
    one = lambda sql: c.execute(sql).fetchone()[0]  # noqa: E731
    stats = {
        "accounts": one("SELECT COUNT(*) FROM accounts WHERE status='active'"),
        "running_jobs": one("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')"),
        "protected": one("SELECT COUNT(*) FROM backups WHERE status='protected'"),
        "pending": one("SELECT COUNT(*) FROM backups WHERE status!='protected'"),
        "last_backup": c.execute("SELECT MAX(created_at) FROM backups").fetchone()[0],
        "revenue": one("SELECT COALESCE(SUM(p.price_pkr),0) FROM accounts a JOIN plans p ON p.id=a.plan_id WHERE a.status='active'"),
    }
    services = c.execute("SELECT * FROM services ORDER BY id").fetchall()
    hist = list(reversed(c.execute("SELECT * FROM metrics ORDER BY id DESC LIMIT 40").fetchall()))
    jobs = c.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 5").fetchall()
    incidents = c.execute("SELECT * FROM incidents ORDER BY id DESC LIMIT 6").fetchall()
    return render_template("dashboard.html", stats=stats, services=services, hist=hist,
                           latest=hist[-1] if hist else None, jobs=jobs, incidents=incidents)


# ------------------------------------------------------------ provisioning
@app.route("/provision", methods=["GET", "POST"])
def provision():
    c = get_db()
    plans = c.execute("SELECT * FROM plans ORDER BY price_pkr").fetchall()
    form = request.form
    if request.method == "POST":
        errors, d = provisioning.validate_request(c, form.get("name"), form.get("email"), form.get("domain"),
                                                  form.get("plan_id", type=int))
        if errors:
            for e in errors:
                flash(e, "error")
        else:
            job_id, _, _ = provisioning.start_provisioning(c, d["name"], d["email"], d["domain"], d["plan_id"])
            return redirect(url_for("job_detail", job_id=job_id))
    return render_template("provision.html", plans=plans, form=form)


@app.route("/jobs")
def jobs():
    rows = get_db().execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 50").fetchall()
    return render_template("jobs.html", jobs=rows)


@app.route("/jobs/<int:job_id>")
def job_detail(job_id):
    c = get_db()
    job = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        return redirect(url_for("jobs"))
    steps = c.execute("SELECT * FROM job_steps WHERE job_id=? ORDER BY id", (job_id,)).fetchall()
    return render_template("job_detail.html", job=job, steps=steps, total=len(provisioning.STEPS))


@app.route("/accounts")
def accounts():
    rows = get_db().execute(
        "SELECT a.*, p.name AS plan_name, p.price_pkr, "
        "(SELECT MAX(created_at) FROM backups b WHERE b.account_id=a.id) AS last_backup "
        "FROM accounts a JOIN plans p ON p.id=a.plan_id ORDER BY a.id DESC").fetchall()
    return render_template("accounts.html", accounts=rows)


@app.route("/accounts/<int:account_id>")
def account_detail(account_id):
    c = get_db()
    acc = c.execute("SELECT a.*, p.name AS plan_name, p.disk_mb, p.bandwidth_gb FROM accounts a "
                    "JOIN plans p ON p.id=a.plan_id WHERE a.id=?", (account_id,)).fetchone()
    if not acc:
        return redirect(url_for("accounts"))
    bks = c.execute("SELECT * FROM backups WHERE account_id=? ORDER BY id DESC", (account_id,)).fetchall()
    return render_template("account_detail.html", acc=acc, backups=bks)


@app.route("/accounts/<int:account_id>/delete", methods=["POST"])
def account_delete(account_id):
    provisioning.delete_account(get_db(), account_id)
    flash("Account and all its data were removed.", "ok")
    return redirect(url_for("accounts"))


# ------------------------------------------------------------ backups
@app.route("/backups")
def backups_page():
    c = get_db()
    rows = c.execute("SELECT * FROM backups ORDER BY id DESC LIMIT 100").fetchall()
    accts = c.execute("SELECT id, domain FROM accounts WHERE status='active' ORDER BY domain").fetchall()
    return render_template("backups.html", backups=rows, accounts=accts,
                           interval_h=config.BACKUP_INTERVAL_SECONDS / 3600, retention=config.BACKUP_RETENTION)


@app.route("/backups/run", methods=["POST"])
def backup_run():
    account_id = request.form.get("account_id", type=int)
    if account_id:
        bid = backups.create_backup(get_db(), account_id, kind="manual")
        flash(f"Backup #{bid} created.", "ok")
    return redirect(request.referrer or url_for("backups_page"))


@app.route("/backups/<int:backup_id>/restore", methods=["POST"])
def backup_restore(backup_id):
    try:
        domain = backups.restore_backup(get_db(), backup_id)
        flash(f"Website {domain} restored from backup #{backup_id}.", "ok")
    except Exception as exc:  # noqa: BLE001
        flash(str(exc), "error")
    return redirect(request.referrer or url_for("backups_page"))


@app.route("/backups/<int:backup_id>/download")
def backup_download(backup_id):
    b = get_db().execute("SELECT * FROM backups WHERE id=?", (backup_id,)).fetchone()
    if not b or not os.path.exists(b["local_path"]):
        flash("Backup file not found.", "error")
        return redirect(url_for("backups_page"))
    return send_file(b["local_path"], as_attachment=True, download_name=b["filename"])


# ------------------------------------------------------------ monitoring
@app.route("/monitoring")
def monitoring():
    c = get_db()
    services = c.execute("SELECT * FROM services ORDER BY id").fetchall()
    hist = list(reversed(c.execute("SELECT * FROM metrics ORDER BY id DESC LIMIT 40").fetchall()))
    incidents = c.execute("SELECT * FROM incidents ORDER BY id DESC LIMIT 30").fetchall()
    return render_template("monitoring.html", services=services, hist=hist, latest=hist[-1] if hist else None,
                           incidents=incidents, interval=config.MONITOR_INTERVAL, mode=config.SERVICE_MODE)


@app.route("/monitoring/<int:service_id>/crash", methods=["POST"])
def service_crash(service_id):
    hard = request.form.get("hard") == "1"
    c = get_db()
    c.execute("UPDATE services SET fault=?, status='down', fail_streak=0, detail='Process crashed (simulated)' WHERE id=?",
              (2 if hard else 1, service_id))
    c.commit()
    flash("Failure simulated - watch the monitor heal it." if not hard else
          "Hard failure simulated - auto-restart will fail and escalate.", "ok")
    return redirect(url_for("monitoring"))


@app.route("/monitoring/<int:service_id>/restart", methods=["POST"])
def service_restart(service_id):
    c = get_db()
    s = c.execute("SELECT * FROM services WHERE id=?", (service_id,)).fetchone()
    if s:
        monitor.restart(c, s, force_fix=True)
        c.execute("UPDATE services SET status='up', fail_streak=0, restarts=restarts+1, detail='Restarted manually', last_check=? WHERE id=?",
                  (monitor.now(), service_id))
        c.commit()
        monitor.resolve_incident(c, s["name"], "Restarted manually by admin")
        flash(f"{s['name']} restarted.", "ok")
    return redirect(url_for("monitoring"))


@app.route("/emails")
def emails():
    rows = get_db().execute("SELECT * FROM emails ORDER BY id DESC LIMIT 50").fetchall()
    return render_template("emails.html", emails=rows)


# ------------------------------------------------------------ REST API (zero-touch ordering)
@app.route("/api/provision", methods=["POST"])
def api_provision():
    data = request.get_json(silent=True) or {}
    c = get_db()
    errors, d = provisioning.validate_request(c, data.get("name"), data.get("email"), data.get("domain"), data.get("plan_id"))
    if errors:
        return jsonify(errors=errors), 400
    job_id, account_id, password = provisioning.start_provisioning(c, d["name"], d["email"], d["domain"], d["plan_id"])
    return jsonify(job_id=job_id, account_id=account_id, domain=d["domain"], initial_password=password,
                   status_url=url_for("api_job", job_id=job_id)), 202


@app.route("/api/jobs/<int:job_id>")
def api_job(job_id):
    c = get_db()
    job = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        return jsonify(error="not found"), 404
    steps = [dict(s) for s in c.execute("SELECT label,status,detail FROM job_steps WHERE job_id=? ORDER BY id", (job_id,))]
    return jsonify(job=dict(job), steps=steps)


@app.route("/api/status")
def api_status():
    c = get_db()
    return jsonify(services=[dict(s) for s in c.execute("SELECT name,status,restarts,detail FROM services")],
                   accounts=c.execute("SELECT COUNT(*) FROM accounts WHERE status='active'").fetchone()[0],
                   backups=c.execute("SELECT COUNT(*) FROM backups WHERE status='protected'").fetchone()[0],
                   time=datetime.now().isoformat(timespec="seconds"))


if __name__ == "__main__":
    db.init_db()
    start_background()
    print("\n PKHosting dashboard -> http://127.0.0.1:5000   (login: %s / %s)\n" % (config.ADMIN_USER, config.ADMIN_PASSWORD))
    app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False, threaded=True)
