"""End-to-end self test:  python selftest.py   (uses a temporary data folder, does not touch your real data)"""
import os, tempfile, time, zipfile

os.environ["PKH_DATA_DIR"] = tempfile.mkdtemp(prefix="pkh_test_")
os.environ["PKH_STEP_DELAY"] = "0.05"

import app as A, backups, config, db, monitor  # noqa: E402

db.init_db()
c = A.app.test_client()
ok = lambda cond, msg: print(("PASS  " if cond else "FAIL  ") + msg) or (cond or exit(1))  # noqa: E731

ok(c.get("/").status_code == 302, "dashboard requires login")
ok(c.post("/login", data={"username": "admin", "password": "pkhosting123"}).status_code == 302, "login works")
ok(c.get("/").status_code == 200, "dashboard loads")

# --- zero-touch provisioning through the API
r = c.post("/api/provision", json={"name": "Ali Traders", "email": "ali@example.com", "domain": "alitraders.com.pk", "plan_id": 2},
           headers={"X-API-Key": config.API_KEY})
ok(r.status_code == 202, "API provision accepted")
job_id = r.get_json()["job_id"]
for _ in range(100):
    j = c.get(f"/api/jobs/{job_id}").get_json()
    if j["job"]["status"] in ("completed", "failed"):
        break
    time.sleep(0.1)
ok(j["job"]["status"] == "completed" and len(j["steps"]) == 10, "provisioning completed all 10 steps")
ok(os.path.exists(os.path.join(config.SITES_DIR, "alitraders.com.pk", "public_html", "index.html")), "website files created")
ok(os.path.exists(os.path.join(config.VHOST_DIR, "alitraders.com.pk.conf")), "vhost created")
ok(c.post("/api/provision", json={"name": "X", "email": "bad", "domain": "alitraders.com.pk", "plan_id": 2},
          headers={"X-API-Key": config.API_KEY}).status_code == 400, "duplicate/invalid order rejected")
ok(A.app.test_client().post("/api/provision", json={}).status_code == 401, "API without key rejected")

# --- backups
conn = db.connect()
b = conn.execute("SELECT * FROM backups").fetchall()
ok(len(b) == 1 and b[0]["status"] == "protected" and os.path.exists(b[0]["offsite_path"]), "initial backup stored off-site and verified")
site_file = os.path.join(config.SITES_DIR, "alitraders.com.pk", "public_html", "index.html")
os.remove(site_file)
ok(c.post(f"/backups/{b[0]['id']}/restore").status_code == 302 and os.path.exists(site_file), "restore brings deleted site back")
for _ in range(7):
    backups.create_backup(conn, 1, "manual")
ok(conn.execute("SELECT COUNT(*) FROM backups").fetchone()[0] == config.BACKUP_RETENTION, "retention keeps only the newest backups")
# off-site outage -> pending -> automatic retry
orig = config.OFFSITE_DIR
config.OFFSITE_DIR = os.path.join(site_file, "impossible")  # a path under a file cannot be created
bid = backups.create_backup(conn, 1, "manual")
ok(conn.execute("SELECT status FROM backups WHERE id=?", (bid,)).fetchone()[0] == "offsite_pending", "off-site failure marked pending")
config.OFFSITE_DIR = orig
backups.run_scheduler_cycle(conn)
ok(conn.execute("SELECT status FROM backups WHERE id=?", (bid,)).fetchone()[0] == "protected", "scheduler retried and fixed the upload")

# --- self-healing
s = conn.execute("SELECT * FROM services WHERE name='Web Server'").fetchone()
c.post(f"/monitoring/{s['id']}/crash")
ok(conn.execute("SELECT status FROM services WHERE id=?", (s["id"],)).fetchone()[0] == "down", "service crash detected as down")
monitor.run_cycle(conn)
row = conn.execute("SELECT * FROM services WHERE id=?", (s["id"],)).fetchone()
ok(row["status"] == "up" and row["restarts"] == 1, "monitor auto-restarted the service")
ok(conn.execute("SELECT resolved_at, action FROM incidents WHERE service='Web Server'").fetchone()["action"].startswith("Auto-restarted"), "incident logged and resolved")
c.post(f"/monitoring/{s['id']}/crash", data={"hard": "1"})
for _ in range(5):
    monitor.run_cycle(conn)
ok(conn.execute("SELECT status FROM services WHERE id=?", (s["id"],)).fetchone()[0] == "critical", "hard failure escalates to critical")
ok(conn.execute("SELECT COUNT(*) FROM emails WHERE subject LIKE '[CRITICAL]%'").fetchone()[0] == 1, "admin alert email created (once)")
c.post(f"/monitoring/{s['id']}/restart")
ok(conn.execute("SELECT status FROM services WHERE id=?", (s["id"],)).fetchone()[0] == "up", "manual restart recovers it")

# --- every page renders
for p in ("/", "/provision", "/accounts", "/accounts/1", "/jobs", f"/jobs/{job_id}", "/backups", "/monitoring", "/emails", "/api/status"):
    ok(c.get(p).status_code == 200, f"page {p} renders")
c.post("/accounts/1/delete")
ok(conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0, "account deletion cleans up")
print("\nALL TESTS PASSED")
