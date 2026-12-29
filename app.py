import os, secrets, sqlite3
from datetime import date
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, g, abort
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)  # logins reset when the server restarts
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hospital.db")

# Each module: table, form fields (name, label, type) and the query for its list
MODULES = {
    "patients": {
        "fields": [("name", "Name", "text"), ("age", "Age", "number"),
                   ("gender", "Gender", ["Female", "Male", "Other"]), ("phone", "Phone", "tel")],
        "query": "SELECT id, name, age, gender, phone FROM patients"},
    "doctors": {
        "fields": [("name", "Name", "text"), ("speciality", "Speciality", "text"), ("phone", "Phone", "tel")],
        "query": "SELECT id, name, speciality, phone FROM doctors"},
    "appointments": {
        "fields": [("patient_id", "Patient", "patients"), ("doctor_id", "Doctor", "doctors"),
                   ("day", "Date", "date"), ("time", "Time", "time"),
                   ("status", "Status", ["Booked", "Completed", "Cancelled"])],
        "query": """SELECT a.id, p.name AS patient, d.name AS doctor, a.day AS date, a.time, a.status
                    FROM appointments a JOIN patients p ON p.id=a.patient_id
                    JOIN doctors d ON d.id=a.doctor_id"""},
    "billing": {
        "fields": [("patient_id", "Patient", "patients"), ("details", "Details", "text"),
                   ("amount", "Amount (₹)", "number"), ("day", "Date", "date"),
                   ("status", "Status", ["Unpaid", "Paid"])],
        "query": """SELECT b.id, p.name AS patient, b.details, b.amount, b.day AS date, b.status
                    FROM billing b JOIN patients p ON p.id=b.patient_id"""},
}

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db

@app.teardown_appcontext
def close_db(_):
    if "db" in g:
        g.db.close()

def init_db():
    con = sqlite3.connect(DB)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, password TEXT);
    CREATE TABLE IF NOT EXISTS patients(id INTEGER PRIMARY KEY, name TEXT, age INTEGER, gender TEXT, phone TEXT);
    CREATE TABLE IF NOT EXISTS doctors(id INTEGER PRIMARY KEY, name TEXT, speciality TEXT, phone TEXT);
    CREATE TABLE IF NOT EXISTS appointments(id INTEGER PRIMARY KEY,
        patient_id INTEGER REFERENCES patients(id), doctor_id INTEGER REFERENCES doctors(id),
        day TEXT, time TEXT, status TEXT);
    CREATE TABLE IF NOT EXISTS billing(id INTEGER PRIMARY KEY,
        patient_id INTEGER REFERENCES patients(id), details TEXT, amount REAL, day TEXT, status TEXT);
    """)
    con.execute("INSERT OR IGNORE INTO users(username, password) VALUES(?, ?)",
                ("admin", generate_password_hash("admin123")))
    con.commit()
    con.close()

@app.before_request
def csrf_protect():
    session.setdefault("token", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("token") != session["token"]:
        abort(400)

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped

@app.route("/", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = db().execute("SELECT * FROM users WHERE username=?", (request.form["username"],)).fetchone()
        if user and check_password_hash(user["password"], request.form["password"]):
            session["user"] = user["username"]
            return redirect(url_for("dashboard"))
        flash("Wrong username or password.")
    elif "user" in session:
        return redirect(url_for("dashboard"))
    return render_template("login.html")

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/dashboard")
@login_required
def dashboard():
    one = lambda sql: db().execute(sql).fetchone()[0]
    stats = [("Patients", one("SELECT COUNT(*) FROM patients"), "patients"),
             ("Doctors", one("SELECT COUNT(*) FROM doctors"), "doctors"),
             ("Appointments", one("SELECT COUNT(*) FROM appointments"), "appointments"),
             ("Unpaid bills", "₹%.2f" % one("SELECT COALESCE(SUM(amount),0) FROM billing WHERE status='Unpaid'"), "billing")]
    today = db().execute(MODULES["appointments"]["query"] + " WHERE a.day=? ORDER BY a.time",
                         (date.today().isoformat(),)).fetchall()
    return render_template("dashboard.html", stats=stats, today=today)

@app.route("/<name>", methods=["GET", "POST"])
@login_required
def module(name):
    if name not in MODULES:
        abort(404)
    info = MODULES[name]
    cols = [f[0] for f in info["fields"]]
    edit_id = request.args.get("edit", type=int)
    if request.method == "POST":
        values = [request.form.get(c, "").strip() for c in cols]
        if not all(values):
            flash("Fill in every field.")
        elif edit_id:
            db().execute(f"UPDATE {name} SET {', '.join(c + '=?' for c in cols)} WHERE id=?", values + [edit_id])
            db().commit()
            flash("Changes saved.")
        else:
            db().execute(f"INSERT INTO {name}({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", values)
            db().commit()
            flash("Record added.")
        return redirect(url_for("module", name=name))
    options = {t: db().execute(f"SELECT id, name FROM {t} ORDER BY name").fetchall()
               for t in ("patients", "doctors")}
    row = db().execute(f"SELECT * FROM {name} WHERE id=?", (edit_id,)).fetchone() if edit_id else None
    rows = db().execute(info["query"] + " ORDER BY 1 DESC").fetchall()
    return render_template("module.html", name=name, fields=info["fields"], rows=rows, row=row, options=options)

@app.route("/<name>/delete/<int:item_id>", methods=["POST"])
@login_required
def delete(name, item_id):
    if name not in MODULES:
        abort(404)
    try:
        db().execute(f"DELETE FROM {name} WHERE id=?", (item_id,))
        db().commit()
        flash("Record deleted.")
    except sqlite3.IntegrityError:
        flash("Delete this record's appointments and bills first.")
    return redirect(url_for("module", name=name))

init_db()

if __name__ == "__main__":
    app.run(debug=False)
