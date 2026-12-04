"""Entry point for gunicorn / Render (public DEMO deployment).

app.py only creates the database and starts the background threads when run with
`python app.py`. Under gunicorn that block never runs, so this module does it.

Start command:  gunicorn wsgi:app --workers 1 --threads 4 --timeout 120
(one worker only: the backup scheduler and the monitor run as background threads)
"""
import re

import db
import provisioning
import app as flask_app_module

db.init_db()

DEMO_BANNER = (
    '<div id="demo-banner" style="background:#fff3cd;color:#664d03;padding:8px 12px;'
    'text-align:center;font:14px/1.4 sans-serif;border-bottom:1px solid #ffe69c">'
    "<b>DEMO - not connected to PKHosting.</b> All data is sample data. "
    "Demo login: admin / pkhosting123</div>"
)


@flask_app_module.app.after_request
def add_demo_banner(resp):
    """Show the demo label on every HTML page without editing the templates."""
    if resp.status_code == 200 and resp.mimetype == "text/html" and not resp.direct_passthrough:
        html = resp.get_data(as_text=True)
        if "<body" in html and 'id="demo-banner"' not in html:
            html = re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + DEMO_BANNER, html, count=1)
            resp.set_data(html)
    return resp


def _seed_demo():
    """Fill an empty demo with a few sample accounts so the dashboard is not blank."""
    conn = db.connect()
    try:
        if conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0:
            samples = (
                ("Ali Traders", "ali@example.com", "alitraders.com.pk", 2),
                ("Sara Boutique", "sara@example.com", "saraboutique.pk", 1),
                ("Karachi Tech", "info@example.com", "karachitech.com.pk", 3),
            )
            for name, email, domain, plan_id in samples:
                provisioning.start_provisioning(conn, name, email, domain, plan_id)
    finally:
        conn.close()


_seed_demo()
flask_app_module.start_background()

app = flask_app_module.app
