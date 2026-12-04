"""Central configuration. Every value can be overridden with an environment variable."""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("PKH_DATA_DIR", os.path.join(BASE_DIR, "data"))

SITES_DIR = os.path.join(DATA_DIR, "sites")          # customer websites (public_html)
VHOST_DIR = os.path.join(DATA_DIR, "vhosts")         # generated nginx vhost files
DNS_DIR = os.path.join(DATA_DIR, "dns")              # generated DNS zone files
SSL_DIR = os.path.join(DATA_DIR, "ssl")              # certificate records
DBFILES_DIR = os.path.join(DATA_DIR, "databases")    # per-customer databases
BACKUP_DIR = os.path.join(DATA_DIR, "backups_local")   # on-server backups
OFFSITE_DIR = os.environ.get("PKH_OFFSITE_DIR", os.path.join(DATA_DIR, "backups_offsite"))  # "remote" storage
DB_PATH = os.path.join(DATA_DIR, "pkhosting.db")

ALL_DIRS = [DATA_DIR, SITES_DIR, VHOST_DIR, DNS_DIR, SSL_DIR, DBFILES_DIR, BACKUP_DIR, OFFSITE_DIR]

# --- security -------------------------------------------------------------
SECRET_KEY = os.environ.get("PKH_SECRET_KEY", "change-me-in-production")
ADMIN_USER = os.environ.get("PKH_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("PKH_ADMIN_PASSWORD", "pkhosting123")
API_KEY = os.environ.get("PKH_API_KEY", "pkh-demo-api-key")

# --- provisioning ---------------------------------------------------------
SERVER_IP = os.environ.get("PKH_SERVER_IP", "203.0.113.10")   # documentation IP range
STEP_DELAY = float(os.environ.get("PKH_STEP_DELAY", "0.4"))   # visual delay between steps (seconds)

# --- backups --------------------------------------------------------------
BACKUP_INTERVAL_SECONDS = int(os.environ.get("PKH_BACKUP_INTERVAL", str(24 * 3600)))
BACKUP_CHECK_SECONDS = int(os.environ.get("PKH_BACKUP_CHECK", "30"))
BACKUP_RETENTION = int(os.environ.get("PKH_BACKUP_RETENTION", "5"))

# --- monitoring / self-healing -------------------------------------------
MONITOR_INTERVAL = int(os.environ.get("PKH_MONITOR_INTERVAL", "8"))
MAX_RESTART_ATTEMPTS = 3
SERVICE_MODE = os.environ.get("PKH_SERVICE_MODE", "simulated")  # "simulated" or "systemd"
CPU_ALERT, RAM_ALERT, DISK_ALERT = 95, 90, 90
