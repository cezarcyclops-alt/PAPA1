from flask import Flask, render_template, request, redirect, url_for, session, g, jsonify, send_file
import sqlite3, os, io
from datetime import datetime
import pandas as pd
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'sales.db')

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'change_this_secret')

# ---------------- Database helpers ----------------
def connect_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db_if_needed():
    need_init = not os.path.exists(DB_PATH)
    conn = connect_db()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS branches (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL UNIQUE
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            password TEXT NOT NULL,
            is_admin INTEGER DEFAULT 0,
            branch_id INTEGER,
            FOREIGN KEY(branch_id) REFERENCES branches(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY,
            report_date TEXT NOT NULL,
            branch_id INTEGER NOT NULL,
            am_sales REAL DEFAULT 0,
            pm_sales REAL DEFAULT 0,
            am_rooms INTEGER DEFAULT 0,
            pm_rooms INTEGER DEFAULT 0,
            created_at TEXT,
            FOREIGN KEY(branch_id) REFERENCES branches(id),
            UNIQUE(report_date, branch_id)
        )
    """)
    conn.commit()

    # Branches list
    branches = [
        "Jacob Main","Jacob Annex","Concepcion","Legazpi","Daet",
        "Pili Main","Pili Annex","Tabuc Main","Tabuc Annex","Diversion"
    ]

    # Populate branches if empty
    cur.execute("SELECT COUNT(*) as c FROM branches")
    if cur.fetchone()['c'] == 0:
        for name in branches:
            cur.execute("INSERT INTO branches (name) VALUES (?)", (name,))
        conn.commit()

    # Populate users if empty
    cur.execute("SELECT COUNT(*) as c FROM users")
    if cur.fetchone()['c'] == 0:
        # Create branch users
        for name in branches:
            pw_h = generate_password_hash('1234')
            cur.execute("SELECT id FROM branches WHERE name = ?", (name,))
            bid = cur.fetchone()['id']
            cur.execute("INSERT INTO users (username, password, is_admin, branch_id) VALUES (?,?,0,?)",
                        (name, pw_h, bid))

        # Create admin
        cur.execute("INSERT INTO users (username, password, is_admin, branch_id) VALUES (?,?,1,NULL)",
                    ('admin', generate_password_hash('admin123')))
        conn.commit()

    conn.close()

@app.before_request
def before_request():
    init_db_if_needed()
    g.db = connect_db()

@app.teardown_request
def teardown_request(exception):
    db = getattr(g, 'db', None)
    if db is not None:
        db.close()

# ---------------- Auth helpers ----------------
def login_user(row):
    session.clear()
    session['user_id'] = row['id']
    session['username'] = row['username']
    session['is_admin'] = bool(row['is_admin'])
    session['branch_id'] = row['branch_id']

def current_user():
    uid = session.get('user_id')
    if not uid:
        return None
    cur = g.db.execute('SELECT * FROM users WHERE id = ?', (uid,))
    return cur.fetchone()

# ---------------- Routes ----------------
@app.route('/login', methods=['GET','POST'])
@app.route('/', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        cur = g.db.execute('SELECT * FROM users WHERE username = ?', (username,))
        user = cur.fetchone()
        if user and check_password_hash(user['password'], password):
            login_user(user)
            if user['is_admin']:
                return redirect(url_for('admin_dashboard'))
            return redirect(url_for('submit_report'))
        else:
            return render_template('login.html', error='Invalid username or password')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/submit', methods=['GET','POST'])
def submit_report():
    user = current_user()
    if not user or user['is_admin']:
        return redirect(url_for('login'))

    branch_id = user['branch_id']
    if request.method == 'POST':
        report_date = request.form.get('report_date')
        try:
            am_sales = float(request.form.get('am_sales') or 0)
            pm_sales = float(request.form.get('pm_sales') or 0)
            am_rooms = int(request.form.get('am_rooms') or 0)
            pm_rooms = int(request.form.get('pm_rooms') or 0)
        except ValueError:
            return render_template('submit.html', error='Invalid numeric value', branch_name=get_branch_name(branch_id))

        try:
            g.db.execute('INSERT INTO reports (report_date, branch_id, am_sales, pm_sales, am_rooms, pm_rooms, created_at) VALUES (?,?,?,?,?,?,?)',
                         (report_date, branch_id, am_sales, pm_sales, am_rooms, pm_rooms, datetime.utcnow().isoformat()))
            g.db.commit()
            return render_template('submit.html', success='Report saved.', branch_name=get_branch_name(branch_id))
        except sqlite3.IntegrityError:
            return render_template('submit.html', error='Duplicate: report for this date already submitted.', branch_name=get_branch_name(branch_id))

    return render_template('submit.html', branch_name=get_branch_name(branch_id))

def get_branch_name(branch_id):
    cur = g.db.execute('SELECT name FROM branches WHERE id = ?', (branch_id,))
    r = cur.fetchone()
    return r['name'] if r else ''

@app.route('/admin')
def admin_dashboard():
    user = current_user()
    if not user or not user['is_admin']:
        return redirect(url_for('login'))
    return render_template('dashboard.html')

# API endpoints
@app.route('/api/summary')
def api_summary():
    cur = g.db.execute('''
        SELECT b.id as branch_id, b.name as branch_name,
               COALESCE(SUM(r.am_sales + r.pm_sales),0) as total_sales
        FROM branches b
        LEFT JOIN reports r ON r.branch_id = b.id
        GROUP BY b.id ORDER BY b.id
    ''')
    rows = [dict(r) for r in cur.fetchall()]
    return jsonify(rows)

@app.route('/api/timeseries')
def api_timeseries():
    branch_id = request.args.get('branch_id', type=int)
    if branch_id:
        cur = g.db.execute('SELECT report_date, am_sales, pm_sales FROM reports WHERE branch_id = ? ORDER BY report_date', (branch_id,))
        rows = [dict(r) for r in cur.fetchall()]
        return jsonify(rows)
    cur = g.db.execute('SELECT report_date, SUM(am_sales+pm_sales) as total FROM reports GROUP BY report_date ORDER BY report_date')
    rows = [dict(r) for r in cur.fetchall()]
    return jsonify(rows)

@app.route('/api/latest_rooms')
def api_latest_rooms():
    cur = g.db.execute('''
        SELECT b.id as branch_id, b.name as branch_name, r.am_rooms, r.pm_rooms
        FROM branches b
        LEFT JOIN (
            SELECT * FROM reports r1 WHERE id IN (
                SELECT MAX(id) FROM reports r2 GROUP BY branch_id)
        ) r ON r.branch_id = b.id
        ORDER BY b.id
    ''')
    rows = [dict(r) for r in cur.fetchall()]
    return jsonify(rows)

@app.route('/export')
def export_csv():
    user = current_user()
    if not user or not user['is_admin']:
        return redirect(url_for('login'))
    df = pd.read_sql_query('''
        SELECT r.id, r.report_date, b.name as branch_name,
               r.am_sales, r.pm_sales, r.am_rooms, r.pm_rooms, r.created_at
        FROM reports r
        JOIN branches b ON b.id = r.branch_id
        ORDER BY r.report_date, r.branch_id
    ''', g.db)
    buf = io.BytesIO()
    df.to_csv(buf, index=False)
    buf.seek(0)
    return send_file(buf, mimetype='text/csv', as_attachment=True, download_name='reports.csv')

if __name__ == '__main__':
    init_db_if_needed()
    app.run(host='0.0.0.0', port=5000, debug=True)
