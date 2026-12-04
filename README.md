# PKHosting Management Dashboard (DEMO)

> **Demo only. Not connected to PKHosting.com or any real server.**
> All data is sample data and is stored in a local SQLite file and a local `data/` folder.

Full-stack hosting management dashboard built with Python, Flask and SQLite.

- **Repo:** https://github.com/qazifahadkhan29-cmyk/pkhostingdashboard
- **Live demo:** `<paste demo URL after Render deploy>` (free host: the first load after idle can take about a minute)
- **Demo login:** `admin` / `pkhosting123` (demo account only)

## What it does

| Area | Implementation |
|---|---|
| Zero-touch provisioning | `provisioning.py`: 10 automatic steps per order, from the web form or `POST /api/provision`. Failed jobs roll back. |
| Automated backups | `backups.py`: scheduled zip backups, SHA-256 verified copy to a second folder, retention (last 5), automatic retry of failed copies, restore and download. |
| Self-healing monitoring | `monitor.py`: checks services every 8 s, auto-restarts failed ones (3 attempts), escalates to an alert email, logs incidents, samples CPU / RAM / disk with `psutil`. |
| Dashboard pages | Overview, New account, Accounts, Provisioning jobs, Backups, Server health, Email outbox. |

## What works vs what is mocked

**Works (real code, runs inside the demo's own `data/` folder)**
- Order validation, account records, job and step tracking, automatic rollback on failure
- Creating files for each account: website folder with a landing page, a per-customer SQLite database, nginx-style vhost file, DNS zone file
- Zip backups, SHA-256 verification, retention, retry of failed copies, restore (with path-traversal guard) and download
- Login/session, REST API with an API key, all pages
- CPU, RAM and disk readings of the machine the demo runs on (via `psutil`)
- `python selftest.py`: automated end-to-end checks

**Mocked / simulated (does not touch any real system)**
- No real system users, no real web server: vhost and DNS files are only written, nothing is reloaded or served
- SSL certificates are records marked "simulated", not issued by Let's Encrypt
- Emails are saved in the Email outbox, never sent
- "Off-site" storage is a second local folder, not remote storage
- Service states (web server, database, DNS, mail) and crashes are simulated (`PKH_SERVICE_MODE=simulated`)
- No connection to PKHosting.com, cPanel, WHMCS, payments or domain registrars
- On a free host the data resets after a redeploy or restart; sample accounts are re-created on start

## Run locally
```
python -m venv venv
venv\Scripts\activate        # Windows (Linux/Mac: source venv/bin/activate)
pip install -r requirements.txt
python app.py
```
Open http://127.0.0.1:5000 and sign in with `admin` / `pkhosting123`.

## Run like the demo host
```
gunicorn wsgi:app --workers 1 --threads 4 --timeout 120
```
`wsgi.py` creates the database, adds sample accounts if it is empty, and starts the background threads. Use one worker only.

## Deploy (Render, free tier)
- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn wsgi:app --workers 1 --threads 4 --timeout 120`
- Environment variables: `PKH_SECRET_KEY` (any long random text), `PKH_SERVICE_MODE=simulated`

## Settings
Defined in `config.py`, each can be overridden by an environment variable: `PKH_SECRET_KEY`, `PKH_ADMIN_USER`, `PKH_ADMIN_PASSWORD`, `PKH_API_KEY`, `PKH_BACKUP_INTERVAL`, `PKH_OFFSITE_DIR`, `PKH_SERVICE_MODE`, `PKH_DATA_DIR`.

## Test
`python selftest.py` runs automated checks (provisioning, backups, restore, self-healing, all pages) against a temporary data folder.

## Files
`app.py` (routes), `wsgi.py` (gunicorn entry), `provisioning.py`, `backups.py`, `monitor.py`, `db.py`, `config.py`, `templates/`, `static/`