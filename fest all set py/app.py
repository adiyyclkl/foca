import datetime
import sqlite3
import os
import random
import json
import csv
import io
import traceback
from functools import wraps
from flask import Flask, send_file, render_template, request, redirect, url_for, session, flash, jsonify, send_from_directory, abort, send_file, Response
from database import init_db, get_db_connection, reset_all_data_and_reinit, calculate_team_scores
from werkzeug.utils import secure_filename
app = Flask(__name__, static_folder='static')
# --- CONFIGURATION ---
app.secret_key = 'ignite-fest-secure-static-key-change-this-if-hacked'
app.config['PERMANENT_SESSION_LIFETIME'] = datetime.timedelta(days=365)
app.config['UPLOAD_FOLDER'] = os.path.join(app.root_path, 'static', 'uploads')
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
# --- DYNAMIC SYSTEM CONFIG (Teams, Categories, Timings, Scoring & Event Info) ---
CONFIG_FILE = 'config.json'

def get_db_connection():
    base_dir = os.path.abspath(os.path.dirname(__file__))
    db_path = os.path.join(base_dir, 'ignite.db')
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn

def load_config():
    if not os.path.exists(CONFIG_FILE):
        default_config = {
            "event_info": {"name": "IgniteFest", "year": "2026", "tagline": "The Ultimate Cultural Fest"},
            "teams": {"A": "FOCA", "B": "FESTA", "C": "FIESTA"},
            "categories": ["senior", "junior", "general"],
            "edit_start": "2025-11-17T00:00",
            "edit_end": "2027-12-26T22:30",
            "scoring": {
                "individual": {"rank": {"1": 5, "2": 3, "3": 1}, "grade": {"A": 5, "B": 3, "C": 1}},
                "general": {"rank": {"1": 10, "2": 5, "3": 3}, "grade": {"A": 10, "B": 5, "C": 3}}
            }
        }
        with open(CONFIG_FILE, 'w') as f:
            json.dump(default_config, f)
        return default_config

    with open(CONFIG_FILE, 'r') as f:
        config = json.load(f)
        needs_save = False

        # Check for missing keys and update config if necessary
        if "event_info" not in config:
            config["event_info"] = {"name": "IgniteFest", "year": "2026", "tagline": "The Ultimate Cultural Fest"}
            needs_save = True
        if "edit_start" not in config:
            config["edit_start"] = "2025-11-17T00:00"
            config["edit_end"] = "2027-12-26T22:30"
            needs_save = True
        if "scoring" not in config:
            config["scoring"] = {
                "individual": {"rank": {"1": 5, "2": 3, "3": 1}, "grade": {"A": 5, "B": 3, "C": 1}},
                "general": {"rank": {"1": 10, "2": 5, "3": 3}, "grade": {"A": 10, "B": 5, "C": 3}}
            }
            needs_save = True

        if needs_save:
            save_config(config)
        return config

def save_config(config):
    with open(CONFIG_FILE, 'w') as f:
        json.dump(config, f)

# Initialize DB on startup
with app.app_context():
    # UPDATE PROGRAMS TABLE FOR EXTRA DETAILS
    conn = get_db_connection()
    # NEW: Live Stages Table
    conn.execute('''CREATE TABLE IF NOT EXISTS live_stages (
        stage_name TEXT PRIMARY KEY, current_program TEXT, status TEXT DEFAULT 'Offline', updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')

    # NEW: News Ticker Table
    conn.execute('''CREATE TABLE IF NOT EXISTS ticker_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    if conn.execute("SELECT COUNT(*) FROM live_stages").fetchone()[0] == 0:
        for s in ['Stage 1', 'Stage 2', 'Stage 3', 'Stage 4']:
            conn.execute("INSERT INTO live_stages (stage_name, current_program, status) VALUES (?, ?, ?)", (s, 'Waiting to start...', ' Offline'))
    conn.commit()
    conn.execute('''CREATE TABLE IF NOT EXISTS support_tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT, sender_code TEXT, sender_team TEXT,
        subject TEXT, message TEXT, image_url TEXT, status TEXT DEFAULT 'open', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS minus_marks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, team TEXT, points INTEGER,
        reason TEXT, image_url TEXT, is_published INTEGER DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    # NEW: Audit Logs Table
    conn.execute('''CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT,
        action_type TEXT,
        details TEXT,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    conn.commit()
    try:
        conn.execute("ALTER TABLE programs ADD COLUMN description TEXT DEFAULT ''")
        conn.execute("ALTER TABLE programs ADD COLUMN topic TEXT DEFAULT ''")
        conn.execute("ALTER TABLE programs ADD COLUMN time_limit TEXT DEFAULT ''")
        conn.commit()
    except Exception:
        pass # കോളങ്ങൾ നേരത്തെ ഉണ്ടെങ്കിൽ എറർ വരാതിരിക്കാൻ
    try:
        conn.execute("ALTER TABLE users ADD COLUMN category TEXT DEFAULT ''")
        conn.commit()
    except Exception:
        pass
    try:
        # വോളന്റീർമാർക്ക് സ്റ്റേജ് ലിമിറ്റ് വെക്കാനുള്ള പുതിയ കോളം
        conn.execute("ALTER TABLE users ADD COLUMN assigned_stage TEXT DEFAULT 'All'")
        conn.commit()
    except Exception:
        pass
    try:
        # NEW: Python Error Tracking Table
        conn.execute('''CREATE TABLE IF NOT EXISTS error_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            error_type TEXT,
            error_message TEXT,
            traceback_data TEXT,
            url TEXT)''')
        conn.commit()
    except Exception:
        pass
    try:
        # 1. സെറ്റിങ്സ് സേവ് ചെയ്യാനുള്ള ടേബിൾ (Kill Switch ന് വേണ്ടി)
        conn.execute('''CREATE TABLE IF NOT EXISTS system_settings (
            key TEXT PRIMARY KEY,
            value TEXT)''')
        # ആദ്യമായി റൺ ചെയ്യുമ്പോൾ മെയിന്റനൻസ് മോഡ് '0' ആക്കി വെക്കുന്നു
        conn.execute("INSERT OR IGNORE INTO system_settings (key, value) VALUES ('maintenance_mode', '0')")

        # 2. ഹാക്കിങ് ശ്രമങ്ങൾ ട്രാക്ക് ചെയ്യാനുള്ള ടേബിൾ
        conn.execute('''CREATE TABLE IF NOT EXISTS failed_logins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ip_address TEXT,
            attempted_username TEXT,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        conn.commit()
    except Exception:
        pass
    conn.close()
    init_db()
    load_config()
# ==========================================
# 🚧 EMERGENCY KILL SWITCH (MAINTENANCE MODE)
# ==========================================
@app.before_request
def check_maintenance_mode():
    # ലോഗിൻ പേജും സ്റ്റാറ്റിക് ഫയലുകളും ഒഴിവാക്കുന്നു (അഡ്മിന് ലോഗിൻ ചെയ്യാൻ വേണ്ടി)
    if request.endpoint in ['login', 'static', 'admin_dashboard', 'logout']:
        return

    try:
        conn = get_db_connection()
        mode = conn.execute("SELECT value FROM system_settings WHERE key = 'maintenance_mode'").fetchone()
        conn.close()

        # മോഡ് ഓൺ ആണെങ്കിൽ, അഡ്മിൻ അല്ലാത്ത എല്ലാവർക്കും ബ്ലോക്ക് സ്ക്രീൻ കാണിക്കും
        if mode and mode['value'] == '1':
            if session.get('role') != 'admin':
                return '''
                <div style="display:flex; flex-direction:column; align-items:center; justify-content:center; height:100vh; background-color:#0f172a; color:white; font-family:sans-serif; text-align:center;">
                    <div style="font-size:80px; animation: pulse 2s infinite;">🚧</div>
                    <h1 style="font-size:40px; color:#ef4444; margin-bottom:10px;">SYSTEM LOCKED</h1>
                    <p style="color:#94a3b8; font-size:18px;">Ignite Fest system is under emergency maintenance.<br>Please wait until the admin resolves the issue.</p>
                </div>
                ''', 503
    except:
        pass
# ==========================================
# 🔍 404 NOT FOUND ERROR HANDLER
# ==========================================
@app.errorhandler(404)
def page_not_found(error):
    return '''
    <div style="display:flex; flex-direction:column; align-items:center; justify-content:center; height:100vh; background-color:#0f172a; color:white; font-family:sans-serif; text-align:center;">
        <div style="font-size:80px; margin-bottom:20px;">🧭</div>
        <h1 style="font-size:40px; color:#3b82f6; margin-bottom:10px;">PAGE NOT FOUND</h1>
        <p style="color:#94a3b8; font-size:18px; margin-bottom:30px;">Oops! The page you are looking for doesn't exist or has been moved.</p>
        <a href="/" style="padding:12px 24px; background-color:#6366f1; color:white; text-decoration:none; border-radius:12px; font-weight:bold; transition: 0.3s; box-shadow: 0 4px 15px rgba(99, 102, 241, 0.4);">Return to Home</a>
    </div>
    ''', 404
# ==========================================
# 🛑 403 FORBIDDEN ERROR HANDLER
# ==========================================
@app.errorhandler(403)
def forbidden_error(error):
    return '''
    <div style="display:flex; flex-direction:column; align-items:center; justify-content:center; height:100vh; background-color:#0f172a; color:white; font-family:sans-serif; text-align:center;">
        <div style="font-size:80px; margin-bottom:20px;">🚫</div>
        <h1 style="font-size:40px; color:#ef4444; margin-bottom:10px;">ACCESS DENIED</h1>
        <p style="color:#94a3b8; font-size:18px; margin-bottom:30px;">You don't have the required permissions to view this page.<br>This incident has been logged.</p>
        <a href="/" style="padding:12px 24px; background-color:#6366f1; color:white; text-decoration:none; border-radius:12px; font-weight:bold; transition: 0.3s;">Return to Home</a>
    </div>
    ''', 403
# ==========================================
# 🛑 PYTHON ERROR CATCHER & LOGGER (500 ERROR)
# ==========================================
@app.errorhandler(Exception)
def handle_exception(e):
    # എററിന്റെ പൂർണ്ണ രൂപം (Line number സഹിതം) എടുക്കുന്നു
    tb = traceback.format_exc()
    error_type = type(e).__name__
    error_message = str(e)
    url = request.url

    # ഡാറ്റാബേസിലേക്ക് എറർ സേവ് ചെയ്യുന്നു
    try:
        conn = get_db_connection()
        conn.execute("INSERT INTO error_logs (error_type, error_message, traceback_data, url) VALUES (?, ?, ?, ?)",
                     (error_type, error_message, tb, url))
        conn.commit()
        conn.close()
    except:
        pass # എറർ സേവ് ചെയ്യുമ്പോൾ വീണ്ടും എറർ വന്നാൽ ഒഴിവാക്കാൻ

    # യൂസർക്ക് കാണിക്കാനുള്ള പ്രീമിയം മെസ്സേജ്
    return '''
    <div style="display:flex; flex-direction:column; align-items:center; justify-content:center; height:100vh; background-color:#0f172a; color:white; font-family:sans-serif; text-align:center;">
        <div style="font-size:80px; margin-bottom:20px;">🔥</div>
        <h1 style="font-size:40px; color:#f59e0b; margin-bottom:10px;">SYSTEM ERROR</h1>
        <p style="color:#94a3b8; font-size:18px; margin-bottom:30px;">Something went wrong on our end.<br>Our developers have been notified and are working on it!</p>
        <a href="/" style="padding:12px 24px; background-color:#6366f1; color:white; text-decoration:none; border-radius:12px; font-weight:bold; transition: 0.3s; box-shadow: 0 4px 15px rgba(99, 102, 241, 0.4);">Return to Home</a>
    </div>
    ''', 500
# --- PWA ROUTES ---
@app.route('/manifest.json')
def manifest():
    response = send_from_directory('static', 'manifest.json')
    response.headers['Content-Type'] = 'application/manifest+json'
    return response

@app.route('/sw.js')
def service_worker():
    response = send_from_directory('static', 'sw.js')
    response.headers['Cache-Control'] = 'no-cache'
    response.headers['Content-Type'] = 'application/javascript'
    return response

# --- CONTEXT PROCESSOR ---
@app.context_processor
def inject_globals():
    config = load_config()
    notif_count = 0
    notifications = []
    if 'logged_in' in session:
        conn = get_db_connection()
        try:
            conn.execute("SELECT 1 FROM notifications LIMIT 1")
            count_row = conn.execute("SELECT COUNT(*) FROM notifications WHERE member_code = ? AND is_read = 0", (session.get('member_code'),)).fetchone()
            if count_row:
                notif_count = count_row[0]
            notifications = conn.execute("SELECT * FROM notifications WHERE member_code = ? ORDER BY created_at DESC LIMIT 10", (session.get('member_code'),)).fetchall()
        except: pass
        finally: conn.close()

    return dict(
        event_info=config.get('event_info', {}),
        team_names=config['teams'],
        categories=config['categories'],
        scoring_rules=config['scoring'],
        notif_count=notif_count,
        notifications=notifications
    )

# --- HELPERS ---
def send_notification(conn, member_code, message):
    try: conn.execute("INSERT INTO notifications (member_code, message) VALUES (?, ?)", (member_code, message))
    except: pass

def log_audit(conn, username, action_type, details):
    try:
        conn.execute("INSERT INTO audit_logs (username, action_type, details) VALUES (?, ?, ?)",
                     (username, action_type, details))
    except:
        pass

def broadcast_notification(conn, message):
    try:
        users = conn.execute("SELECT member_code FROM users WHERE role IN ('student', 'leader')").fetchall()
        for u in users:
            conn.execute("INSERT INTO notifications (member_code, message) VALUES (?, ?)", (u['member_code'], message))
    except: pass

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'logged_in' not in session: return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def role_required(*roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            user_role = session.get('role')
            if user_role not in roles: abort(403)
            return f(*args, **kwargs)
        return decorated_function
    return decorator

# --- UTILITY ROUTES ---
@app.route('/mark_read')
@login_required
def mark_read():
    conn = get_db_connection()
    try:
        conn.execute("UPDATE notifications SET is_read = 1 WHERE member_code = ?", (session['member_code'],))
        conn.commit()
    finally: conn.close()
    return redirect(request.referrer or url_for('profile'))

@app.route('/api/poll_notifications')
@login_required
def poll_notifications():
    conn = get_db_connection()
    try:
        notifs = conn.execute("SELECT id, message, created_at FROM notifications WHERE member_code = ? AND is_read = 0 ORDER BY created_at DESC", (session['member_code'],)).fetchall()
        return jsonify([dict(row) for row in notifs])
    except: return jsonify([])
    finally: conn.close()

@app.route('/magic_fix')
def magic_fix():
    from database import reset_all_data_and_reinit
    try: reset_all_data_and_reinit(); return "<h1> Database Reset!</h1><p><a href='/login'>Go to Login</a></p>"
    except Exception as e: return f"Error: {e}"

# --- PUBLIC ROUTES ---
@app.route('/')
def index():
    conn = get_db_connection()
    config = load_config()
    published_scores = {t: 0 for t in config['teams'].keys()}

    try:
        ind_sums = conn.execute("""
            SELECT u.team, SUM(s.score) as total
            FROM scores s
            JOIN users u ON s.member_code = u.member_code
            JOIN programs p ON s.program_code = p.code
            WHERE p.is_published = 1 AND u.team IS NOT NULL AND u.team != ''
            GROUP BY u.team
        """).fetchall()
        for row in ind_sums:
            if row['team'] in published_scores: published_scores[row['team']] += row['total']

        grp_sums = conn.execute("""
            SELECT ts.team, SUM(ts.score) as total
            FROM team_scores ts
            JOIN programs p ON ts.program_code = p.code
            WHERE p.is_published = 1 AND ts.team IS NOT NULL AND ts.team != ''
            GROUP BY ts.team
        """).fetchall()
        for row in grp_sums:
            if row['team'] in published_scores: published_scores[row['team']] += row['total']

        # APPLY MINUS MARKS (Only Published ones)
        minus_q = conn.execute("SELECT team, SUM(points) as total_minus FROM minus_marks WHERE is_published = 1 GROUP BY team").fetchall()
        for row in minus_q:
            if row['team'] in published_scores: published_scores[row['team']] -= row['total_minus']
    except: pass

    gallery_images = []
    try:
        gallery_path = os.path.join(app.root_path, 'static', 'images', 'gallery')
        if os.path.exists(gallery_path):
            files = [f for f in os.listdir(gallery_path) if f.lower().endswith(('.png', '.jpg', '.jpeg', '.webp'))]
            for f in files:
                try:
                    count = conn.execute("SELECT COUNT(*) FROM gallery_likes WHERE image_name = ?", (f,)).fetchone()[0]
                    gallery_images.append({'filename': f, 'url': f"images/gallery/{f}", 'likes': count})
                except: gallery_images.append({'filename': f, 'url': f"images/gallery/{f}", 'likes': 0})
            gallery_images.sort(key=lambda x: x['likes'], reverse=True)
            gallery_images = gallery_images[:7]
    except: pass

    committee_members = []
    try:
        comm_path = os.path.join(app.root_path, 'static', 'images', 'commety')
        if os.path.exists(comm_path):
            files = sorted([f for f in os.listdir(comm_path) if f.lower().endswith(('.png', '.jpg', '.jpeg'))])
            for f in files:
                name = os.path.splitext(f)[0].replace('_', ' ').replace('-', ' ').title()
                committee_members.append({'url': f"images/commety/{f}", 'role': name})
    except: pass

    # Fetching Live Stages & Programs for the UI
    try:
        live_stages = conn.execute("SELECT * FROM live_stages ORDER BY stage_name").fetchall()
        programs = conn.execute("SELECT code, name FROM programs ORDER BY date, time").fetchall()
    except:
        live_stages = []; programs = []
    conn.close()
    return render_template('index.html', scores=published_scores, gallery_images=gallery_images, committee_members=committee_members, live_stages=live_stages, programs=programs)

@app.route('/gallery')
def gallery():
    conn = get_db_connection()
    gallery_data = []
    try:
        gallery_path = os.path.join(app.root_path, 'static', 'images', 'gallery')
        if os.path.exists(gallery_path):
            files = [f for f in os.listdir(gallery_path) if f.lower().endswith(('.png', '.jpg', '.jpeg'))]
            for f in files:
                try:
                    count = conn.execute("SELECT COUNT(*) FROM gallery_likes WHERE image_name = ?", (f,)).fetchone()[0]
                    liked = False
                    if 'logged_in' in session and conn.execute("SELECT 1 FROM gallery_likes WHERE image_name = ? AND member_code = ?", (f, session['member_code'])).fetchone():
                        liked = True
                    gallery_data.append({'filename': f, 'url': f"images/gallery/{f}", 'likes': count, 'liked_by_user': liked})
                except: gallery_data.append({'filename': f, 'url': f"images/gallery/{f}", 'likes': 0, 'liked_by_user': False})
    except: pass
    finally: conn.close()
    return render_template('gallery.html', images=gallery_data)

@app.route('/toggle_like', methods=['POST'])
def toggle_like():
    if 'logged_in' not in session: return {'status': 'error', 'message': 'Login required'}, 401
    image_name = request.json.get('image_name')
    conn = get_db_connection()
    try:
        if conn.execute("SELECT 1 FROM gallery_likes WHERE image_name=? AND member_code=?", (image_name, session['member_code'])).fetchone():
            conn.execute("DELETE FROM gallery_likes WHERE image_name=? AND member_code=?", (image_name, session['member_code'])); action = 'unliked'
        else:
            conn.execute("INSERT INTO gallery_likes (image_name, member_code) VALUES (?, ?)", (image_name, session['member_code'])); action = 'liked'
        conn.commit()
        return {'status': 'success', 'action': action, 'count': conn.execute("SELECT COUNT(*) FROM gallery_likes WHERE image_name=?", (image_name,)).fetchone()[0]}
    except Exception as e: return {'status': 'error', 'message': str(e)}
    finally: conn.close()

@app.route('/rules')
def rules():
    files_path = os.path.join(app.root_path, 'static', 'files')
    pdf_files = [f for f in os.listdir(files_path) if f.lower().endswith('.pdf')] if os.path.exists(files_path) else []
    return render_template('rules.html', files=pdf_files)

@app.route('/about')
def about(): return render_template('about.html')

# --- AUTH ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE username = ? AND password = ?', (request.form['username'], request.form['password'])).fetchone()
        conn.close()
        if user:
            lt = request.form['login_type']
            if (lt == 'admin' and user['role'] != 'admin') or (lt == 'judge' and user['role'] != 'judge'): flash('Invalid Portal', 'error')
            elif (lt == 'student_leader' and user['role'] in ['admin', 'judge']): flash('Invalid Portal', 'error')
            else:
                session.permanent = True
                session['logged_in'] = True; session['username'] = user['username']; session['role'] = user['role']
                session['team'] = user['team']; session['member_code'] = user['member_code']
                session['is_volunteer'] = True if user['is_volunteer'] else False
                session['name'] = user['name']

                if user['role'] == 'admin': return redirect(url_for('admin_dashboard'))
                if user['role'] == 'leader': return redirect(url_for('leader_dashboard'))
                if user['role'] == 'judge': return redirect(url_for('judge_dashboard'))
                return redirect(url_for('profile'))
       # (ലോഗിൻ ഫെയിൽ ആവുന്ന ഭാഗത്ത് ഇത് ചേർക്കുക)
        else:
            # Failed Login ട്രാക്ക് ചെയ്യുന്നു
            ip_addr = request.remote_addr
            attempted_user = request.form.get('username', 'Unknown')

            # പുതിയ കണക്ഷൻ എടുക്കുന്നു (പഴയത് ക്ലോസ് ആയിട്ടുണ്ടെങ്കിൽ എറർ വരാതിരിക്കാൻ)
            log_conn = get_db_connection()
            try:
                log_conn.execute("INSERT INTO failed_logins (ip_address, attempted_username) VALUES (?, ?)", (ip_addr, attempted_user))
                log_conn.commit()
            finally:
                log_conn.close() # സേവ് ചെയ്ത ശേഷം സുരക്ഷിതമായി ക്ലോസ് ചെയ്യുന്നു

            flash("Invalid credentials! Attempt logged.", "error")
    return render_template('login.html')

@app.route('/logout')
def logout(): session.clear(); return redirect(url_for('index'))

# --- DASHBOARDS ---
@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    config = load_config()  # <--- ഈ പുതിയ വരി ഇവിടെ കൃത്യമായി ചേർക്കുക!
    conn = get_db_connection()
    user = conn.execute('SELECT * FROM users WHERE member_code = ?', (session['member_code'],)).fetchone()

    if request.method == 'POST':
        current_pw = request.form.get('current_password')
        new_pw = request.form.get('new_password')
        confirm_pw = request.form.get('confirm_password')

        if user['password'] != current_pw: flash('Incorrect current password', 'error')
        elif new_pw != confirm_pw: flash('New passwords do not match!', 'error')
        else:
            conn.execute("UPDATE users SET password = ? WHERE member_code = ?", (new_pw, session['member_code']))
            conn.commit()
            flash('Password updated successfully', 'success')

    my_programs = []
    raw = conn.execute("""SELECT p.*, s.grade, s.score, s.rank FROM participants pt JOIN programs p ON pt.program_code=p.code LEFT JOIN scores s ON pt.program_code=s.program_code AND pt.member_code=s.member_code WHERE pt.member_code=? ORDER BY p.date, p.time""", (session['member_code'],)).fetchall()
    for p in raw:
        d = dict(p)
        if p['is_published']: d['is_published'] = True
        else: d['is_published'] = False; d['score'] = None; d['grade'] = None; d['rank'] = None
        my_programs.append(d)

    all_programs_raw = conn.execute('SELECT * FROM programs').fetchall()
    now = datetime.datetime.now()
    upcoming = []; past = []
    for p in all_programs_raw:
        p_dict = dict(p)
        try:
            p_dt = datetime.datetime.strptime(f"{p['date']} {p['time']}", "%Y-%m-%d %H:%M")
            p_dict['dt_obj'] = p_dt
            if p_dt < now: p_dict['status'] = 'completed'; past.append(p_dict)
            else: p_dict['status'] = 'upcoming'; upcoming.append(p_dict)
        except ValueError: p_dict['status'] = 'upcoming'; upcoming.append(p_dict)
    upcoming.sort(key=lambda x: x.get('dt_obj', datetime.datetime.max))
    past.sort(key=lambda x: x.get('dt_obj', datetime.datetime.min), reverse=True)
    sorted_schedule = upcoming + past

    all_scores = calculate_team_scores(conn)
    ind_res = conn.execute("SELECT s.program_code, p.name as prog_name, s.rank, s.member_code, u.name as student_name, s.grade, u.team, s.score FROM scores s JOIN users u ON s.member_code=u.member_code JOIN programs p ON s.program_code=p.code WHERE p.is_published = 1").fetchall()
    tm_res = conn.execute("SELECT ts.program_code, p.name as prog_name, ts.rank, ts.team as member_code, 'Team ' || ts.team as student_name, ts.grade, ts.team, ts.score FROM team_scores ts JOIN programs p ON ts.program_code=p.code WHERE p.is_published = 1").fetchall()
    all_results = ind_res + tm_res
    all_results.sort(key=lambda x: (x['rank'] if x['rank'] else 99, -(x['score'] if x['score'] is not None else 0)))

    results_by_program = {}
    for r in all_results:
        if r['program_code'] not in results_by_program: results_by_program[r['program_code']] = {'name': r['prog_name'], 'entries': []}
        results_by_program[r['program_code']]['entries'].append(r)

    conn.close()

    img_exists = False; img_name = ""
    for ext in ['jpg', 'jpeg', 'png']:
        if os.path.exists(os.path.join(app.root_path, 'static', 'images', f"{session['member_code']}.{ext}")): img_exists = True; img_name = f"images/{session['member_code']}.{ext}"; break

    return render_template('profile.html', user=user, programs=my_programs, all_programs=sorted_schedule, all_scores=all_scores, results_by_program=results_by_program, image_exists=img_exists, image_filename=img_name,team_colors=config.get('team_colors', {}))

@app.route('/results')
def results_hub():
    conn = get_db_connection()
    config = load_config()
    try:
        published_scores = {}
        teams = list(config['teams'].keys())
        for t in teams: published_scores[t] = 0

        ind_sums = conn.execute("""
            SELECT u.team, SUM(s.score) as total FROM scores s JOIN users u ON s.member_code = u.member_code JOIN programs p ON s.program_code = p.code WHERE p.is_published = 1 AND u.team IS NOT NULL AND u.team != '' GROUP BY u.team
        """).fetchall()
        for row in ind_sums:
            if row['team'] in published_scores: published_scores[row['team']] += row['total']

        grp_sums = conn.execute("""
            SELECT ts.team, SUM(ts.score) as total FROM team_scores ts JOIN programs p ON ts.program_code = p.code WHERE p.is_published = 1 AND ts.team IS NOT NULL AND ts.team != '' GROUP BY ts.team
        """).fetchall()
        for row in grp_sums:
            if row['team'] in published_scores: published_scores[row['team']] += row['total']

        ind_res = conn.execute("SELECT s.program_code, p.name as prog_name, p.category, s.rank, s.member_code, u.name as student_name, s.grade, u.team, s.score FROM scores s JOIN users u ON s.member_code = u.member_code JOIN programs p ON s.program_code = p.code WHERE p.is_published = 1").fetchall()
        tm_res = conn.execute("SELECT ts.program_code, p.name as prog_name, p.category, ts.rank, ts.team as member_code, 'Team ' || ts.team as student_name, ts.grade, ts.team, ts.score FROM team_scores ts JOIN programs p ON ts.program_code = p.code WHERE p.is_published = 1").fetchall()

        all_results = [dict(row) for row in ind_res] + [dict(row) for row in tm_res]
        all_results.sort(key=lambda x: (x['rank'] if x['rank'] else 99, -(x['score'] if x['score'] is not None else 0)))

        results_by_program = {}
        for r in all_results:
            pc = r['program_code']
            if pc not in results_by_program: results_by_program[pc] = {'name': r['prog_name'], 'category': r['category'], 'entries': []}
            results_by_program[pc]['entries'].append(r)

        # APPLY MINUS MARKS (Only Published ones)
        minus_q = conn.execute("SELECT team, SUM(points) as total_minus FROM minus_marks WHERE is_published = 1 GROUP BY team").fetchall()
        for row in minus_q:
            if row['team'] in published_scores: published_scores[row['team']] -= row['total_minus']
    finally: conn.close()
    return render_template('results.html', all_scores=published_scores, results_by_program=results_by_program)

@app.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    if request.method == 'POST':
        name = request.form.get('name')
        email = request.form.get('email')
        phone = request.form.get('phone')

        conn = get_db_connection()
        try:
            conn.execute("UPDATE users SET name=?, email=?, phone=? WHERE member_code=?", (name, email, phone, session['member_code']))
            conn.commit()
            session['name'] = name
            flash('Profile updated!', 'success')
        except Exception as e: flash(f'Error updating profile: {e}', 'error')
        finally: conn.close()
        return redirect(url_for('settings'))

    conn = get_db_connection()
    user = conn.execute('SELECT * FROM users WHERE member_code = ?', (session['member_code'],)).fetchone()
    conn.close()
    return render_template('settings.html', user=user)

@app.route('/update_profile', methods=['POST'])
@login_required
def update_profile():
    name = request.form.get('name')
    email = request.form.get('email')
    phone = request.form.get('phone')

    conn = get_db_connection()
    try:
        conn.execute("UPDATE users SET name=?, email=?, phone=? WHERE member_code=?", (name, email, phone, session['member_code']))
        conn.commit()
        session['name'] = name
        flash('Profile updated successfully!', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'error')
    finally:
        conn.close()
    return redirect(url_for('settings'))

@app.route('/leader_dashboard', methods=['GET', 'POST'])
@login_required
@role_required('leader')
def leader_dashboard():
    team = session['team']
    config = load_config()
    try:
        start_dt = datetime.datetime.fromisoformat(config.get("edit_start", "2025-11-17T00:00"))
        end_dt = datetime.datetime.fromisoformat(config.get("edit_end", "2027-12-26T22:30"))
    except Exception:
        start_dt = datetime.datetime.now()
        end_dt = datetime.datetime.now()

    is_allowed = start_dt < datetime.datetime.now() < end_dt

    conn = get_db_connection()
    try:
        if request.method == 'POST':
            action = request.form.get('action')
            if action == 'submit_ticket':
                subject = request.form.get('subject')
                message = request.form.get('message')
                image = request.files.get('image')
                filename = ''
                if image and image.filename:
                    filename = secure_filename(image.filename)
                    filename = f"ticket_{int(datetime.datetime.now().timestamp())}_{filename}"
                    image.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                conn.execute("INSERT INTO support_tickets (sender_code, sender_team, subject, message, image_url) VALUES (?,?,?,?,?)", (session['member_code'], team, subject, message, filename))
                conn.commit(); flash('Your report/ticket has been submitted to Admin.', 'success')

            elif action == 'manage_participants':
                if not is_allowed: flash('Editing Locked', 'error')
                else:
                    p_code = request.form.get('program_code'); mem_rem = request.form.get('member_code_remove', '').strip()
                    to_add = [request.form.get(f'member_code_{i}', '').strip() for i in range(1,6) if request.form.get(f'member_code_{i}', '').strip()]
                    if to_add:
                        cnt = 0
                        for m in to_add:
                            if conn.execute("SELECT 1 FROM users WHERE member_code=? AND team=?", (m, team)).fetchone():
                                try: conn.execute("INSERT INTO participants (program_code, member_code) VALUES (?, ?)", (p_code, m)); cnt+=1; send_notification(conn, m, f"Added to {p_code} by Leader.")
                                except: pass
                            else: flash(f'{m} invalid', 'error')
                        if cnt: flash(f'Added {cnt}', 'success'); conn.commit()
                    elif mem_rem:
                        conn.execute("DELETE FROM participants WHERE program_code=? AND member_code=?", (p_code, mem_rem)); send_notification(conn, mem_rem, f"Removed from {p_code}."); conn.commit(); flash('Removed', 'success')

        members = conn.execute('SELECT * FROM users WHERE team=? AND role=?', (team, 'student')).fetchall()
        programs = conn.execute('SELECT * FROM programs').fetchall()
        raw_parts = conn.execute("SELECT p.program_code, p.member_code, u.name, pr.name as prog_name FROM participants p JOIN users u ON p.member_code=u.member_code JOIN programs pr ON p.program_code=pr.code WHERE u.team=? ORDER BY p.program_code", (team,)).fetchall()
        team_parts = {}
        for r in raw_parts:
            if r['program_code'] not in team_parts: team_parts[r['program_code']] = {'name': r['prog_name'], 'members': []}
            team_parts[r['program_code']]['members'].append(f"{r['name']} ({r['member_code']})")

        scores_raw = conn.execute("SELECT s.member_code, s.program_code, s.score, s.grade FROM scores s JOIN programs p ON s.program_code = p.code WHERE p.is_published = 1").fetchall()
        student_scores = {}
        for r in scores_raw:
            mem = r['member_code']
            if mem not in student_scores: student_scores[mem] = {'total': 0, 'programs': {}}
            student_scores[mem]['programs'][r['program_code']] = {'score': r['score'], 'grade': r['grade']}
            student_scores[mem]['total'] += r['score']

        my_tickets = conn.execute("SELECT * FROM support_tickets WHERE sender_code = ? ORDER BY created_at DESC", (session['member_code'],)).fetchall()

    finally: conn.close()
    return render_template('leader_dashboard.html', members=members, programs=programs, team_parts=team_parts, is_allowed=is_allowed, start=start_dt, end=end_dt, student_scores=student_scores, my_tickets=my_tickets)
@app.route('/judge_dashboard', methods=['GET', 'POST'])
@login_required
@role_required('judge')
def judge_dashboard():
    conn = get_db_connection()
    try:
        if request.method == 'POST':
            p_code = request.form.get('program_code')
            ptype = request.form.get('program_type')

            # Form-ൽ നിന്നും array ആയി വരുന്ന ഡാറ്റകൾ വായിക്കുന്നു
            mems = request.form.getlist('member_code[]')
            rnks = request.form.getlist('rank[]')
            grds = request.form.getlist('grade[]')
            scrs = request.form.getlist('score[]')

            for i in range(len(mems)):
                mem = mems[i].strip()
                if not mem: continue # ശൂന്യമായ നിരകൾ ഒഴിവാക്കാൻ

                # ഡാറ്റകൾ ഉണ്ടോ എന്ന് ചെക്ക് ചെയ്യുന്നു
                grd = grds[i] if i < len(grds) and grds[i] else None
                scr = scrs[i] if i < len(scrs) and scrs[i] else 0
                rnk = rnks[i] if i < len(rnks) and rnks[i] else None

                if ptype == 'general':
                    conn.execute("INSERT OR REPLACE INTO team_scores (program_code, team, grade, score, rank) VALUES (?,?,?,?,?)", (p_code, mem, grd, scr, rnk))
                else:
                    conn.execute("INSERT OR REPLACE INTO scores (program_code, member_code, grade, score, rank) VALUES (?,?,?,?,?)", (p_code, mem, grd, scr, rnk))
            # Audit Log
                log_audit(conn, session.get('username'), 'JUDGE_ENTRY', f"Entered score {scr} for {mem} in program {p_code}")
            conn.commit()
            flash('All Scores Saved Successfully!', 'success')

        programs = conn.execute("SELECT p.* FROM programs p JOIN judge_assignments ja ON p.code = ja.program_code WHERE ja.judge_username = ?", (session['username'],)).fetchall()
        raw = conn.execute("""SELECT p.program_code, p.member_code, u.name, u.team, pr.name as prog_name, pr.type, a.code_letter FROM participants p JOIN users u ON p.member_code = u.member_code JOIN programs pr ON p.program_code = pr.code LEFT JOIN attendance a ON p.program_code = a.program_code AND p.member_code = a.member_code WHERE p.program_code IN (SELECT program_code FROM judge_assignments WHERE judge_username = ?) ORDER BY CASE WHEN a.code_letter IS NULL THEN 1 ELSE 0 END, a.code_letter ASC, p.member_code ASC""", (session['username'],)).fetchall()
        parts = {}
        for r in raw:
            pc = r['program_code']
            if pc not in parts: parts[pc] = {'name': r['prog_name'], 'type': r['type'], 'participants': []}
            sc = None
            if r['type'] == 'general':
                s = conn.execute("SELECT * FROM team_scores WHERE program_code=? AND team=?", (pc, r['team'])).fetchone()
                if s: sc = dict(s)
            else:
                s = conn.execute("SELECT * FROM scores WHERE program_code=? AND member_code=?", (pc, r['member_code'])).fetchone()
                if s: sc = dict(s)
            parts[pc]['participants'].append({'code': r['member_code'], 'name': r['name'], 'team': r['team'], 'score': sc, 'code_letter': r['code_letter']})
    finally: conn.close()
    return render_template('judge_dashboard.html', programs=programs, data=parts)
# --- ADMIN DASHBOARD ---
@app.route('/admin_dashboard', methods=['GET', 'POST'])
@login_required
@role_required('admin')
def admin_dashboard():
    conn = get_db_connection()
    config = load_config()
    TEAM_NAMES = config['teams']

    try:
        # --- Handle Admin Actions ---
        if request.method == 'POST':
            action = request.form.get('action')

            if action == 'resolve_ticket':
                t_id = request.form.get('ticket_id')
                conn.execute("UPDATE support_tickets SET status = 'resolved' WHERE id = ?", (t_id,))
                conn.commit(); flash('Ticket marked as resolved.', 'success')

            elif action == 'add_minus_mark':
                team = request.form.get('team')
                points = int(request.form.get('points', 0))
                reason = request.form.get('reason')
                image = request.files.get('image')
                filename = ''
                if image and image.filename:
                    filename = secure_filename(image.filename)
                    filename = f"minus_{int(datetime.datetime.now().timestamp())}_{filename}"
                    image.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))

                conn.execute("INSERT INTO minus_marks (team, points, reason, image_url) VALUES (?,?,?,?)", (team, points, reason, filename))
                log_audit(conn, session.get('username'), 'MINUS_MARK', f"Added {points} minus points to Team {team}. Reason: {reason}")
                conn.commit(); flash('Minus marks saved as draft (Not active until published).', 'success')

            elif action == 'toggle_minus_publish':
                mm_id = request.form.get('mm_id')
                new_status = request.form.get('new_status')
                conn.execute("UPDATE minus_marks SET is_published = ? WHERE id = ?", (new_status, mm_id))
                conn.commit(); flash('Minus mark status updated.', 'success')

            elif action == 'delete_minus_mark':
                mm_id = request.form.get('mm_id')
                conn.execute("DELETE FROM minus_marks WHERE id = ?", (mm_id,))
                conn.commit(); flash('Minus mark completely removed.', 'success')

            elif action == 'delete_program':
                try:
                    p_code = request.form.get('program_code')
                    conn.execute("DELETE FROM programs WHERE code = ?", (p_code,))
                    conn.execute("DELETE FROM participants WHERE program_code = ?", (p_code,))
                    conn.execute("DELETE FROM judge_assignments WHERE program_code = ?", (p_code,))
                    conn.commit(); flash(f'Program {p_code} deleted', 'success')
                except Exception as e: flash(f'Delete Error: {e}', 'error')

            elif action == 'add_user':
                try:
                    role = request.form['role']
                    user_cat = request.form.get('user_category', '') # പുതിയ കാറ്റഗറി കോഡ്
                    is_vol = 1 if 'is_volunteer' in request.form else 0

                    conn.execute("INSERT INTO users (username, password, name, role, member_code, team, category, is_volunteer) VALUES (?,?,?,?,?,?,?,?)",
                                 (request.form['username'], request.form['password'], request.form['name'], role, request.form.get('member_code'), request.form.get('team'), user_cat, is_vol))
                    conn.commit()
                    flash('User created successfully!', 'success')
                except sqlite3.IntegrityError as e:
                    if 'users.username' in str(e): flash('That username is already taken.', 'error')
                    else: flash(f'Database Error: {e}', 'error')
                except Exception as e: flash(f'Error: {e}', 'error')

            elif action == 'edit_schedule':
                try:
                    conn.execute("INSERT OR REPLACE INTO programs (code, date, time, name, stage, type, category) VALUES (?,?,?,?,?,?,?)",
                                 (request.form['program_code'], request.form['program_date'], request.form['program_time'], request.form['program_name'],
                                  f"{request.form['stage_type']} {request.form['stage_number']}", 'general' if request.form['program_category'] == 'general' else 'individual', request.form['program_category']))
                    conn.commit(); flash('Event saved', 'success')
                except Exception as e: flash(f'Error: {e}', 'error')

            elif action == 'promote_volunteer':
                identifier = request.form.get('volunteer_identifier', '').strip()
                if identifier:
                    user = conn.execute("SELECT id, name FROM users WHERE username = ? OR member_code = ?", (identifier, identifier)).fetchone()
                    if user:
                        conn.execute("UPDATE users SET is_volunteer = 1, can_scan = 1 WHERE id = ?", (user['id'],))
                        conn.commit(); flash(f"{user['name']} is now a Volunteer!", "success")
                    else: flash(f"User '{identifier}' not found.", "error")

            elif action == 'revoke_volunteer':
                vol_username = request.form.get('vol_username', '').strip()
                if vol_username:
                    conn.execute("UPDATE users SET is_volunteer = 0, can_scan = 0 WHERE username = ?", (vol_username,))
                    conn.commit(); flash("Volunteer status revoked.", "success")

            elif action == 'manage_participants':
                p_code = request.form.get('prog_code'); mem_rem = request.form.get('mem_remove', '').strip()
                if mem_rem:
                    conn.execute("DELETE FROM participants WHERE program_code=? AND member_code=?", (p_code, mem_rem))
                    flash(f'Removed {mem_rem}', 'success')
                added_count = 0
                for i in range(1, 4):
                    code = request.form.get(f'mem_code_{i}', '').strip()
                    if code:
                        if conn.execute("SELECT 1 FROM users WHERE member_code=?", (code,)).fetchone():
                            try: conn.execute("INSERT OR IGNORE INTO participants (program_code, member_code) VALUES (?, ?)", (p_code, code)); added_count += 1
                            except: pass
                        else: flash(f'User {code} invalid', 'error')
                if added_count: flash(f'Added {added_count} users', 'success')
                conn.commit()

            elif action == 'assign_judge':
                conn.execute("INSERT OR REPLACE INTO judge_assignments (judge_username, program_code) VALUES (?, ?)", (request.form['judge_username'], request.form['program_code']))
                conn.commit(); flash('Judge assigned', 'success')

            elif action == 'remove_judge':
                conn.execute("DELETE FROM judge_assignments WHERE id=?", (request.form['assignment_id'],))
                conn.commit(); flash('Judge removed', 'success')

            elif action == 'add_score':
                try:
                    conn.execute("INSERT OR REPLACE INTO scores (program_code, member_code, grade, score, rank) VALUES (?,?,?,?,?)",
                                 (request.form['score_prog_code'], request.form['score_mem_code'], request.form['score_grade'] or None, request.form['score_value'], request.form['score_rank'] or None))
                    log_audit(conn, session.get('username'), 'ADMIN_SCORE_ENTRY', f"Added score {request.form['score_value']} for {request.form['score_mem_code']} in {request.form['score_prog_code']}")
                    conn.commit(); flash('Score saved', 'success')
                except Exception as e: flash(f'Score Error: {e}', 'error')

            elif action == 'delete_score':
                p = request.form['del_prog_code']
                if request.form['score_type'] == 'general': conn.execute("DELETE FROM team_scores WHERE program_code=? AND team=?", (p, request.form['del_mem_code']))
                else: conn.execute("DELETE FROM scores WHERE program_code=? AND member_code=?", (p, request.form['del_mem_code']))
                log_audit(conn, session.get('username'), 'DELETE_SCORE', f"Deleted score for {request.form['del_mem_code']} in {p}")
                conn.commit(); flash('Score deleted', 'success')

            elif action == 'toggle_publish':
                conn.execute("UPDATE programs SET is_published = ? WHERE code = ?", (request.form['new_status'], request.form['program_code']))
                conn.commit()
            elif action == 'send_notification':
                broadcast_notification(conn, request.form['notif_message'])
                conn.commit(); flash('Broadcast sent', 'success')
            elif action == 'clear_notifications':
                conn.execute("DELETE FROM notifications")
                conn.commit(); flash('History cleared', 'success')

            elif action == 'delete_user':
                conn.execute("DELETE FROM users WHERE username = ?", (request.form['username_to_delete'],))
                conn.commit(); flash('User deleted', 'success')

            # --- DYNAMIC SETTINGS ACTIONS ---
            elif action == 'update_event_info':
                event_name = request.form.get('event_name', '').strip()
                event_year = request.form.get('event_year', '').strip()
                event_tagline = request.form.get('event_tagline', '').strip()
                if event_name:
                    config = load_config()
                    if "event_info" not in config: config["event_info"] = {}
                    config['event_info']['name'] = event_name
                    config['event_info']['year'] = event_year
                    config['event_info']['tagline'] = event_tagline
                    save_config(config); flash('Event Information updated successfully!', 'success')

            elif action == 'add_team':
                config = load_config()
                teams = config.get('teams', {})
                team_colors = config.get('team_colors', {}) # New
                t_letter = request.form.get('team_letter', '').upper().strip()
                t_name = request.form.get('team_name', '').strip()
                t_color = request.form.get('team_color', '#6C4FE8').strip() # New Color

                if t_letter and t_name:
                    teams[t_letter] = t_name
                    team_colors[t_letter] = t_color
                    config['teams'] = teams
                    config['team_colors'] = team_colors
                    save_config(config)
                    flash(f'Team {t_name} added with color!', 'success')

            elif action == 'remove_team':
                team_letter = request.form.get('team_letter').strip().upper()
                config = load_config()
                if team_letter in config['teams']:
                    del config['teams'][team_letter]

                    # ഇവിടെ t_letter എന്നായിരുന്നത് team_letter എന്ന് മാറ്റിയിട്ടുണ്ട്
                    if team_letter in config.get('team_colors', {}):
                        del config['team_colors'][team_letter]

                    save_config(config)
                    flash(f'Team removed!', 'success')

            elif action == 'add_category':
                cat_name = request.form.get('category_name').strip().lower()
                if cat_name:
                    config = load_config()
                    if cat_name not in config['categories']:
                        config['categories'].append(cat_name)
                        save_config(config); flash(f'Category {cat_name} added!', 'success')

            elif action == 'remove_category':
                cat_name = request.form.get('category_name').strip().lower()
                config = load_config()
                if cat_name in config['categories']:
                    config['categories'].remove(cat_name)
                    save_config(config); flash(f'Category removed!', 'success')

            elif action == 'update_edit_window':
                edit_start = request.form.get('edit_start'); edit_end = request.form.get('edit_end')
                if edit_start and edit_end:
                    config = load_config()
                    config['edit_start'] = edit_start; config['edit_end'] = edit_end
                    save_config(config); flash('Registration time window updated!', 'success')

            elif action == 'update_scoring':
                config = load_config()
                config['scoring'] = {
                    'individual': {
                        'rank': {'1': int(request.form.get('ind_r1', 5)), '2': int(request.form.get('ind_r2', 3)), '3': int(request.form.get('ind_r3', 1))},
                        'grade': {'A': int(request.form.get('ind_ga', 5)), 'B': int(request.form.get('ind_gb', 3)), 'C': int(request.form.get('ind_gc', 1))}
                    },
                    'general': {
                        'rank': {'1': int(request.form.get('gen_r1', 10)), '2': int(request.form.get('gen_r2', 5)), '3': int(request.form.get('gen_r3', 3))},
                        'grade': {'A': int(request.form.get('gen_ga', 10)), 'B': int(request.form.get('gen_gb', 5)), 'C': int(request.form.get('gen_gc', 3))}
                    }
                }
                save_config(config)
                flash('Scoring rules updated successfully!', 'success')

            elif action == 'add_ticker':
                msg = request.form.get('ticker_message', '').strip()
                if msg:
                    conn.execute("INSERT INTO ticker_messages (message) VALUES (?)", (msg,))
                    conn.commit(); flash('Breaking news added to live ticker!', 'success')
            elif action == 'delete_ticker':
                conn.execute("DELETE FROM ticker_messages WHERE id = ?", (request.form.get('ticker_id'),))
                conn.commit(); flash('Ticker message removed.', 'success')
            elif action == 'update_program_details':
                p_code = request.form.get('prog_code')
                desc = request.form.get('description', '')
                topic = request.form.get('topic', '')
                t_limit = request.form.get('time_limit', '')
                conn.execute("UPDATE programs SET description=?, topic=?, time_limit=? WHERE code=?", (desc, topic, t_limit, p_code))
                conn.commit()
                flash('Program details updated successfully!', 'success')
            elif action == 'update_vol_stage':
                vol_username = request.form.get('vol_username')
                new_stage = request.form.get('assigned_stage')
                conn.execute("UPDATE users SET assigned_stage = ? WHERE username = ?", (new_stage, vol_username))
                conn.commit(); flash(f"Stage access updated for {vol_username}", "success")
            elif action == 'clear_error_logs':
                conn.execute("DELETE FROM error_logs")
                conn.commit()
                flash("All developer error logs have been cleared successfully!", "success")
            elif action == 'toggle_maintenance':
                current_mode = conn.execute("SELECT value FROM system_settings WHERE key='maintenance_mode'").fetchone()['value']
                new_mode = '0' if current_mode == '1' else '1'
                conn.execute("UPDATE system_settings SET value=? WHERE key='maintenance_mode'", (new_mode,))
                conn.commit()
                flash("Emergency Kill Switch toggled!", "success" if new_mode == '0' else "error")

        # --- Data Fetching ---
        config = load_config()
        TEAM_NAMES = config['teams']; CATEGORIES = config['categories']
        edit_start_val = config.get("edit_start", "2025-11-17T00:00")
        edit_end_val = config.get("edit_end", "2027-12-26T22:30")
        scoring_rules = config.get("scoring", {})
        event_info_val = config.get("event_info", {})
        ticker_messages = conn.execute("SELECT * FROM ticker_messages ORDER BY created_at DESC").fetchall()
        users = conn.execute('SELECT * FROM users ORDER BY role, team').fetchall()
        programs = conn.execute('SELECT * FROM programs ORDER BY date, time').fetchall()
        judges = conn.execute("SELECT * FROM users WHERE role='judge'").fetchall()
        assignments = conn.execute("SELECT ja.id, ja.program_code, ja.judge_username, p.name as prog_name, u.name as judge_name FROM judge_assignments ja JOIN programs p ON ja.program_code=p.code JOIN users u ON ja.judge_username=u.username").fetchall()

        scores = calculate_team_scores(conn)
        admin_team_totals = {t: 0 for t in TEAM_NAMES.keys()}
        for k, v in scores.items():
            if k in admin_team_totals: admin_team_totals[k] = v

        grouped_scores = {}
        ind_scores = conn.execute("SELECT s.program_code, s.score, s.rank, s.grade, u.name as student_name, u.member_code, u.team, p.is_published, p.name as prog_name, 'individual' as type FROM scores s JOIN users u ON s.member_code = u.member_code JOIN programs p ON s.program_code=p.code").fetchall()
        tm_scores = conn.execute("SELECT ts.program_code, ts.score, ts.rank, ts.grade, ts.team, p.is_published, p.name as prog_name, 'general' as type FROM team_scores ts JOIN programs p ON ts.program_code=p.code").fetchall()
        maintenance_mode = conn.execute("SELECT value FROM system_settings WHERE key='maintenance_mode'").fetchone()['value'] == '1'
        failed_logins = conn.execute("SELECT * FROM failed_logins ORDER BY timestamp DESC LIMIT 20").fetchall()

        for s in ind_scores + tm_scores:
            pc = s['program_code']
            if pc not in grouped_scores: grouped_scores[pc] = {'name': s['prog_name'], 'is_published': s['is_published'], 'entries': []}
            entry = dict(s); entry['student_name'] = s['student_name'] if 'student_name' in s.keys() else ''; entry['member_code'] = s['member_code'] if 'member_code' in s.keys() else s['team']
            grouped_scores[pc]['entries'].append(entry)

        grouped_participants = {}
        raw_parts = conn.execute("""
            SELECT p.id, p.program_code, pr.name as prog_name, u.member_code, u.name as student_name, u.team, a.code_letter
            FROM participants p JOIN users u ON p.member_code = u.member_code JOIN programs pr ON p.program_code = pr.code
            LEFT JOIN attendance a ON p.program_code = a.program_code AND p.member_code = a.member_code
            ORDER BY p.program_code, CASE WHEN a.code_letter IS NULL THEN 1 ELSE 0 END, a.code_letter, u.team
        """).fetchall()

        for r in raw_parts:
            pc = r['program_code']
            if pc not in grouped_participants: grouped_participants[pc] = {'name': r['prog_name'], 'entries': []}
            grouped_participants[pc]['entries'].append(r)

        parts_query = conn.execute("SELECT p.program_code, p.member_code, u.name FROM participants p JOIN users u ON p.member_code = u.member_code ORDER BY p.member_code").fetchall()
        participants_map = {}
        for p in parts_query:
            if p['program_code'] not in participants_map: participants_map[p['program_code']] = []
            participants_map[p['program_code']].append({'code': p['member_code'], 'name': p['name']})

        individual_totals = conn.execute("""
            SELECT u.member_code, u.name, u.team, p.category, SUM(s.score) as total_score
            FROM scores s JOIN users u ON s.member_code = u.member_code JOIN programs p ON s.program_code = p.code
            WHERE p.category != 'general' GROUP BY u.member_code, p.category ORDER BY p.category, total_score DESC
        """).fetchall()

        ind_leaderboard = {cat: [] for cat in CATEGORIES if cat != 'general'}
        for row in individual_totals:
            cat = row['category'].lower()
            if cat in ind_leaderboard: ind_leaderboard[cat].append(row)

        category_scores = {cat: {} for cat in CATEGORIES}

        ind_cats = conn.execute("SELECT u.team, LOWER(p.category) as cat, SUM(s.score) as total FROM scores s JOIN users u ON s.member_code = u.member_code JOIN programs p ON s.program_code = p.code WHERE u.team IS NOT NULL AND u.team != '' GROUP BY u.team, LOWER(p.category)").fetchall()
        for row in ind_cats:
            cat = row['cat']; team = row['team']
            if cat in category_scores: category_scores[cat][team] = category_scores[cat].get(team, 0) + row['total']

        gen_cats = conn.execute("SELECT ts.team, LOWER(p.category) as cat, SUM(ts.score) as total FROM team_scores ts JOIN programs p ON ts.program_code = p.code WHERE ts.team IS NOT NULL AND ts.team != '' GROUP BY ts.team, LOWER(p.category)").fetchall()
        for row in gen_cats:
            cat = row['cat']; team = row['team']
            if cat in category_scores: category_scores[cat][team] = category_scores[cat].get(team, 0) + row['total']

        try:
            volunteers = conn.execute("SELECT member_code, name, username, can_scan, assigned_stage FROM users WHERE is_volunteer = 1").fetchall()
            stages_raw = conn.execute("SELECT DISTINCT stage FROM programs WHERE stage IS NOT NULL AND stage != ''").fetchall()
            unique_stages = [r['stage'] for r in stages_raw]
        except:
            volunteers = []
            unique_stages = []

        tickets = conn.execute("SELECT * FROM support_tickets ORDER BY status ASC, created_at DESC").fetchall()
        minus_marks = conn.execute("SELECT * FROM minus_marks ORDER BY created_at DESC").fetchall()
        audit_logs = conn.execute("SELECT * FROM audit_logs ORDER BY timestamp DESC LIMIT 100").fetchall()

        # Apply Published Minus Marks to Live Totals
        try:
            minus_q = conn.execute("SELECT team, SUM(points) as total FROM minus_marks WHERE is_published = 1 GROUP BY team").fetchall()
            for row in minus_q:
                if row['team'] in admin_team_totals: admin_team_totals[row['team']] -= row['total']
        except: pass

        # Fetch Python Errors
        try:
            py_errors = conn.execute("SELECT * FROM error_logs ORDER BY timestamp DESC LIMIT 50").fetchall()
        except:
            py_errors = []
        # Fetch System Health Stats
# Fetch System Health Stats (UPDATED PATH)
        try:
            import os
            # app.py ഇരിക്കുന്ന അതേ ഫോൾഡറിലെ database.db കണ്ടുപിടിക്കുന്നു
            base_dir = os.path.abspath(os.path.dirname(__file__))
            db_path = os.path.join(base_dir, 'ignite.db') # നിങ്ങളുടെ db-യുടെ പേര് ഇവിടെ കൊടുക്കുക

            db_size_bytes = os.path.getsize(db_path)
            db_size_mb = round(db_size_bytes / (1024 * 1024), 2)
            total_scores = conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0]
            total_parts = conn.execute("SELECT COUNT(*) FROM participants").fetchone()[0]
        except Exception as e:
            print("Health Monitor Error:", e) # എറർ എന്താണെന്ന് കൺസോളിൽ കാണാൻ
            db_size_mb, total_scores, total_parts = 0, 0, 0
    finally: conn.close()

    return render_template('admin_dashboard.html',
                           users=users, programs=programs, judges=judges, assignments=assignments,
                           scores=scores, grouped_scores=grouped_scores, grouped_participants=grouped_participants,
                           team_names=TEAM_NAMES, admin_team_totals=admin_team_totals, participants_map=participants_map,ind_leaderboard=ind_leaderboard,
                           category_scores=category_scores, volunteers=volunteers, tickets=tickets, minus_marks=minus_marks,
                           edit_start=edit_start_val, edit_end=edit_end_val, scoring_rules=scoring_rules,
                           event_info=event_info_val, ticker_messages=ticker_messages,team_colors=config.get('team_colors', {}), unique_stages=unique_stages, audit_logs=audit_logs, py_errors=py_errors,
                           db_size=db_size_mb, tot_scores=total_scores, tot_parts=total_parts, maintenance_mode=maintenance_mode, failed_logins=failed_logins)
@app.route('/admin_mark_entry', methods=['POST'])
@login_required
@role_required('admin')
def admin_mark_entry():
    conn = get_db_connection()
    config = load_config()
    try:
        p_code = request.form.get('program_code')
        entity = request.form.get('entity')
        grade = request.form.get('grade') or None
        score = request.form.get('score')
        rank = request.form.get('rank') or None

        if entity in config['teams']:
            conn.execute("INSERT OR REPLACE INTO team_scores (program_code, team, grade, score, rank) VALUES (?,?,?,?,?)", (p_code, entity, grade, score, rank))
        else:
            conn.execute("INSERT OR REPLACE INTO scores (program_code, member_code, grade, score, rank) VALUES (?,?,?,?,?)", (p_code, entity, grade, score, rank))
        conn.commit(); flash('Mark entry saved successfully', 'success')
    except Exception as e: flash(f'Error saving marks: {e}', 'error')
    finally: conn.close()
    return redirect(url_for('admin_dashboard'))

@app.route('/admin_assign_judge', methods=['POST'])
@login_required
@role_required('admin')
def admin_assign_judge():
    conn = get_db_connection()
    try:
        conn.execute("INSERT OR REPLACE INTO judge_assignments (judge_username, program_code) VALUES (?, ?)", (request.form.get('judge_username'), request.form.get('program_code')))
        conn.commit(); flash('Judge assigned successfully', 'success')
    except Exception as e: flash(f'Error assigning judge: {e}', 'error')
    finally: conn.close()
    return redirect(url_for('admin_dashboard'))

@app.route('/delete_participant/<int:part_id>')
@login_required
@role_required('admin')
def delete_participant(part_id):
    conn = get_db_connection()
    conn.execute("DELETE FROM participants WHERE id = ?", (part_id,)); conn.commit(); conn.close()
    flash('Participant removed', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/delete_user/<int:user_id>')
@login_required
@role_required('admin')
def delete_user(user_id):
    conn = get_db_connection()
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,)); conn.commit(); conn.close()
    flash('User deleted', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/calculate_results')
@login_required
@role_required('admin')
def calculate_results():
    conn = get_db_connection()
    try: conn.execute("UPDATE programs SET is_published = 1"); conn.commit(); flash('Results published to all users!', 'success')
    finally: conn.close()
    return redirect(url_for('admin_dashboard'))

@app.route('/send_notification', methods=['POST'])
@login_required
@role_required('admin')
def send_notification_route():
    msg = request.form.get('message')
    conn = get_db_connection()
    broadcast_notification(conn, msg)
    conn.commit(); conn.close()
    flash('Notification sent to all students', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/api/clear_program_codes', methods=['POST'])
@login_required
@role_required('admin')
def clear_program_codes():
    program_code = request.json.get('program_code')
    conn = get_db_connection()
    try:
        conn.execute("DELETE FROM attendance WHERE program_code = ?", (program_code,))
        conn.commit()
        return jsonify({'status': 'success', 'message': f'All chest numbers cleared for {program_code}'})
    except Exception as e: return jsonify({'status': 'error', 'message': str(e)})
    finally: conn.close()

@app.route('/api/get_program_participants/<program_code>')
@login_required
def get_program_participants(program_code):
    # സ്കാനർ ഉപയോഗിക്കാൻ അനുമതിയുള്ളവർക്ക് (Admin & Approved Volunteers) മാത്രം ഡാറ്റ കൊടുക്കുക
    if not check_scanner_access():
        return jsonify({'status': 'error', 'message': 'Access Denied'})

    conn = get_db_connection()
    try:
        participants = conn.execute("""
            SELECT u.name, u.member_code, u.team, a.code_letter
            FROM participants p JOIN users u ON p.member_code = u.member_code
            LEFT JOIN attendance a ON p.program_code = a.program_code AND p.member_code = a.member_code
            WHERE p.program_code = ? ORDER BY CASE WHEN a.code_letter IS NULL THEN 1 ELSE 0 END, a.code_letter ASC
        """, (program_code,)).fetchall()
        return jsonify({'status': 'success', 'participants': [dict(row) for row in participants]})
    except Exception as e: return jsonify({'status': 'error', 'message': str(e)})
    finally: conn.close()

@app.route('/admin_reset')
@login_required
@role_required('admin')
def admin_reset():
    if session.get('username', '').lower() != 'adiyy': flash('Unauthorized action', 'error'); return redirect(url_for('admin_dashboard'))
    try: reset_all_data_and_reinit(); flash('Database completely reset', 'success')
    except Exception as e: flash(f'Reset failed: {e}', 'error')
    return redirect(url_for('admin_dashboard'))

@app.route('/schedule_check')
@login_required
@role_required('admin')
def schedule_check():
    conn = get_db_connection()
    try:
        programs = conn.execute('SELECT * FROM programs ORDER BY date, time').fetchall()
        raw_data = conn.execute("SELECT p.member_code, u.name, pr.code as prog_code, pr.date, pr.time FROM participants p JOIN users u ON p.member_code = u.member_code JOIN programs pr ON p.program_code = pr.code WHERE pr.date IS NOT NULL AND pr.time IS NOT NULL AND pr.date != '' AND pr.time != ''").fetchall()
        schedule_map = {}
        for row in raw_data:
            mem = row['member_code']; name = row['name']; dt = f"{row['date']} | {row['time']}"; prog = row['prog_code']
            if mem not in schedule_map: schedule_map[mem] = {'name': name, 'times': {}}
            if dt not in schedule_map[mem]['times']: schedule_map[mem]['times'][dt] = []
            schedule_map[mem]['times'][dt].append(prog)

        clash_errors = []
        for mem, data in schedule_map.items():
            for dt, progs in data['times'].items():
                if len(progs) > 1: clash_errors.append({'member_code': mem, 'name': data['name'], 'datetime': dt, 'programs': ", ".join(progs)})
    finally: conn.close()
    return render_template('schedule_check.html', programs=programs, errors=clash_errors)

def check_scanner_access():
    if session.get('role') == 'admin': return True
    if session.get('is_volunteer'):
        conn = get_db_connection()
        try:
            user = conn.execute("SELECT can_scan FROM users WHERE member_code = ?", (session.get('member_code'),)).fetchone()
            if user and user['can_scan'] == 1: return True
        finally: conn.close()
    return False

@app.route('/scanner')
@login_required
def scanner():
    if not check_scanner_access():
        flash("You don't have permission to use the scanner.", "error")
        return redirect(url_for('profile'))

    conn = get_db_connection()
    try:
        # വോളന്റീറിന് നൽകിയിട്ടുള്ള സ്റ്റേജ് ഏതെന്നറിയാൻ
        user = conn.execute("SELECT assigned_stage FROM users WHERE username = ?", (session.get('username'),)).fetchone()
        stage_limit = user['assigned_stage'] if user and 'assigned_stage' in user.keys() and user['assigned_stage'] else 'All'

        if stage_limit == 'All':
            programs = conn.execute("SELECT code, name, stage FROM programs ORDER BY date, time").fetchall()
        else:
            programs = conn.execute("SELECT code, name, stage FROM programs WHERE stage LIKE ? ORDER BY date, time", ('%'+stage_limit+'%',)).fetchall()
    finally:
        conn.close()

    return render_template('scanner.html', programs=programs, stage_limit=stage_limit)

@app.route('/api/assign_code', methods=['POST'])
@login_required
def assign_code():
    if not check_scanner_access(): return jsonify({'status': 'error', 'message': 'Scanner access denied or blocked by Admin.'})

    data = request.json
    member_code = data.get('member_code')
    program_code = data.get('program_code')

    conn = get_db_connection()
    config = load_config()
    try:
        user = conn.execute("SELECT name, team, role FROM users WHERE member_code = ?", (member_code,)).fetchone()
        if not user: return jsonify({'status': 'error', 'message': f'User {member_code} not found'})

        existing = conn.execute("SELECT code_letter FROM attendance WHERE program_code = ? AND member_code = ?", (program_code, member_code)).fetchone()

        if existing:
            assigned_code = existing['code_letter']
            is_new = False
        else:
            used_rows = conn.execute("SELECT code_letter FROM attendance WHERE program_code = ?", (program_code,)).fetchall()
            used_codes = {row['code_letter'] for row in used_rows}
            all_codes = ['A', 'B', 'C', 'D', 'E', 'F']
            available_codes = [code for code in all_codes if code not in used_codes]

            if not available_codes: return jsonify({'status': 'error', 'message': 'All codes (A-F) are taken for this event!'})

            assigned_code = random.choice(available_codes)
            conn.execute("INSERT INTO attendance (program_code, member_code, code_letter) VALUES (?, ?, ?)", (program_code, member_code, assigned_code))
            conn.execute("INSERT OR IGNORE INTO participants (program_code, member_code) VALUES (?, ?)", (program_code, member_code))
            conn.commit()
            is_new = True

        return jsonify({'status': 'success', 'is_new': is_new, 'assigned_code': assigned_code, 'name': user['name'], 'team': config['teams'].get(user['team'], user['team']), 'member_code': member_code})

    except Exception as e: return jsonify({'status': 'error', 'message': str(e)})
    finally: conn.close()

@app.route('/admin/toggle_scan/<username>', methods=['POST'])
@login_required
@role_required('admin')
def toggle_scan_access(username):
    conn = get_db_connection()
    try:
        user = conn.execute("SELECT can_scan FROM users WHERE username = ?", (username,)).fetchone()
        if user:
            new_status = 0 if user['can_scan'] == 1 else 1
            conn.execute("UPDATE users SET can_scan = ? WHERE username = ?", (new_status, username))
            conn.commit(); flash('Scan permission updated!', 'success')
    except Exception as e: flash(f'Error updating permission: {e}', 'error')
    finally: conn.close()
    return redirect(url_for('admin_dashboard'))

@app.route('/print_score_sheets')
@login_required
@role_required('admin')
def print_score_sheets():
    conn = get_db_connection()
    config = load_config()
    try:
        programs = conn.execute("SELECT * FROM programs ORDER BY date, time").fetchall()
        sheets = []
        for prog in programs:
            prog_code = prog['code']
            info = {'code': prog_code, 'name': prog['name'], 'date': prog['date'] if prog['date'] else 'TBA', 'time': prog['time'] if prog['time'] else 'TBA', 'stage': prog['stage'] if prog['stage'] else 'TBA'}
            rows = []
            if prog['type'] == 'general':
                teams = list(config['teams'].keys())
                for idx, team_letter in enumerate(teams, 1):
                    rows.append({'no': idx, 'code': config['teams'].get(team_letter, f"Team {team_letter}"), 'letter': '-'})
            else:
                participants = conn.execute("SELECT p.member_code, u.name, u.team, a.code_letter FROM participants p JOIN users u ON p.member_code = u.member_code LEFT JOIN attendance a ON p.program_code = a.program_code AND p.member_code = a.member_code WHERE p.program_code = ? ORDER BY COALESCE(a.code_letter, 'ZZZ'), u.name", (prog_code,)).fetchall()
                for idx, part in enumerate(participants, 1):
                    rows.append({'no': idx, 'code': f"{part['name']} ({part['member_code']})", 'letter': part['code_letter'] if part['code_letter'] else ''})
            sheets.append({'info': info, 'rows': rows})
    finally: conn.close()
    return render_template('print_sheets.html', sheets=sheets)

@app.route('/update_db')
def update_db():
    conn = get_db_connection()
    try:
        conn.execute("ALTER TABLE users ADD COLUMN can_scan INTEGER DEFAULT 1")
        conn.commit()
        return "Database updated successfully! <a href='/'>Go to Home</a>"
    except Exception as e: return f"Error (Maybe column already exists): {e}"
    finally: conn.close()

# --- NEW: BACKUP & EXPORT ROUTES ---
@app.route('/download_db')
@login_required
@role_required('admin')
def download_db():
    try:
        return send_file('ignite.db', as_attachment=True, download_name=f"backup_database_{datetime.datetime.now().strftime('%Y%m%d')}.db")
    except Exception as e:
        flash(f'Error downloading database: {e}', 'error')
        return redirect(url_for('admin_dashboard'))

@app.route('/export_scores_csv')
@login_required
@role_required('admin')
def export_scores_csv():
    conn = get_db_connection()
    ind_scores = conn.execute("SELECT p.code, p.name as prog_name, s.rank, s.member_code, u.name as student_name, u.team, s.grade, s.score FROM scores s JOIN users u ON s.member_code=u.member_code JOIN programs p ON s.program_code=p.code ORDER BY p.code, s.rank").fetchall()
    tm_scores = conn.execute("SELECT p.code, p.name as prog_name, ts.rank, ts.team as member_code, 'Team ' || ts.team as student_name, ts.team, ts.grade, ts.score FROM team_scores ts JOIN programs p ON ts.program_code=p.code ORDER BY p.code, ts.rank").fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Program Code', 'Program Name', 'Rank', 'Member/Team Code', 'Participant Name', 'Team', 'Grade', 'Score'])

    for r in ind_scores + tm_scores:
        writer.writerow([r['code'], r['prog_name'], r['rank'] or '', r['member_code'], r['student_name'], r['team'], r['grade'] or '', r['score']])

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment;filename=score_sheet_export_{datetime.datetime.now().strftime('%Y%m%d')}.csv"}
    )

@app.route('/export_participants_csv')
@login_required
@role_required('admin')
def export_participants_csv():
    conn = get_db_connection()
    participants = conn.execute("""
        SELECT p.program_code, pr.name as prog_name, u.member_code, u.name, u.team, a.code_letter
        FROM participants p
        JOIN users u ON p.member_code = u.member_code
        JOIN programs pr ON p.program_code = pr.code
        LEFT JOIN attendance a ON p.program_code = a.program_code AND p.member_code = a.member_code
        ORDER BY p.program_code, u.team, u.member_code
    """).fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Program Code', 'Program Name', 'Chest No', 'Member Code', 'Participant Name', 'Team'])

    for r in participants:
        writer.writerow([r['program_code'], r['prog_name'], r['code_letter'] or '', r['member_code'], r['name'], r['team']])

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment;filename=participants_export_{datetime.datetime.now().strftime('%Y%m%d')}.csv"}
    )
@app.route('/reveal')
def reveal():
    conn = get_db_connection()
    config = load_config()
    team_scores = calculate_team_scores(conn)
    conn.close()

    # ടീമുകളെ പോയിന്റിന്റെ അടിസ്ഥാനത്തിൽ സോർട്ട് ചെയ്യുന്നു
    sorted_teams = sorted(team_scores.items(), key=lambda x: x[1], reverse=True)

    podium_data = []
    for i, (team_code, score) in enumerate(sorted_teams[:3]): # ആദ്യത്തെ 3 സ്ഥാനങ്ങൾ മാത്രം
        podium_data.append({
            'rank': i + 1,
            'code': team_code,
            'name': config['teams'].get(team_code, f"Team {team_code}"),
            'score': score
        })

    return render_template('reveal.html', podium=podium_data, event_info=config.get('event_info', {}))

# --- LIVE STAGES APIS (NEW) ---
@app.route('/api/live_stages')
def api_live_stages():
    conn = get_db_connection()
    try: stages = conn.execute("SELECT * FROM live_stages ORDER BY stage_name").fetchall()
    finally: conn.close()
    return jsonify([dict(s) for s in stages])

@app.route('/api/update_live_stage', methods=['POST'])
@login_required
def update_live_stage():
    if session.get('role') != 'admin' and not session.get('is_volunteer'):
        return jsonify({'status': 'error', 'message': 'Unauthorized Access'}), 403

    data = request.json
    stage = data.get('stage_name'); prog = data.get('current_program'); status = data.get('status')

    conn = get_db_connection()
    try:
        conn.execute("UPDATE live_stages SET current_program=?, status=?, updated_at=CURRENT_TIMESTAMP WHERE stage_name=?", (prog, status, stage))
        conn.commit()
        return jsonify({'status': 'success'})
    except Exception as e: return jsonify({'status': 'error', 'message': str(e)})
    finally: conn.close()

@app.route('/api/auto_sync_stages', methods=['POST'])
@login_required
def auto_sync_stages():
    if session.get('role') != 'admin' and not session.get('is_volunteer'):
        return jsonify({'status': 'error', 'message': 'Unauthorized Access'}), 403

    conn = get_db_connection()
    try:
        now = datetime.datetime.now()

        # എല്ലാ പ്രോഗ്രാമുകളും എടുക്കുന്നു
        programs = conn.execute("SELECT code, name, date, time, stage FROM programs").fetchall()

        stage_progs = {}
        for p in programs:
            st = p['stage']
            if st not in stage_progs: stage_progs[st] = []
            try:
                # സമയവും തീയതിയും ചേർത്ത് സമയം കണക്കാക്കുന്നു
                dt = datetime.datetime.strptime(f"{p['date']} {p['time']}", "%Y-%m-%d %H:%M")
                stage_progs[st].append({'code': p['code'], 'name': p['name'], 'dt': dt})
            except: pass

        stages = conn.execute("SELECT stage_name FROM live_stages").fetchall()

        for s in stages:
            s_name = s['stage_name']
            if s_name not in stage_progs or not stage_progs[s_name]: continue

            progs = stage_progs[s_name]
            progs.sort(key=lambda x: x['dt'])

            # ഈ സമയത്ത് നടക്കേണ്ട പ്രോഗ്രാമുകൾ കണ്ടെത്തുന്നു
            past_progs = [p for p in progs if p['dt'] <= now]
            upcoming_progs = [p for p in progs if p['dt'] > now]

            if past_progs:
                current = past_progs[-1] # ഏറ്റവും ഒടുവിൽ തുടങ്ങിയ പ്രോഗ്രാം
                prog_str = f"{current['code']} - {current['name']}"
                conn.execute("UPDATE live_stages SET current_program=?, status=? WHERE stage_name=?", (prog_str, ' Live Now', s_name))
            elif upcoming_progs:
                up = upcoming_progs[0] # ഇനി തുടങ്ങാനിരിക്കുന്ന പ്രോഗ്രാം
                prog_str = f"{up['code']} - {up['name']}"
                conn.execute("UPDATE live_stages SET current_program=?, status=? WHERE stage_name=?", (prog_str, ' Up Next', s_name))

        conn.commit()
        return jsonify({'status': 'success'})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)})
    finally:
        conn.close()
# ==========================================
# 💾 DATABASE BACKUP ROUTE (UPDATED)
# ==========================================
@app.route('/admin/backup')
@login_required
def backup_database():
    if session.get('role') != 'admin':
        abort(403)

    try:
        import os
        from datetime import datetime

        # Absolute Path കണ്ടുപിടിക്കുന്നു
        base_dir = os.path.abspath(os.path.dirname(__file__))
        db_path = os.path.join(base_dir, 'ignite.db') # നിങ്ങളുടെ db-യുടെ പേര് ഇവിടെ കൊടുക്കുക

        if not os.path.exists(db_path):
            flash("Database file not found on the server!", "error")
            return redirect(url_for('admin_dashboard'))

        filename = f"Ignite_Backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
        return send_file(db_path, as_attachment=True, download_name=filename)

    except Exception as e:
        flash(f"Backup failed: {str(e)}", "error")
        return redirect(url_for('admin_dashboard'))
@app.route('/api/news_ticker')
def api_news_ticker():
    conn = get_db_connection()
    try:
        messages = []
        # 1. അഡ്മിൻ നേരിട്ട് നൽകിയ ബ്രേക്കിംഗ് ന്യൂസുകൾ എടുക്കുന്നു
        ticker_rows = conn.execute("SELECT message FROM ticker_messages ORDER BY created_at DESC LIMIT 5").fetchall()
        for row in ticker_rows:
            messages.append(f" {row['message']}")

        # 2. ഓട്ടോമാറ്റിക് റിസൾട്ടുകൾ (ഏറ്റവും പുതിയ 3 ഇൻഡിവിജ്വൽ ഫസ്റ്റ് പ്രൈസ്)
        config = load_config()
        teams = config.get('teams', {})
        ind_res = conn.execute("""
            SELECT s.program_code, p.name as prog_name, u.name as student_name, u.team
            FROM scores s JOIN users u ON s.member_code = u.member_code JOIN programs p ON s.program_code = p.code
            WHERE p.is_published = 1 AND s.rank = 1 ORDER BY s.id DESC LIMIT 3
        """).fetchall()
        for r in ind_res:
            t_name = teams.get(r['team'], r['team'])
            messages.append(f" BREAKING: {r['student_name']} ({t_name}) wins 1st Prize in {r['prog_name']} ({r['program_code']})!")

        # ഗ്രൂപ്പ് പ്രോഗ്രാം ഫസ്റ്റ് പ്രൈസ്
        grp_res = conn.execute("""
            SELECT ts.program_code, p.name as prog_name, ts.team FROM team_scores ts JOIN programs p ON ts.program_code = p.code
            WHERE p.is_published = 1 AND ts.rank = 1 ORDER BY ts.id DESC LIMIT 3
        """).fetchall()
        for r in grp_res:
            t_name = teams.get(r['team'], r['team'])
            messages.append(f" RESULT: Team {t_name} bags 1st Prize in {r['prog_name']} ({r['program_code']})!")

        if not messages:
            messages = [f" Welcome to {config.get('event_info',{}).get('name','Fest')} Live Portal! Stay tuned for live updates, scores, and breaking news. "]

        return jsonify({'status': 'success', 'ticker': "  •  ".join(messages)})
    except Exception as e: return jsonify({'status': 'error', 'message': str(e)})
    finally: conn.close()
if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)