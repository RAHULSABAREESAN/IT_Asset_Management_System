import csv
import io
import os
from datetime import date
from functools import wraps

import psycopg2
import psycopg2.extras
from psycopg2.pool import ThreadedConnectionPool
from dotenv import load_dotenv
from flask import (Flask, Response, abort, flash, g, redirect,
                   render_template, request, session, url_for, send_file)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

load_dotenv()
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-change-me")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

STATUSES = ["Open", "In Progress", "Resolved", "Closed"]
PRIORITIES = ["Low", "Medium", "High", "Critical"]
BADGES = {"Open": "danger", "In Progress": "warning", "Resolved": "info", "Closed": "secondary",
          "Active": "success", "In Stock": "primary", "Under Repair": "warning", "Retired": "secondary",
          "Critical": "danger", "High": "warning", "Medium": "primary", "Low": "secondary",
          "admin": "danger", "support": "primary", "user": "secondary",
          "Preventive": "success", "Repair": "warning"}
BADGE_COLS = {"status", "priority", "role", "maint_type"}
DATE_WARN = {"warranty_until", "license_expiry"}


# ---------------------------------------------------------------- database
# A small pool keeps connections open and reuses them, so pages do not pay
# the cost of a new connection to Supabase on every request.
pool = ThreadedConnectionPool(
    1, 5, os.environ["DATABASE_URL"], cursor_factory=psycopg2.extras.RealDictCursor,
    keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3)


def db():
    if "db" not in g:
        conn = pool.getconn()
        if conn.closed:  # connection went stale while idle
            pool.putconn(conn, close=True)
            conn = pool.getconn()
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        pool.putconn(conn, close=bool(conn.closed))


def query(sql, args=(), one=False):
    try:
        with db().cursor() as c:
            c.execute(sql, args)
            rows = c.fetchall()
        db().commit()
    except Exception:
        db().rollback()
        raise
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    try:
        with db().cursor() as c:
            c.execute(sql, args)
            row = c.fetchone() if c.description else None
        db().commit()
    except Exception:
        db().rollback()
        raise
    return row


def initialize_database():
    execute("""INSERT INTO departments(name, location)
               VALUES('IT', 'IT Department')
               ON CONFLICT (name) DO NOTHING""")
    department_accounts = [
        ("Administration", "administration", "Administration Department"),
        ("Cane", "cane", "Cane Department"),
        ("Manufacturing", "manufacturing", "Manufacturing Department"),
        ("Co-generation", "cogeneration", "Co-generation Department"),
        ("Distillery", "distillery", "Distillery Department"),
        ("Engineering", "engineering", "Engineering Department"),
        ("Accounts", "accounts", "Accounts Department"),
    ]
    for department, username, display_name in department_accounts:
        execute("""INSERT INTO users(name, username, password_hash, role, department_id)
                   SELECT %s, %s, %s, 'user', d.id
                   FROM departments d
                   WHERE d.name=%s
                   ON CONFLICT (username) DO NOTHING""",
                (display_name, username, generate_password_hash("dept123"), department))
    execute("""CREATE TABLE IF NOT EXISTS shift_reports (
                 id SERIAL PRIMARY KEY,
                 department_id INT NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
                 report_date DATE NOT NULL,
                 shift TEXT NOT NULL CHECK (shift IN ('First Shift','Second Shift','Third Shift')),
                 file_name TEXT NOT NULL,
                 mime_type TEXT,
                 file_data BYTEA NOT NULL,
                 notes TEXT,
                 submitted_by INT REFERENCES users(id) ON DELETE SET NULL,
                 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                 UNIQUE(department_id, report_date, shift)
               )""")


# ---------------------------------------------------------------- auth
def login_required(*roles):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **k):
            if "uid" not in session:
                return redirect(url_for("login", next=request.path))
            if roles and session["role"] not in roles:
                abort(403)
            return f(*a, **k)
        return wrapper
    return deco


@app.before_request
def csrf_guard():
    # Lightweight CSRF protection: per-session token required on every POST.
    if request.method == "POST":
        token = session.get("csrf")
        if not token or token != request.form.get("csrf"):
            abort(400)


@app.context_processor
def inject():
    if "csrf" not in session:
        session["csrf"] = os.urandom(16).hex()
    return dict(STATUSES=STATUSES, PRIORITIES=PRIORITIES, today=date.today(),
                csrf=session["csrf"], BADGE_COLS=BADGE_COLS, DATE_WARN=DATE_WARN,
                MODS=MODS)


@app.template_filter("badge")
def badge(v):
    return BADGES.get(v, "secondary")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = query("SELECT * FROM users WHERE username=%s",
                  (request.form.get("username", "").strip().lower(),), one=True)
        if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
            csrf = session.get("csrf")
            session.clear()
            session.update(uid=u["id"], name=u["name"], role=u["role"], dept=u["department_id"],
                           csrf=csrf or os.urandom(16).hex())
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("dashboard"))
        flash("Invalid user name or password.", "danger")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------- dashboard
@app.route("/")
@login_required()
def dashboard():
    if session["role"] == "user":
        dept = query("""SELECT d.id, d.name, d.location
                        FROM departments d WHERE d.id=%s""", (session["dept"],), one=True)
        if not dept:
            abort(403)
        shift_reports = query("""SELECT sr.*, u.name AS submitted_by
                                FROM shift_reports sr
                                LEFT JOIN users u ON u.id=sr.submitted_by
                                WHERE sr.department_id=%s
                                ORDER BY sr.report_date DESC, sr.created_at DESC LIMIT 10""",
                              (dept["id"],))
        reports_today = query("""SELECT sr.id AS report_id, sr.shift, sr.file_name, sr.created_at
                                 FROM shift_reports sr
                                 WHERE sr.department_id=%s AND sr.report_date=current_date""",
                               (dept["id"],))
        tickets = query(TICKET_SQL + " WHERE t.department_id=%s ORDER BY t.created_at DESC LIMIT 10",
                        (dept["id"],))
        kpi = query("""SELECT
                         (SELECT count(*) FROM tickets WHERE department_id=%s) AS total_tickets,
                         (SELECT count(*) FROM tickets WHERE department_id=%s AND status IN ('Open','In Progress')) AS open_tickets,
                         (SELECT count(*) FROM tickets WHERE department_id=%s AND status='Resolved') AS resolved_tickets,
                         (SELECT count(*) FROM tickets WHERE department_id=%s AND status='Closed') AS closed_tickets""",
                     (dept["id"], dept["id"], dept["id"], dept["id"]), one=True)
        return render_template("department_dashboard.html", dept=dept, kpi=kpi,
                               shift_reports=shift_reports, reports_today=reports_today,
                               tickets=tickets, shifts=SHIFTS)
    if session["role"] == "support":
        return redirect(url_for("tickets"))

    # One round trip for all KPI numbers and chart data (Supabase is remote,
    # so fewer queries = a much faster page).
    row = query("""SELECT
      (SELECT count(*) FROM hardware_assets) AS assets,
      (SELECT count(*) FROM hardware_assets WHERE warranty_until < current_date AND status<>'Retired') AS out_of_warranty,
      (SELECT count(*) FROM tickets WHERE status IN ('Open','In Progress')) AS open_tickets,
      (SELECT count(*) FROM tickets WHERE status IN ('Resolved','Closed')) AS closed_tickets,
      (SELECT count(*) FROM maintenance WHERE next_due BETWEEN current_date AND current_date+30) AS upcoming,
      (SELECT json_agg(x ORDER BY x.label) FROM (SELECT d.name AS label, count(a.id) AS n FROM departments d
         LEFT JOIN hardware_assets a ON a.department_id=d.id GROUP BY d.name) x) AS dept,
      (SELECT json_agg(x ORDER BY x.label) FROM (SELECT status AS label, count(*) AS n
         FROM hardware_assets GROUP BY status) x) AS astatus,
      (SELECT json_agg(x ORDER BY array_position(ARRAY['Open','In Progress','Resolved','Closed'], x.label))
         FROM (SELECT status AS label, count(*) AS n FROM tickets GROUP BY status) x) AS tstatus,
      (SELECT json_agg(x ORDER BY x.m) FROM (SELECT to_char(date_trunc('month',created_at),'Mon YY') AS label,
         date_trunc('month',created_at) AS m, count(*) AS n FROM tickets
         WHERE created_at > now() - interval '6 months' GROUP BY 1,2) x) AS monthly,
      (SELECT json_agg(x ORDER BY x.n DESC) FROM (SELECT d.name AS label, count(t.id) AS n FROM departments d
         LEFT JOIN tickets t ON t.department_id=d.id GROUP BY d.name ORDER BY n DESC LIMIT 7) x) AS tdept""",
        one=True)

    def series(rows):
        rows = rows or []
        return {"labels": [r["label"] for r in rows], "values": [r["n"] for r in rows]}

    kpi = row
    charts = {k: series(row[k]) for k in ("dept", "astatus", "tstatus", "monthly", "tdept")}

    recent = query(TICKET_SQL + " ORDER BY t.created_at DESC LIMIT 6")
    due = query("""SELECT m.next_due, a.asset_tag, a.make_model, d.name AS dept FROM maintenance m
                   JOIN hardware_assets a ON a.id=m.asset_id LEFT JOIN departments d ON d.id=a.department_id
                   WHERE m.next_due >= current_date ORDER BY m.next_due LIMIT 6""")
    ageing = query("""SELECT a.asset_tag, a.make_model, a.purchase_date, d.name AS dept FROM hardware_assets a
                      LEFT JOIN departments d ON d.id=a.department_id WHERE a.status<>'Retired'
                      AND a.purchase_date IS NOT NULL ORDER BY a.purchase_date LIMIT 5""")
    shift_reports = query("""SELECT sr.id, sr.report_date, sr.shift, sr.file_name, sr.created_at,
                                   d.name AS dept, u.name AS submitted_by
                            FROM shift_reports sr
                            JOIN departments d ON d.id=sr.department_id
                            LEFT JOIN users u ON u.id=sr.submitted_by
                            ORDER BY sr.report_date DESC, sr.created_at DESC LIMIT 12""")
    return render_template("dashboard.html", kpi=kpi, charts=charts, recent=recent, due=due,
                           ageing=ageing, shift_reports=shift_reports)


# ---------------------------------------------------------------- generic CRUD modules
def F(name, label, type="text", req=False, opt=None):
    return dict(name=name, label=label, type=type, req=req, opt=opt)


MODS = {
    "departments": dict(
        title="Departments", icon="bi-diagram-3", table="departments", write=("admin",),
        sql="""SELECT d.id, d.name, d.location, (SELECT count(*) FROM hardware_assets a WHERE a.department_id=d.id) AS assets,
               (SELECT count(*) FROM users u WHERE u.department_id=d.id) AS users FROM departments d ORDER BY d.name""",
        cols=[("name", "Department"), ("location", "Location"), ("assets", "Assets"), ("users", "Users")],
        fields=[F("name", "Department name", req=True), F("location", "Location")]),
    "users": dict(
        title="Employees & Support Accounts", icon="bi-people", table="users", write=("admin",),
        sql="""SELECT u.id, u.name, u.username, u.role, d.name AS dept, u.email, u.phone FROM users u
               LEFT JOIN departments d ON d.id=u.department_id ORDER BY u.name""",
        cols=[("name", "Name"), ("username", "User name"), ("role", "Role"), ("dept", "Department"),
              ("email", "E-mail"), ("phone", "Phone")],
        fields=[F("name", "Full name", req=True), F("username", "Login user name", req=True),
                F("role", "Account role", "select", True, ["user", "support", "admin"]),
                F("department_id", "Department", "fk", False, ("departments", "name")),
                F("email", "E-mail", "email"), F("phone", "Phone"), F("password", "Login password", "password", True)]),
    "assets": dict(
        title="Hardware Assets", icon="bi-pc-display", table="hardware_assets", write=("admin",),
        sql="""SELECT a.id, a.asset_tag, a.type, a.make_model, a.serial_no, d.name AS dept, u.name AS assigned,
               a.status, a.warranty_until FROM hardware_assets a LEFT JOIN departments d ON d.id=a.department_id
               LEFT JOIN users u ON u.id=a.assigned_user_id ORDER BY a.asset_tag""",
        cols=[("asset_tag", "Asset ID"), ("type", "Type"), ("make_model", "Make / Model"), ("serial_no", "Serial No."),
              ("dept", "Department"), ("assigned", "Assigned to"), ("status", "Status"), ("warranty_until", "Warranty till")],
        fields=[F("asset_tag", "Asset ID / Tag", req=True),
                F("type", "Equipment type", "select", True,
                  ["Desktop Computer", "Laptop", "Server", "Printer", "Network Switch", "Router", "UPS", "Scanner", "Other"]),
                F("make_model", "Make & model"), F("serial_no", "Serial number"),
                F("purchase_date", "Date of purchase", "date"), F("warranty_until", "Warranty valid until", "date"),
                F("location", "Location"), F("department_id", "Department", "fk", False, ("departments", "name")),
                F("assigned_user_id", "Assigned user", "fk", False, ("users", "name")),
                F("status", "Condition / status", "select", True, ["Active", "In Stock", "Under Repair", "Retired"])]),
    "software": dict(
        title="Software Inventory", icon="bi-boxes", table="software_inventory", write=("admin",),
        sql="""SELECT s.id, s.name, s.version, s.license_details, s.license_expiry, a.asset_tag, d.name AS dept
               FROM software_inventory s LEFT JOIN hardware_assets a ON a.id=s.asset_id
               LEFT JOIN departments d ON d.id=a.department_id ORDER BY s.name, a.asset_tag""",
        cols=[("name", "Software"), ("version", "Version"), ("license_details", "Licence"),
              ("license_expiry", "Licence expiry"), ("asset_tag", "Installed on"), ("dept", "Department")],
        fields=[F("name", "Software name", req=True), F("version", "Version"), F("license_details", "Licence details"),
                F("license_expiry", "Licence expiry", "date"),
                F("asset_id", "Installed on asset", "fk", True, ("hardware_assets", "asset_tag"))]),
    "maintenance": dict(
        title="Maintenance", icon="bi-tools", table="maintenance", write=("admin",),
        sql="""SELECT m.id, a.asset_tag, d.name AS dept, m.maint_type, m.maint_date, m.work_done, m.technician, m.next_due
               FROM maintenance m JOIN hardware_assets a ON a.id=m.asset_id LEFT JOIN departments d ON d.id=a.department_id
               ORDER BY m.maint_date DESC""",
        cols=[("asset_tag", "Asset"), ("dept", "Department"), ("maint_type", "Type"), ("maint_date", "Date"),
              ("work_done", "Work done"), ("technician", "Technician"), ("next_due", "Next due")],
        fields=[F("asset_id", "Asset", "fk", True, ("hardware_assets", "asset_tag")),
                F("maint_type", "Type", "select", True, ["Preventive", "Repair"]),
                F("maint_date", "Date", "date", True), F("work_done", "Nature of work", "textarea"),
                F("technician", "Attended by"), F("next_due", "Next due", "date")]),
}


def get_mod(m):
    return MODS.get(m) or abort(404)


def with_choices(cfg):
    out = []
    for f in cfg["fields"]:
        f = dict(f)
        if f["type"] == "fk":
            t, col = f["opt"]
            f["choices"] = [(r["id"], r["label"]) for r in query(f"SELECT id, {col} AS label FROM {t} ORDER BY {col}")]
        out.append(f)
    return out


@app.route("/m/<m>")
@login_required("admin")
def mlist(m):
    cfg = get_mod(m)
    return render_template("list.html", cfg=cfg, m=m, rows=query(cfg["sql"]),
                           can_write=session["role"] in cfg["write"])


@app.route("/m/<m>/new", methods=["GET", "POST"])
@app.route("/m/<m>/<int:rid>/edit", methods=["GET", "POST"])
@login_required("admin")
def mform(m, rid=None):
    cfg = get_mod(m)
    if session["role"] not in cfg["write"]:
        abort(403)
    fields = with_choices(cfg)
    row = query(f"SELECT * FROM {cfg['table']} WHERE id=%s", (rid,), one=True) if rid else {}
    if rid and not row:
        abort(404)
    if request.method == "POST":
        vals = {f["name"]: (request.form.get(f["name"], "").strip() or None) for f in fields}
        missing = [f["label"] for f in fields if f["req"] and not vals[f["name"]]
                   and not (f["type"] == "password" and rid)]
        if missing:
            flash("Please fill: " + ", ".join(missing), "danger")
            return render_template("form.html", cfg=cfg, m=m, fields=fields, row=request.form, rid=rid)
        if m == "users" and vals.get("role") == "support":
            it = query("SELECT id FROM departments WHERE name='IT'", one=True)
            if not it:
                flash("Create the IT department before assigning support accounts.", "danger")
                return render_template("form.html", cfg=cfg, m=m, fields=fields, row=request.form, rid=rid)
            vals["department_id"] = str(it["id"])
        pw = vals.pop("password", None)
        if "password" in [f["name"] for f in fields] and pw:
            vals["password_hash"] = generate_password_hash(pw)
        if m == "users" and vals.get("username"):
            vals["username"] = vals["username"].lower()
        cols = list(vals)
        try:
            if rid:
                execute(f"UPDATE {cfg['table']} SET {', '.join(c + '=%s' for c in cols)} WHERE id=%s",
                        [vals[c] for c in cols] + [rid])
            else:
                execute(f"INSERT INTO {cfg['table']} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                        [vals[c] for c in cols])
        except psycopg2.errors.UniqueViolation:
            flash("That value already exists (names, user names and asset IDs must be unique).", "danger")
            return render_template("form.html", cfg=cfg, m=m, fields=fields, row=request.form, rid=rid)
        flash("Saved successfully.", "success")
        return redirect(url_for("mlist", m=m))
    return render_template("form.html", cfg=cfg, m=m, fields=fields, row=row, rid=rid)


@app.route("/m/<m>/<int:rid>/delete", methods=["POST"])
@login_required("admin")
def mdelete(m, rid):
    cfg = get_mod(m)
    if session["role"] not in cfg["write"]:
        abort(403)
    if m == "users" and rid == session["uid"]:
        flash("You cannot delete your own account.", "danger")
        return redirect(url_for("mlist", m=m))
    try:
        execute(f"DELETE FROM {cfg['table']} WHERE id=%s", (rid,))
        flash("Record deleted.", "success")
    except psycopg2.errors.ForeignKeyViolation:
        flash("This record is in use elsewhere and cannot be deleted.", "danger")
    return redirect(url_for("mlist", m=m))


# ---------------------------------------------------------------- tickets
TICKET_SQL = """SELECT t.id, t.ticket_no, t.title, t.description, t.priority, t.status, t.created_at, t.updated_at,
    t.requester_id, t.assigned_to, t.asset_id, d.name AS dept, a.asset_tag, a.make_model,
    r.name AS requester, s.name AS assignee FROM tickets t
    LEFT JOIN departments d ON d.id=t.department_id LEFT JOIN hardware_assets a ON a.id=t.asset_id
    LEFT JOIN users r ON r.id=t.requester_id LEFT JOIN users s ON s.id=t.assigned_to"""


@app.route("/tickets")
@login_required()
def tickets():
    where, args = [], []
    if session["role"] == "user":
        where.append("t.requester_id=%s")
        args.append(session["uid"])
    st = request.args.get("status")
    if st in STATUSES:
        where.append("t.status=%s")
        args.append(st)
    sql = TICKET_SQL + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY t.created_at DESC"
    return render_template("tickets.html", rows=query(sql, args), st=st)


@app.route("/tickets/new", methods=["GET", "POST"])
@login_required("admin", "user")
def ticket_new():
    if request.method == "POST":
        f = request.form
        title = f.get("title", "").strip()
        if not title:
            flash("Please give the complaint a short title.", "danger")
        else:
            prio = f.get("priority") if f.get("priority") in PRIORITIES else "Medium"
            department_id = session["dept"] if session["role"] == "user" else (f.get("department_id") or None)
            row = execute("""INSERT INTO tickets (requester_id, department_id, asset_id, title, description, priority)
                             VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                          (session["uid"], department_id, f.get("asset_id") or None,
                           title, f.get("description", "").strip() or None, prio))
            execute("UPDATE tickets SET ticket_no='TKT-'||lpad(id::text,5,'0') WHERE id=%s", (row["id"],))
            execute("INSERT INTO ticket_history (ticket_id,status,remark,changed_by) VALUES (%s,'Open','Ticket registered',%s)",
                    (row["id"], session["uid"]))
            flash("Ticket registered. Support staff will pick it up shortly.", "success")
            return redirect(url_for("ticket_detail", tid=row["id"]))
    if session["role"] == "user":
        depts = query("SELECT id, name FROM departments WHERE id=%s", (session["dept"],))
        assets = query("""SELECT id, asset_tag, type, make_model, department_id
                          FROM hardware_assets
                          WHERE status<>'Retired' AND department_id=%s
                          ORDER BY asset_tag""", (session["dept"],))
    else:
        depts = query("SELECT id, name FROM departments ORDER BY name")
        assets = query("SELECT id, asset_tag, type, make_model, department_id FROM hardware_assets WHERE status<>'Retired' ORDER BY asset_tag")
    return render_template("ticket_new.html", depts=depts, assets=assets)


def load_ticket(tid):
    t = query(TICKET_SQL + " WHERE t.id=%s", (tid,), one=True) or abort(404)
    if session["role"] == "user" and t["requester_id"] != session["uid"]:
        abort(403)
    return t


@app.route("/tickets/<int:tid>")
@login_required()
def ticket_detail(tid):
    t = load_ticket(tid)
    hist = query("""SELECT h.*, u.name AS by FROM ticket_history h LEFT JOIN users u ON u.id=h.changed_by
                    WHERE h.ticket_id=%s ORDER BY h.changed_at""", (tid,))
    staff = query("SELECT id, name FROM users WHERE role IN ('admin','support') ORDER BY name")
    return render_template("ticket_detail.html", t=t, hist=hist, staff=staff)


@app.route("/tickets/<int:tid>/update", methods=["POST"])
@login_required()
def ticket_update(tid):
    t = load_ticket(tid)
    f = request.form
    remark = f.get("remark", "").strip() or None
    if session["role"] == "user":
        if f.get("action") == "close" and t["status"] == "Resolved":
            execute("UPDATE tickets SET status='Closed', updated_at=now() WHERE id=%s", (tid,))
            execute("INSERT INTO ticket_history (ticket_id,status,remark,changed_by) VALUES (%s,'Closed',%s,%s)",
                    (tid, remark or "Resolution confirmed by requester", session["uid"]))
            flash("Thank you - ticket closed.", "success")
        return redirect(url_for("ticket_detail", tid=tid))
    status = f.get("status") if f.get("status") in STATUSES else t["status"]
    assignee = f.get("assigned_to") or None
    if assignee and status == "Open":
        status = "In Progress"
    changed = status != t["status"] or str(assignee or "") != str(t["assigned_to"] or "") or remark
    execute("UPDATE tickets SET status=%s, assigned_to=%s, updated_at=now() WHERE id=%s", (status, assignee, tid))
    if changed:
        execute("INSERT INTO ticket_history (ticket_id,status,remark,changed_by) VALUES (%s,%s,%s,%s)",
                (tid, status, remark, session["uid"]))
    flash("Ticket updated.", "success")
    return redirect(url_for("ticket_detail", tid=tid))


# ---------------------------------------------------------------- reports
SHIFTS = ["First Shift", "Second Shift", "Third Shift"]


@app.route("/shift-reports", methods=["GET", "POST"])
@login_required("admin", "support", "user")
def shift_reports():
    if request.method == "POST":
        if session["role"] == "support":
            dept = query("SELECT id FROM departments WHERE name='IT'", one=True)
        elif session["role"] == "user":
            dept = {"id": session["dept"]} if session["dept"] else None
        else:
            dept = query("SELECT id FROM departments WHERE id=%s",
                         (request.form.get("department_id"),), one=True)

        report_date = request.form.get("report_date", "").strip()
        shift = request.form.get("shift")
        notes = request.form.get("notes", "").strip() or None
        upload = request.files.get("report_file")
        if not dept:
            flash("Select a valid department.", "danger")
        elif not report_date:
            flash("Select the report date.", "danger")
        elif shift not in SHIFTS:
            flash("Select a valid shift.", "danger")
        elif not upload or not upload.filename:
            flash("Choose a report file.", "danger")
        else:
            data = upload.read(10 * 1024 * 1024 + 1)
            if len(data) > 10 * 1024 * 1024:
                flash("Report file must be 10 MB or smaller.", "danger")
            else:
                try:
                    execute("""INSERT INTO shift_reports
                               (department_id, report_date, shift, file_name, mime_type, file_data, notes, submitted_by)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                               ON CONFLICT (department_id, report_date, shift)
                               DO UPDATE SET file_name=EXCLUDED.file_name, mime_type=EXCLUDED.mime_type,
                                             file_data=EXCLUDED.file_data, notes=EXCLUDED.notes,
                                             submitted_by=EXCLUDED.submitted_by, created_at=now()""",
                            (dept["id"], report_date, shift, secure_filename(upload.filename),
                             upload.mimetype or "application/octet-stream", psycopg2.Binary(data),
                             notes, session["uid"]))
                    flash("Shift report uploaded successfully.", "success")
                except Exception:
                    flash("Could not save the shift report.", "danger")
        return redirect(url_for("shift_reports"))

    if session["role"] == "admin":
        departments = query("SELECT id, name FROM departments ORDER BY name")
        rows = query("""SELECT sr.*, d.name AS dept, u.name AS submitted_by
                        FROM shift_reports sr JOIN departments d ON d.id=sr.department_id
                        LEFT JOIN users u ON u.id=sr.submitted_by ORDER BY sr.report_date DESC, sr.created_at DESC""")
    elif session["role"] == "support":
        departments = query("SELECT id, name FROM departments WHERE name='IT'")
        rows = query("""SELECT sr.*, d.name AS dept, u.name AS submitted_by
                        FROM shift_reports sr JOIN departments d ON d.id=sr.department_id
                        LEFT JOIN users u ON u.id=sr.submitted_by
                        WHERE d.name='IT' ORDER BY sr.report_date DESC, sr.created_at DESC""")
    else:
        departments = query("SELECT id, name FROM departments WHERE id=%s",
                            (session["dept"],)) if session["dept"] else []
        rows = query("""SELECT sr.*, d.name AS dept, u.name AS submitted_by
                        FROM shift_reports sr JOIN departments d ON d.id=sr.department_id
                        LEFT JOIN users u ON u.id=sr.submitted_by
                        WHERE sr.department_id=%s ORDER BY sr.report_date DESC, sr.created_at DESC""",
                     (session["dept"],)) if session["dept"] else []
    return render_template("shift_reports.html", rows=rows, departments=departments, shifts=SHIFTS)


@app.route("/shift-reports/<int:rid>/download")
@login_required("admin", "support", "user")
def shift_report_download(rid):
    sr = query("""SELECT sr.*, d.name AS dept FROM shift_reports sr
                  JOIN departments d ON d.id=sr.department_id WHERE sr.id=%s""", (rid,), one=True) or abort(404)
    if session["role"] == "support" and sr["dept"] != "IT":
        abort(403)
    if session["role"] == "user" and sr["department_id"] != session["dept"]:
        abort(403)
    return send_file(io.BytesIO(bytes(sr["file_data"])), mimetype=sr["mime_type"] or "application/octet-stream",
                     as_attachment=True, download_name=sr["file_name"])


@app.route("/shift-reports/<int:rid>/delete", methods=["POST"])
@login_required("admin", "support", "user")
def shift_report_delete(rid):
    sr = query("""SELECT sr.*, d.name AS dept FROM shift_reports sr
                  JOIN departments d ON d.id=sr.department_id WHERE sr.id=%s""", (rid,), one=True) or abort(404)
    if session["role"] == "support" and sr["dept"] != "IT":
        abort(403)
    if session["role"] == "user" and sr["department_id"] != session["dept"]:
        abort(403)
    execute("DELETE FROM shift_reports WHERE id=%s", (rid,))
    flash("Shift report deleted.", "success")
    return redirect(url_for("shift_reports"))


@app.route("/reports")
@login_required("admin", "support")
def reports():
    if session["role"] == "support":
        rows = query("""SELECT d.id, d.name, d.location,
            (SELECT count(*) FROM hardware_assets a WHERE a.department_id=d.id) AS assets,
            (SELECT count(*) FROM tickets t WHERE t.department_id=d.id AND t.status IN ('Open','In Progress')) AS open_tickets,
            (SELECT count(*) FROM tickets t WHERE t.department_id=d.id) AS all_tickets
            FROM departments d WHERE d.name='IT' ORDER BY d.name""")
        return render_template("reports.html", rows=rows)
    rows = query("""SELECT d.id, d.name, d.location,
        (SELECT count(*) FROM hardware_assets a WHERE a.department_id=d.id) AS assets,
        (SELECT count(*) FROM tickets t WHERE t.department_id=d.id AND t.status IN ('Open','In Progress')) AS open_tickets,
        (SELECT count(*) FROM tickets t WHERE t.department_id=d.id) AS all_tickets FROM departments d ORDER BY d.name""")
    return render_template("reports.html", rows=rows)


@app.route("/reports/<int:did>")
@login_required("admin", "support")
def report_dept(did):
    d = query("SELECT * FROM departments WHERE id=%s", (did,), one=True) or abort(404)
    if session["role"] == "support" and d["name"] != "IT":
        abort(403)
    assets = query("""SELECT a.*, u.name AS assigned FROM hardware_assets a LEFT JOIN users u ON u.id=a.assigned_user_id
                      WHERE a.department_id=%s ORDER BY a.asset_tag""", (did,))
    soft = query("""SELECT s.name, s.version, s.license_expiry, a.asset_tag FROM software_inventory s
                    JOIN hardware_assets a ON a.id=s.asset_id WHERE a.department_id=%s ORDER BY s.name""", (did,))
    tix = query(TICKET_SQL + " WHERE t.department_id=%s ORDER BY t.created_at DESC", (did,))
    maint = query("""SELECT m.*, a.asset_tag FROM maintenance m JOIN hardware_assets a ON a.id=m.asset_id
                     WHERE a.department_id=%s ORDER BY m.maint_date DESC LIMIT 25""", (did,))
    freq = query("""SELECT a.asset_tag, a.make_model, count(t.id) AS n FROM hardware_assets a
                    JOIN tickets t ON t.asset_id=a.id WHERE a.department_id=%s GROUP BY a.id ORDER BY n DESC LIMIT 5""", (did,))
    return render_template("report.html", d=d, assets=assets, soft=soft, tix=tix, maint=maint, freq=freq)


@app.route("/export/assets.csv")
@login_required("admin", "support")
def export_assets():
    if session["role"] == "support":
        abort(403)
    rows = query("""SELECT a.asset_tag, a.type, a.make_model, a.serial_no, a.purchase_date, a.warranty_until, a.location,
                    d.name AS department, u.name AS assigned_to, a.status FROM hardware_assets a
                    LEFT JOIN departments d ON d.id=a.department_id LEFT JOIN users u ON u.id=a.assigned_user_id
                    ORDER BY a.asset_tag""")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(rows[0].keys() if rows else [])
    for r in rows:
        w.writerow(r.values())
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=it_assets.csv"})


@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(400)
def err(e):
    return render_template("error.html", e=e), e.code


if __name__ == "__main__":
    with app.app_context():
        initialize_database()
    app.run(debug=True)