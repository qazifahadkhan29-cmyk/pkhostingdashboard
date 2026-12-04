"""Self-healing monitoring: check services, auto-restart, escalate, log incidents, sample metrics."""
import subprocess
import time
from datetime import datetime

import psutil

import config
import db


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def check(service):
    if config.SERVICE_MODE == "systemd":
        try:
            r = subprocess.run(["systemctl", "is-active", service["unit"]], capture_output=True, text=True, timeout=10)
            return r.stdout.strip() == "active"
        except Exception:  # noqa: BLE001
            return False
    return not service["fault"]


def restart(conn, service, force_fix=False):
    if config.SERVICE_MODE == "systemd":
        subprocess.run(["systemctl", "restart", service["unit"]], timeout=30)
        return
    time.sleep(1.0)
    # simulated: a soft crash (fault=1) is fixed by a restart; a hard failure (fault=2) is not
    if service["fault"] == 1 or force_fix:
        conn.execute("UPDATE services SET fault=0 WHERE id=?", (service["id"],))
        conn.commit()


def open_incident(conn, service, message, severity="warning"):
    row = conn.execute("SELECT id FROM incidents WHERE service=? AND resolved_at IS NULL", (service,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO incidents(service,message,severity,created_at) VALUES(?,?,?,?)",
                       (service, message, severity, now()))
    conn.commit()
    return cur.lastrowid


def resolve_incident(conn, service, action):
    conn.execute("UPDATE incidents SET resolved_at=?, action=? WHERE service=? AND resolved_at IS NULL",
                 (now(), action, service))
    conn.commit()


def send_alert(conn, subject, body):
    conn.execute("INSERT INTO emails(to_addr,subject,body,created_at) VALUES(?,?,?,?)",
                 ("admin@pkhosting.com", subject, body, now()))
    conn.commit()


def heal_service(conn, s):
    """One monitoring pass for a single service."""
    if check(s):
        if s["status"] != "up":
            resolve_incident(conn, s["name"], "Recovered on its own")
        conn.execute("UPDATE services SET status='up', fail_streak=0, last_check=?, detail='Healthy' WHERE id=?", (now(), s["id"]))
        conn.commit()
        return
    open_incident(conn, s["name"], f"{s['name']} ({s['unit']}) stopped responding", "critical")
    streak = s["fail_streak"] + 1
    if streak > config.MAX_RESTART_ATTEMPTS:
        if s["status"] != "critical":
            send_alert(conn, f"[CRITICAL] {s['name']} could not be restarted",
                       f"{s['name']} failed {config.MAX_RESTART_ATTEMPTS} automatic restarts. Manual action required.")
        conn.execute("UPDATE services SET status='critical', last_check=?, detail='Auto-restart failed - admin alerted' WHERE id=?", (now(), s["id"]))
        conn.commit()
        return
    conn.execute("UPDATE services SET status='healing', fail_streak=?, last_check=?, detail=? WHERE id=?",
                 (streak, now(), f"Restart attempt {streak}/{config.MAX_RESTART_ATTEMPTS}", s["id"]))
    conn.commit()
    restart(conn, s)
    fresh = conn.execute("SELECT * FROM services WHERE id=?", (s["id"],)).fetchone()
    if check(fresh):
        conn.execute("UPDATE services SET status='up', restarts=restarts+1, fail_streak=0, last_check=?, detail='Healthy (auto-restarted)' WHERE id=?",
                     (now(), s["id"]))
        resolve_incident(conn, s["name"], f"Auto-restarted (attempt {streak})")
    else:
        conn.execute("UPDATE services SET status='down', detail=? WHERE id=?", (f"Restart attempt {streak} failed", s["id"]))
    conn.commit()


def sample_metrics(conn):
    cpu = psutil.cpu_percent(interval=0.3)
    ram = psutil.virtual_memory().percent
    disk = psutil.disk_usage(config.DATA_DIR).percent
    conn.execute("INSERT INTO metrics(ts,cpu,ram,disk) VALUES(?,?,?,?)", (now(), cpu, ram, disk))
    conn.execute("DELETE FROM metrics WHERE id NOT IN (SELECT id FROM metrics ORDER BY id DESC LIMIT 60)")
    conn.commit()
    for label, val, limit in (("CPU", cpu, config.CPU_ALERT), ("Memory", ram, config.RAM_ALERT), ("Disk", disk, config.DISK_ALERT)):
        name = f"{label} usage"
        if val >= limit:
            if not conn.execute("SELECT 1 FROM incidents WHERE service=? AND resolved_at IS NULL", (name,)).fetchone():
                open_incident(conn, name, f"{label} at {val:.0f}% (limit {limit}%)", "warning")
                send_alert(conn, f"[WARNING] {label} usage high", f"{label} is at {val:.0f}%.")
        else:
            resolve_incident(conn, name, "Back to normal")


def run_cycle(conn):
    for s in conn.execute("SELECT * FROM services ORDER BY id").fetchall():
        heal_service(conn, s)
    sample_metrics(conn)


def monitor_loop(stop_event):
    while not stop_event.is_set():
        conn = db.connect()
        try:
            run_cycle(conn)
        except Exception as exc:  # noqa: BLE001
            print("[monitor]", exc)
        finally:
            conn.close()
        stop_event.wait(config.MONITOR_INTERVAL)
