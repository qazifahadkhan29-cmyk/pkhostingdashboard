import os
import sqlite3
import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans(
  id INTEGER PRIMARY KEY, name TEXT, price_pkr INTEGER, disk_mb INTEGER,
  bandwidth_gb INTEGER, email_accounts INTEGER);
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, customer_name TEXT, email TEXT,
  domain TEXT UNIQUE, plan_id INTEGER, username TEXT, db_name TEXT,
  password_hash TEXT, status TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER, domain TEXT,
  status TEXT, created_at TEXT, finished_at TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS job_steps(
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, label TEXT,
  status TEXT, detail TEXT, started_at TEXT, finished_at TEXT);
CREATE TABLE IF NOT EXISTS backups(
  id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER, domain TEXT,
  filename TEXT, kind TEXT, size_bytes INTEGER, sha256 TEXT, local_path TEXT,
  offsite_path TEXT, status TEXT, error TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS services(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, unit TEXT, status TEXT,
  fault INTEGER DEFAULT 0, restarts INTEGER DEFAULT 0, fail_streak INTEGER DEFAULT 0,
  last_check TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS incidents(
  id INTEGER PRIMARY KEY AUTOINCREMENT, service TEXT, message TEXT, action TEXT,
  severity TEXT, created_at TEXT, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS metrics(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, cpu REAL, ram REAL, disk REAL);
CREATE TABLE IF NOT EXISTS emails(
  id INTEGER PRIMARY KEY AUTOINCREMENT, to_addr TEXT, subject TEXT, body TEXT, created_at TEXT);
"""

PLANS = [
    ("Starter", 999, 2048, 20, 5),
    ("Business", 2499, 10240, 100, 25),
    ("Pro", 4999, 51200, 500, 100),
]
SERVICES = [("Web Server", "nginx"), ("Database", "mysql"), ("DNS", "named"), ("Mail", "postfix")]


def connect():
    conn = sqlite3.connect(config.DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    for d in config.ALL_DIRS:
        os.makedirs(d, exist_ok=True)
    conn = connect()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    if not conn.execute("SELECT 1 FROM plans").fetchone():
        conn.executemany("INSERT INTO plans(name,price_pkr,disk_mb,bandwidth_gb,email_accounts) VALUES(?,?,?,?,?)", PLANS)
    if not conn.execute("SELECT 1 FROM services").fetchone():
        conn.executemany("INSERT INTO services(name,unit,status,detail) VALUES(?,?,'up','Healthy')", SERVICES)
    conn.commit()
    conn.close()
