import sqlite3
import random
import datetime
import os

DB_NAME = 'ignite.db'

def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    c = conn.cursor()

    # 1. Users Table (can_scan കോളം ചേർത്തിട്ടുണ്ട്)
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        name TEXT NOT NULL,
        role TEXT NOT NULL, -- 'admin', 'judge', 'student', 'leader'
        member_code TEXT UNIQUE,
        team TEXT,          -- 'A', 'B', 'C', 'D'
        phone TEXT,
        email TEXT,
        is_senior INTEGER DEFAULT 0,
        is_volunteer INTEGER DEFAULT 0,
        can_scan INTEGER DEFAULT 1 -- 1 means allowed, 0 means blocked
    )''')
    try:
        c.execute("ALTER TABLE users ADD COLUMN can_scan INTEGER DEFAULT 1")
    except sqlite3.OperationalError:
        pass

    # 2. Programs (Events) Table
    c.execute('''CREATE TABLE IF NOT EXISTS programs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL, -- 'P01'
        name TEXT NOT NULL,
        date TEXT,
        time TEXT,
        timeap TEXT,
        stage TEXT,
        type TEXT DEFAULT 'individual', -- 'individual' or 'group'
        category TEXT DEFAULT 'general', -- 'senior', 'junior', 'general'
        is_published INTEGER DEFAULT 0
    )''')

    # 3. Participants Table (Who is in which event)
    c.execute('''CREATE TABLE IF NOT EXISTS participants (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        program_code TEXT,
        member_code TEXT,
        UNIQUE(program_code, member_code)
    )''')

    # 4. Scores Table (Individual Events)
    c.execute('''CREATE TABLE IF NOT EXISTS scores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        program_code TEXT,
        member_code TEXT,
        grade TEXT,
        score INTEGER,
        rank INTEGER,
        UNIQUE(program_code, member_code)
    )''')

    # 5. Team Scores Table (General/Group Events)
    c.execute('''CREATE TABLE IF NOT EXISTS team_scores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        program_code TEXT,
        team TEXT, -- 'A', 'B', 'C'
        grade TEXT,
        score INTEGER,
        rank INTEGER,
        UNIQUE(program_code, team)
    )''')

    # 6. Notifications Table
    c.execute('''CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        member_code TEXT,
        message TEXT,
        is_read INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')

    # 7. Gallery Likes
    c.execute('''CREATE TABLE IF NOT EXISTS gallery_likes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        image_name TEXT,
        member_code TEXT,
        UNIQUE(image_name, member_code)
    )''')

    # 8. Judge Assignments
    c.execute('''CREATE TABLE IF NOT EXISTS judge_assignments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        judge_username TEXT,
        program_code TEXT,
        UNIQUE(judge_username, program_code)
    )''')

    # 9. Attendance Table (Optional, for judge ordering)
    c.execute('''CREATE TABLE IF NOT EXISTS attendance (
        program_code TEXT,
        member_code TEXT,
        code_letter TEXT, -- The chest number/code assigned (A, B, C...)
        PRIMARY KEY (program_code, member_code)
    )''')

    # Create Default Admin if not exists
    try:
        c.execute("INSERT INTO users (username, password, name, role, member_code, can_scan) VALUES (?, ?, ?, ?, ?, ?)",
                  ('admin', 'admin123', 'System Admin', 'admin', 'ADM001', 1))
    except sqlite3.IntegrityError:
        pass # Admin already exists

    # Create Default Adiyy User (Super Admin)
    try:
        c.execute("INSERT INTO users (username, password, name, role, member_code, can_scan) VALUES (?, ?, ?, ?, ?, ?)",
                  ('adiyy', 'adiyy123', 'Adiyy', 'admin', 'ADM002', 1))
    except sqlite3.IntegrityError:
        pass

    conn.commit()
    conn.close()

# --- HELPER FUNCTIONS ---

def reset_all_data_and_reinit():
    """Wipes the database and recreates tables. Use with caution!"""
    if os.path.exists(DB_NAME):
        os.remove(DB_NAME)
    init_db()

def calculate_team_scores(conn):
    """Calculates total points for each team based on scores and team_scores tables."""
    # Initialize scores
    team_scores = {'A': 0, 'B': 0, 'C': 0}

    # 1. Add up Individual Scores
    # Join scores with users to get the team
    ind_rows = conn.execute("""
        SELECT u.team, SUM(s.score) as total
        FROM scores s
        JOIN users u ON s.member_code = u.member_code
        WHERE u.team IS NOT NULL
        GROUP BY u.team
    """).fetchall()

    for row in ind_rows:
        if row['team'] in team_scores:
            team_scores[row['team']] += row['total']

    # 2. Add up Team Scores (Group items)
    grp_rows = conn.execute("SELECT team, SUM(score) as total FROM team_scores GROUP BY team").fetchall()

    for row in grp_rows:
        if row['team'] in team_scores:
            team_scores[row['team']] += row['total']

    return team_scores