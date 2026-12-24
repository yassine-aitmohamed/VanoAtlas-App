#!/usr/bin/env python3

import json
import mimetypes
import os
import platform
import shutil
import signal
import time
import socket
import sqlite3
import struct
import subprocess
import threading
import webbrowser
import zlib
import sys
import hashlib as _hashlib
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build as _gcal_build
    from googleapiclient.http import MediaFileUpload
    _GCAL_AVAILABLE = True
except ImportError:
    _GCAL_AVAILABLE = False

try:
    import caldav
    _CALDAV_AVAILABLE = True
except ImportError:
    _CALDAV_AVAILABLE = False

GCAL_SCOPES       = ["https://www.googleapis.com/auth/calendar",
                      "https://www.googleapis.com/auth/drive.file"]
DB_DIR            = Path(os.environ.get("VANOATLAS_HOME") or (Path.home() / ".vanoatlas-app")).expanduser()
DB_PATH           = DB_DIR / "tasks.db"
GCAL_TOKEN        = DB_DIR / "gcal_token.json"
GCAL_CREDS        = DB_DIR / "gcal_credentials.json"
ICLOUD_CREDS      = DB_DIR / "icloud_credentials.json"
ICLOUD_URL        = "https://caldav.icloud.com/"
DRIVE_BACKUP_NAME = "vanoatlas_backup.db"
DRIVE_BACKUP_EVERY_SEC = 6 * 3600
PORT              = int(os.environ.get("VANOATLAS_PORT") or 8780)
LAN               = os.environ.get("VANOATLAS_LAN") == "1"
APP_VERSION       = "1.0.0"

ASSETS_DIR = Path(__file__).resolve().parent / "assets"

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, description TEXT DEFAULT '',
    status TEXT DEFAULT 'In Progress', domain TEXT DEFAULT '',
    deadline TEXT DEFAULT '', created_at TEXT);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id),
    title TEXT NOT NULL, description TEXT DEFAULT '',
    status TEXT DEFAULT 'To Do', priority TEXT DEFAULT 'Normal',
    task_type TEXT DEFAULT 'Other', deadline TEXT DEFAULT '',
    tags TEXT DEFAULT '', subtasks TEXT DEFAULT '',
    planned_date TEXT DEFAULT '', estimate_min INTEGER DEFAULT 0,
    energy TEXT DEFAULT 'Medium', completed_at TEXT DEFAULT '',
    created_at TEXT);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, content TEXT DEFAULT '',
    tags TEXT DEFAULT '', project_id INTEGER,
    category TEXT DEFAULT 'New ideas', note_date TEXT DEFAULT '',
    created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS achievements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, win_type TEXT DEFAULT 'Milestone',
    description TEXT DEFAULT '', win_date TEXT DEFAULT '',
    project_id INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, meeting_date TEXT DEFAULT '',
    meeting_time TEXT DEFAULT '', location TEXT DEFAULT '',
    meeting_type TEXT DEFAULT 'Other', attendees TEXT DEFAULT '',
    description TEXT DEFAULT '', project_id INTEGER, created_at TEXT,
    start_time TEXT DEFAULT '', end_time TEXT DEFAULT '',
    notes TEXT DEFAULT '', google_id TEXT DEFAULT '', caldav_uid TEXT DEFAULT '',
    recur_freq TEXT DEFAULT '', recur_until TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS daily_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, category TEXT DEFAULT 'Personal',
    done INTEGER DEFAULT 0, task_date TEXT DEFAULT '', task_time TEXT DEFAULT '',
    task_time_end TEXT DEFAULT '', created_at TEXT);
CREATE TABLE IF NOT EXISTS milestones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, description TEXT DEFAULT '',
    milestone_date TEXT DEFAULT '', project_id INTEGER,
    done INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS time_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL, started_at TEXT NOT NULL, ended_at TEXT DEFAULT '',
    duration_min INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS inbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, source TEXT DEFAULT 'Capture', note TEXT DEFAULT '',
    created_at TEXT);
CREATE TABLE IF NOT EXISTS quotes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL, author TEXT DEFAULT '', source TEXT DEFAULT '',
    category TEXT DEFAULT 'Research', fav INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0,
    created_at TEXT);
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS notif_log (
    key TEXT PRIMARY KEY, sent_at TEXT);
"""

TABLES = {
    "projects":     ["title", "description", "status", "domain", "deadline"],
    "tasks":        ["project_id", "title", "description", "status",
                     "priority", "task_type", "deadline", "tags", "subtasks",
                     "planned_date", "estimate_min", "energy", "completed_at",
                     "planned_time"],
    "notes":        ["title", "content", "tags", "project_id", "category", "note_date"],
    "achievements": ["title", "win_type", "description", "win_date", "project_id"],
    "meetings":     ["title", "meeting_date", "meeting_time", "location",
                     "meeting_type", "attendees", "description", "project_id",
                     "start_time", "end_time", "notes", "google_id",
                     "recur_freq", "recur_until"],
    "daily_tasks":  ["title", "category", "done", "task_date", "task_time", "task_time_end"],
    "milestones":   ["title", "description", "milestone_date", "project_id", "done"],
    "time_entries": ["task_id", "started_at", "ended_at", "duration_min"],
    "inbox":        ["title", "source", "note"],
    "quotes":       ["text", "author", "source", "category", "fav", "hidden"],
}


def db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    DB_DIR.mkdir(parents=True, exist_ok=True)
    conn = db()
    conn.executescript(SCHEMA)
    conn.commit()
    _migrate(conn)
    conn.close()


def _migrate(conn):
    note_cols = {r["name"] for r in conn.execute("PRAGMA table_info(notes)").fetchall()}
    if "category" not in note_cols:
        conn.execute("ALTER TABLE notes ADD COLUMN category TEXT DEFAULT 'New ideas'")
        conn.execute("UPDATE notes SET category='New ideas' WHERE category IS NULL OR category=''")
        conn.commit()
    if "note_date" not in note_cols:
        conn.execute("ALTER TABLE notes ADD COLUMN note_date TEXT DEFAULT ''")
        conn.execute("UPDATE notes SET note_date=substr(created_at,1,10) "
                      "WHERE (note_date IS NULL OR note_date='') AND created_at IS NOT NULL")
        conn.commit()
    daily_cols = {r["name"] for r in conn.execute("PRAGMA table_info(daily_tasks)").fetchall()}
    if "task_time" not in daily_cols:
        conn.execute("ALTER TABLE daily_tasks ADD COLUMN task_time TEXT DEFAULT ''")
        conn.commit()
        daily_cols.add("task_time")
    if "task_time_end" not in daily_cols:
        conn.execute("ALTER TABLE daily_tasks ADD COLUMN task_time_end TEXT DEFAULT ''")
        conn.commit()
    meeting_cols = {r["name"] for r in conn.execute("PRAGMA table_info(meetings)").fetchall()}
    if "caldav_uid" not in meeting_cols:
        conn.execute("ALTER TABLE meetings ADD COLUMN caldav_uid TEXT DEFAULT ''")
        conn.commit()
    if "recur_freq" not in meeting_cols:
        conn.execute("ALTER TABLE meetings ADD COLUMN recur_freq TEXT DEFAULT ''")
        conn.commit()
    if "recur_until" not in meeting_cols:
        conn.execute("ALTER TABLE meetings ADD COLUMN recur_until TEXT DEFAULT ''")
        conn.commit()
    task_cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
    if "tags" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN tags TEXT DEFAULT ''")
        conn.commit()
    if "subtasks" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN subtasks TEXT DEFAULT ''")
        conn.commit()
        task_cols.add("subtasks")
    if "planned_date" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN planned_date TEXT DEFAULT ''")
        conn.commit()
        task_cols.add("planned_date")
    if "estimate_min" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN estimate_min INTEGER DEFAULT 0")
        conn.commit()
        task_cols.add("estimate_min")
    if "energy" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN energy TEXT DEFAULT 'Medium'")
        conn.commit()
        task_cols.add("energy")
    if "completed_at" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN completed_at TEXT DEFAULT ''")
        conn.commit()
    if "planned_time" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN planned_time TEXT DEFAULT ''")
        conn.commit()
    for stmt in ("CREATE INDEX IF NOT EXISTS ix_tasks_project ON tasks(project_id)",
                 "CREATE INDEX IF NOT EXISTS ix_tasks_status ON tasks(status)",
                 "CREATE INDEX IF NOT EXISTS ix_time_task ON time_entries(task_id)"):
        try:
            conn.execute(stmt)
        except sqlite3.Error:
            pass
    conn.commit()


def db_all():
    conn = db()
    out = {}
    for t in TABLES:
        out[t] = [dict(r) for r in conn.execute(f"SELECT * FROM {t}").fetchall()]
    conn.close()
    return out


def db_insert(table, data):
    data = dict(data)
    now_iso = datetime.now().isoformat(timespec="seconds")
    if table == "tasks":
        try:
            data["estimate_min"] = max(0, int(float(data.get("estimate_min") or 0)))
        except (TypeError, ValueError):
            data["estimate_min"] = 0
        if data.get("status") == "Done" and not data.get("completed_at"):
            data["completed_at"] = now_iso
    cols = [c for c in TABLES[table] if c in data]
    vals = [data[c] for c in cols]
    cols.append("created_at")
    vals.append(now_iso)
    if table == "notes":
        cols.append("updated_at")
        vals.append(now_iso)
    q = f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})"
    conn = db()
    cur = conn.execute(q, vals)
    conn.commit()
    rid = cur.lastrowid
    conn.close()
    return rid


def db_update(table, rid, data):
    data = dict(data)
    if table == "notes":
        data["updated_at"] = datetime.now().isoformat(timespec="seconds")
    if table == "tasks":
        if "estimate_min" in data:
            try:
                data["estimate_min"] = max(0, int(float(data.get("estimate_min") or 0)))
            except (TypeError, ValueError):
                data["estimate_min"] = 0
        if "status" in data:
            conn0 = db()
            row = conn0.execute("SELECT status,completed_at FROM tasks WHERE id=?", (rid,)).fetchone()
            conn0.close()
            if data.get("status") == "Done" and row and not row["completed_at"]:
                data["completed_at"] = datetime.now().isoformat(timespec="seconds")
            elif data.get("status") != "Done" and row and row["completed_at"]:
                data["completed_at"] = ""
    cols = [c for c in TABLES[table] if c in data]
    if table == "notes" and "updated_at" not in cols:
        cols = cols + ["updated_at"]
    if not cols:
        return
    q = f"UPDATE {table} SET {','.join(c + '=?' for c in cols)} WHERE id=?"
    conn = db()
    conn.execute(q, [data[c] for c in cols] + [rid])
    conn.commit()
    conn.close()


def db_delete(table, rid):
    conn = db()
    conn.execute(f"DELETE FROM {table} WHERE id=?", (rid,))
    conn.commit()
    conn.close()


def _backup_db(label="cleanup"):
    backup_dir = DB_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = backup_dir / f"tasks_{label}_{stamp}.db"
    if DB_PATH.exists():
        shutil.copy2(DB_PATH, dst)
    return str(dst)


def data_health():
    conn = db()
    try:
        counts = {t: conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"] for t in TABLES}
        orphan_time = conn.execute(
            "SELECT COUNT(*) c FROM time_entries te LEFT JOIN tasks t ON t.id=te.task_id WHERE t.id IS NULL"
        ).fetchone()["c"]
        blank_titles = {}
        for t in ("tasks", "projects", "notes", "meetings", "daily_tasks"):
            blank_titles[t] = conn.execute(
                f"SELECT COUNT(*) c FROM {t} WHERE title IS NULL OR trim(title)=''"
            ).fetchone()["c"]
        duplicate_tasks = conn.execute(
            "SELECT COUNT(*) c FROM (SELECT lower(trim(title)) t, ifnull(project_id,0) p, "
            "ifnull(deadline,'') d, COUNT(*) n FROM tasks WHERE trim(title)<>'' GROUP BY t,p,d HAVING n>1)"
        ).fetchone()["c"]
        duplicate_google = conn.execute(
            "SELECT COUNT(*) c FROM (SELECT google_id,COUNT(*) n FROM meetings WHERE google_id<>'' GROUP BY google_id HAVING n>1)"
        ).fetchone()["c"]
        duplicate_caldav = conn.execute(
            "SELECT COUNT(*) c FROM (SELECT caldav_uid,COUNT(*) n FROM meetings WHERE caldav_uid<>'' GROUP BY caldav_uid HAVING n>1)"
        ).fetchone()["c"]
        stale_timers = conn.execute(
            "SELECT COUNT(*) c FROM time_entries WHERE (ended_at IS NULL OR ended_at='') "
            "AND started_at<>'' AND datetime(started_at) < datetime('now','-24 hours')"
        ).fetchone()["c"]
        return {
            "ok": True, "counts": counts, "orphan_time_entries": orphan_time,
            "blank_titles": blank_titles, "duplicate_task_groups": duplicate_tasks,
            "duplicate_google_groups": duplicate_google, "duplicate_caldav_groups": duplicate_caldav,
            "stale_timers": stale_timers,
        }
    finally:
        conn.close()


def safe_data_cleanup():
    backup = _backup_db("before_safe_cleanup")
    conn = db()
    result = {"backup": backup, "normalized": 0, "orphan_time_entries": 0,
              "calendar_duplicates": 0, "notif_pruned": 0}
    try:
        for table in ("tasks", "projects", "notes", "meetings", "daily_tasks", "achievements"):
            before = conn.total_changes
            conn.execute(f"UPDATE {table} SET title=trim(title) WHERE title IS NOT NULL AND title<>trim(title)")
            result["normalized"] += conn.total_changes - before

        before = conn.total_changes
        conn.execute("DELETE FROM time_entries WHERE task_id NOT IN (SELECT id FROM tasks)")
        result["orphan_time_entries"] = conn.total_changes - before

        for col in ("google_id", "caldav_uid"):
            rows = conn.execute(
                f"SELECT {col} v, MAX(id) keep_id FROM meetings WHERE {col}<>'' GROUP BY {col} HAVING COUNT(*)>1"
            ).fetchall()
            for row in rows:
                before = conn.total_changes
                conn.execute(f"DELETE FROM meetings WHERE {col}=? AND id<>?", (row["v"], row["keep_id"]))
                result["calendar_duplicates"] += conn.total_changes - before

        before = conn.total_changes
        conn.execute("DELETE FROM notif_log WHERE datetime(sent_at) < datetime('now','-180 days')")
        result["notif_pruned"] = conn.total_changes - before
        conn.commit()
        result["ok"] = True
        return result
    finally:
        conn.close()


def cleanup_on_upgrade():
    conn = db()
    row = conn.execute("SELECT value FROM app_settings WHERE key='safe_cleanup_v5'").fetchone()
    conn.close()
    if row and row["value"] == "1":
        return
    safe_data_cleanup()
    conn = db()
    conn.execute("INSERT INTO app_settings(key,value) VALUES('safe_cleanup_v5','1') "
                 "ON CONFLICT(key) DO UPDATE SET value='1'")
    conn.commit()
    conn.close()


DEFAULT_SETTINGS = {
    "notif_enabled": "1",
    "notif_tasks": "1",
    "notif_meetings": "1",
    "notif_daily_time": "08:00",
    "notif_lead_minutes": "15",
}


def get_settings():
    conn = db()
    rows = {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM app_settings").fetchall()}
    conn.close()
    out = dict(DEFAULT_SETTINGS)
    out.update(rows)
    return out


def set_settings(patch):
    conn = db()
    for k, v in patch.items():
        if k not in DEFAULT_SETTINGS:
            continue
        conn.execute(
            "INSERT INTO app_settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(v)))
    conn.commit()
    conn.close()
    return get_settings()


def _notif_already_sent(key):
    conn = db()
    row = conn.execute("SELECT 1 FROM notif_log WHERE key=?", (key,)).fetchone()
    conn.close()
    return row is not None


def _notif_mark_sent(key):
    conn = db()
    conn.execute("INSERT OR REPLACE INTO notif_log(key,sent_at) VALUES(?,?)",
                 (key, datetime.now().isoformat(timespec="seconds")))
    conn.commit()
    conn.close()


def mac_notify(title, message, sound="Glass"):
    if platform.system() != "Darwin":
        return
    def _esc(s):
        return str(s).replace("\\", "\\\\").replace('"', '\\"')
    _nc = lambda t: str(t)
    script = 'display notification "%s" with title "%s"' % (_esc(_nc(message)), _esc(_nc(title)))
    if sound:
        script += ' sound name "%s"' % _esc(sound)
    try:
        subprocess.run(["osascript", "-e", script], timeout=5,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _meeting_occurs_on(m, day):
    if not m["meeting_date"]:
        return False
    try:
        start = datetime.strptime(m["meeting_date"], "%Y-%m-%d").date()
    except ValueError:
        return False
    if day < start:
        return False
    if (m["recur_freq"] or "") == "weekly" and m["recur_until"]:
        try:
            until = datetime.strptime(m["recur_until"], "%Y-%m-%d").date()
        except ValueError:
            return day == start
        return day <= until and (day - start).days % 7 == 0
    return day == start


def _notify_tick():
    settings = get_settings()
    if settings.get("notif_enabled") != "1":
        return
    now = datetime.now()
    today = now.date()
    today_iso = today.isoformat()
    conn = db()
    try:
        if settings.get("notif_tasks") == "1":
            try:
                hh, mm = (settings.get("notif_daily_time") or "08:00").split(":")
                target = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            except ValueError:
                target = now.replace(hour=8, minute=0, second=0, microsecond=0)
            key = f"daily-{today_iso}"
            if target <= now < target + timedelta(minutes=5) and not _notif_already_sent(key):
                due = conn.execute(
                    "SELECT COUNT(*) c FROM tasks WHERE status!='Done' AND deadline!='' AND deadline<=?",
                    (today_iso,)).fetchone()["c"]
                daily = conn.execute(
                    "SELECT COUNT(*) c FROM daily_tasks WHERE task_date=? AND done=0",
                    (today_iso,)).fetchone()["c"]
                meetings_today = [m for m in conn.execute("SELECT * FROM meetings").fetchall()
                                   if _meeting_occurs_on(m, today)]
                if due or daily or meetings_today:
                    parts = []
                    if due: parts.append(f"{due} task{'s' if due != 1 else ''} due")
                    if daily: parts.append(f"{daily} routine item{'s' if daily != 1 else ''}")
                    if meetings_today: parts.append(f"{len(meetings_today)} meeting{'s' if len(meetings_today) != 1 else ''}")
                    mac_notify("Today on VanoAtlas", ", ".join(parts))
                _notif_mark_sent(key)
        if settings.get("notif_meetings") == "1":
            try:
                lead = int(settings.get("notif_lead_minutes") or 15)
            except ValueError:
                lead = 15
            for m in conn.execute("SELECT * FROM meetings").fetchall():
                if not _meeting_occurs_on(m, today):
                    continue
                t = m["start_time"] or m["meeting_time"]
                if not t:
                    continue
                try:
                    hh, mm = t.split(":")[:2]
                    start_dt = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
                except ValueError:
                    continue
                key = f"meeting-{m['id']}-{today_iso}"
                if start_dt - timedelta(minutes=lead) <= now < start_dt and not _notif_already_sent(key):
                    where = f" @ {m['location']}" if m["location"] else ""
                    mac_notify("Upcoming: " + m["title"], f"{t}{where}")
                    _notif_mark_sent(key)
    finally:
        conn.close()


def _notify_loop():
    while True:
        try:
            _notify_tick()
        except Exception:
            pass
        threading.Event().wait(60)


PDF_DIR = DB_DIR / "latex_pdfs"


def find_latex_engine(prefer=None):
    order = ["pdflatex", "xelatex", "tectonic"]
    if prefer and prefer in order:
        order = [prefer] + [e for e in order if e != prefer]
    for exe in order:
        found = shutil.which(exe)
        if found:
            return exe
    return None


_ARABIC_RANGES = ((0x0600, 0x06FF), (0x0750, 0x077F), (0x08A0, 0x08FF),
                   (0xFB50, 0xFDFF), (0xFE70, 0xFEFF))


def _is_arabic_char(ch):
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _ARABIC_RANGES)


def _is_cjk_char(ch):
    cp = ord(ch)
    return 0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF


def _detect_scripts(text):
    scripts = set()
    for ch in text or "":
        if _is_arabic_char(ch):
            scripts.add("arabic")
        elif _is_cjk_char(ch):
            scripts.add("cjk")
        if len(scripts) == 2:
            break
    return scripts


def _default_arabic_font(system=None):
    system = system or platform.system()
    if system == "Windows":
        return "Segoe UI"
    if system == "Darwin":
        return "Geeza Pro"
    return "Noto Sans Arabic"


def _default_cjk_font(system=None):
    system = system or platform.system()
    if system == "Windows":
        return "Microsoft YaHei"
    if system == "Darwin":
        return "PingFang SC"
    return "Noto Sans CJK SC"


def _wrap_arabic_runs(text):
    out = []
    i, n = 0, len(text)
    while i < n:
        if _is_arabic_char(text[i]):
            j = i
            last = i
            while j < n:
                if _is_arabic_char(text[j]):
                    last = j
                    j += 1
                elif text[j] in " \t":
                    k = j
                    while k < n and text[k] in " \t":
                        k += 1
                    if k < n and _is_arabic_char(text[k]):
                        j = k
                    else:
                        break
                else:
                    break
            out.append("\\begin{arabic}" + text[i:last + 1] + "\\end{arabic}")
            i = last + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def wrap_note_as_latex(title, content):
    content = content or ""
    if "\\documentclass" in content:
        return content, None
    escaped_title = (title or "Note").replace("_", r"\_").replace("&", r"\&")
    scripts = _detect_scripts(content) | _detect_scripts(title or "")

    if not scripts:
        return r"""\documentclass[11pt]{article}
\usepackage[a4paper,margin=1in]{geometry}
\usepackage[T1]{fontenc}
\usepackage{amsmath,amssymb,amsthm}
\usepackage[normalem]{ulem}
\usepackage{xcolor}
\usepackage{hyperref}
\title{%s}
\date{\today}
\begin{document}
\maketitle
%s
\end{document}
""" % (escaped_title, content), None

    body = content
    lang_setup = [r"\usepackage{polyglossia}", r"\setmainlanguage{english}"]
    if "arabic" in scripts:
        lang_setup.append(r"\setotherlanguage{arabic}")
        lang_setup.append(r"\newfontfamily\arabicfont[Script=Arabic]{%s}" % _default_arabic_font())
        body = _wrap_arabic_runs(body)
    if "cjk" in scripts:
        lang_setup.append(r"\usepackage{xeCJK}")
        lang_setup.append(r"\setCJKmainfont{%s}" % _default_cjk_font())
    return r"""\documentclass[11pt]{article}
\usepackage[a4paper,margin=1in]{geometry}
\usepackage{fontspec}
%s
\usepackage{amsmath,amssymb,amsthm}
\usepackage[normalem]{ulem}
\usepackage{xcolor}
\usepackage{hyperref}
\title{%s}
\date{\today}
\begin{document}
\maketitle
%s
\end{document}
""" % ("\n".join(lang_setup), escaped_title, body), "xelatex"


def compile_latex_to_pdf(tex_source, base_name="note", prefer_engine=None):
    engine = find_latex_engine(prefer=prefer_engine)
    if not engine:
        return None, (
            "No LaTeX engine found on this machine (pdflatex / xelatex / "
            "tectonic). Install MacTeX or BasicTeX "
            "(brew install --cask basictex), then restart the server."
        )
    if prefer_engine and engine != prefer_engine:
        return None, (
            f"This note contains Arabic and/or Chinese text, which needs "
            f"the '{prefer_engine}' engine to render (plain pdflatex can't "
            f"shape those scripts), but only '{engine}' is installed. "
            f"Install the full distribution with "
            f"'brew install --cask mactex' (or, if you already have "
            f"BasicTeX, run 'sudo tlmgr install {prefer_engine} polyglossia "
            f"xecjk'), then restart the server."
        )

    PDF_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if (c.isalnum() or c in "-_") else "_" for c in base_name) or "note"
    tex_path = PDF_DIR / f"{safe_name}.tex"
    pdf_path = PDF_DIR / f"{safe_name}.pdf"
    tex_path.write_text(tex_source, encoding="utf-8")

    try:
        result = None
        for _ in range(2):
            result = subprocess.run(
                [engine, "-interaction=nonstopmode", "-halt-on-error",
                 "-output-directory", str(PDF_DIR), str(tex_path)],
                cwd=str(PDF_DIR), capture_output=True, text=True, timeout=60,
            )
        if result.returncode != 0 or not pdf_path.exists():
            log_tail = "\n".join((result.stdout or "").splitlines()[-30:])
            return None, f"LaTeX compilation failed:\n{log_tail}"
        return pdf_path, None
    except subprocess.TimeoutExpired:
        return None, "LaTeX compilation timed out after 60s."
    except Exception as e:
        return None, f"Compilation error: {e}"


def _google_creds():
    if not _GCAL_AVAILABLE:
        raise RuntimeError(
            "Google libraries missing. Run:\npip3 install google-api-python-client "
            "google-auth-httplib2 google-auth-oauthlib")
    if not GCAL_CREDS.exists():
        raise RuntimeError(
            f"No credentials file at {GCAL_CREDS}. Download OAuth credentials "
            "from Google Cloud Console and save them there.")
    creds = None
    if GCAL_TOKEN.exists():
        creds = Credentials.from_authorized_user_file(str(GCAL_TOKEN), GCAL_SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
        if not creds:
            flow = InstalledAppFlow.from_client_secrets_file(str(GCAL_CREDS), GCAL_SCOPES)
            creds = flow.run_local_server(port=0)
        GCAL_TOKEN.write_text(creds.to_json())
    return creds


def drive_backup():
    try:
        creds = _google_creds()
        service = _gcal_build("drive", "v3", credentials=creds)
        existing = service.files().list(
            q=f"name='{DRIVE_BACKUP_NAME}' and trashed=false",
            spaces="drive", fields="files(id,name)").execute().get("files", [])
        media = MediaFileUpload(str(DB_PATH), mimetype="application/x-sqlite3")
        if existing:
            service.files().update(fileId=existing[0]["id"], media_body=media).execute()
        else:
            service.files().create(
                body={"name": DRIVE_BACKUP_NAME}, media_body=media, fields="id").execute()
        return {"ok": True, "time": datetime.now().isoformat(timespec="seconds")}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _auto_backup_loop():
    import time
    time.sleep(15)
    while True:
        if GCAL_CREDS.exists():
            r = drive_backup()
            print(f"[drive backup] {r}")
        time.sleep(DRIVE_BACKUP_EVERY_SEC)


CALENDAR_SYNC_EVERY_SEC = 10 * 60


def _auto_calendar_sync_loop():
    import time
    time.sleep(20)
    while True:
        if GCAL_TOKEN.exists():
            try:
                print(f"[auto gcal sync] {gcal_sync()}")
            except Exception as e:
                print(f"[auto gcal sync] error: {e}")
        if ICLOUD_CREDS.exists():
            try:
                print(f"[auto icloud sync] {icloud_sync()}")
            except Exception as e:
                print(f"[auto icloud sync] error: {e}")
        time.sleep(CALENDAR_SYNC_EVERY_SEC)


def gcal_sync():
    try:
        creds = _google_creds()
        service = _gcal_build("calendar", "v3", credentials=creds)
        now = datetime.utcnow().isoformat() + "Z"
        result = service.events().list(calendarId="primary", timeMin=now,
                                       maxResults=200, singleEvents=True,
                                       orderBy="startTime").execute()
        events = result.get("items", [])
        imported = updated = 0
        conn = db()
        for ev in events:
            gid   = ev.get("id", "")
            title = ev.get("summary", "(No title)")
            loc   = ev.get("location", "")
            desc  = ev.get("description", "")
            start = ev["start"].get("dateTime", ev["start"].get("date", ""))
            end_s = ev["end"].get("dateTime", ev["end"].get("date", ""))
            if "T" in start:
                ds = datetime.fromisoformat(start.replace("Z", "+00:00"))
                ev_date, ev_time = str(ds.date()), ds.strftime("%H:%M")
            else:
                ev_date, ev_time = start, ""
            if "T" in end_s:
                de = datetime.fromisoformat(end_s.replace("Z", "+00:00"))
                ev_end = de.strftime("%H:%M")
            else:
                ev_end = ""
            row = conn.execute("SELECT id FROM meetings WHERE google_id=?", (gid,)).fetchone()
            if row:
                conn.execute("UPDATE meetings SET title=?,meeting_date=?,start_time=?,"
                             "end_time=?,location=?,notes=? WHERE google_id=?",
                             (title, ev_date, ev_time, ev_end, loc, desc, gid))
                updated += 1
            else:
                conn.execute("INSERT INTO meetings(title,meeting_date,start_time,end_time,"
                             "location,notes,meeting_type,created_at,google_id) "
                             "VALUES(?,?,?,?,?,?,?,?,?)",
                             (title, ev_date, ev_time, ev_end, loc, desc, "Other",
                              datetime.now().isoformat(timespec="seconds"), gid))
                imported += 1
        conn.commit()
        conn.close()
        return {"ok": True, "imported": imported, "updated": updated}
    except Exception as ex:
        return {"ok": False, "error": f"Sync failed: {ex}"}


def _icloud_creds():
    if not ICLOUD_CREDS.exists():
        return None
    try:
        return json.loads(ICLOUD_CREDS.read_text())
    except Exception:
        return None


def _save_icloud_creds(email, app_password):
    DB_DIR.mkdir(parents=True, exist_ok=True)
    ICLOUD_CREDS.write_text(json.dumps({"email": email, "app_password": app_password}))
    try:
        os.chmod(ICLOUD_CREDS, 0o600)
    except Exception:
        pass


def _icloud_disconnect():
    try:
        if ICLOUD_CREDS.exists():
            ICLOUD_CREDS.unlink()
    except Exception:
        pass


def icloud_status():
    creds = _icloud_creds()
    return {"connected": bool(creds), "email": (creds or {}).get("email", "")}


def _ical_text(vevent, key, default=""):
    v = vevent.get(key)
    return str(v) if v is not None else default


def icloud_sync():
    try:
        if not _CALDAV_AVAILABLE:
            raise RuntimeError(
                "The 'caldav' library isn't installed. Run:\npip3 install caldav")
        creds = _icloud_creds()
        if not creds or not creds.get("email") or not creds.get("app_password"):
            raise RuntimeError(
                "iCloud isn't connected yet — click 'Connect iCloud Calendar' first.")

        client = caldav.DAVClient(url=ICLOUD_URL, username=creds["email"],
                                   password=creds["app_password"])
        principal = client.principal()
        calendars = principal.calendars()

        window_start = datetime.now() - timedelta(days=30)
        window_end = datetime.now() + timedelta(days=180)

        imported = updated = 0
        conn = db()
        for cal in calendars:
            try:
                if hasattr(cal, "search"):
                    events = cal.search(start=window_start, end=window_end,
                                         event=True, expand=True)
                else:
                    events = cal.date_search(start=window_start, end=window_end)
            except Exception:
                continue
            for ev in events:
                try:
                    vevents = ev.icalendar_instance.walk("VEVENT")
                    if not vevents:
                        continue
                    vevent = vevents[0]
                except Exception:
                    continue
                uid = _ical_text(vevent, "uid")
                if not uid:
                    continue
                title = _ical_text(vevent, "summary", "(No title)")
                location = _ical_text(vevent, "location")
                description = _ical_text(vevent, "description")
                dtstart_prop = vevent.get("dtstart")
                if dtstart_prop is None:
                    continue
                dtstart = dtstart_prop.dt
                dtend_prop = vevent.get("dtend")
                dtend = dtend_prop.dt if dtend_prop is not None else None
                if isinstance(dtstart, datetime):
                    ev_date, ev_time = dtstart.date().isoformat(), dtstart.strftime("%H:%M")
                else:
                    ev_date, ev_time = dtstart.isoformat(), ""
                ev_end = dtend.strftime("%H:%M") if isinstance(dtend, datetime) else ""

                row = conn.execute("SELECT id FROM meetings WHERE caldav_uid=?", (uid,)).fetchone()
                if row:
                    conn.execute(
                        "UPDATE meetings SET title=?,meeting_date=?,start_time=?,"
                        "end_time=?,location=?,notes=? WHERE caldav_uid=?",
                        (title, ev_date, ev_time, ev_end, location, description, uid))
                    updated += 1
                else:
                    conn.execute(
                        "INSERT INTO meetings(title,meeting_date,start_time,end_time,"
                        "location,notes,meeting_type,created_at,caldav_uid) "
                        "VALUES(?,?,?,?,?,?,?,?,?)",
                        (title, ev_date, ev_time, ev_end, location, description, "Other",
                         datetime.now().isoformat(timespec="seconds"), uid))
                    imported += 1
        conn.commit()
        conn.close()
        return {"ok": True, "imported": imported, "updated": updated}
    except Exception as ex:
        return {"ok": False, "error": f"Sync failed: {ex}"}


HTML = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#8a6dff">
<title>VanoAtlas</title>
<link rel="manifest" href="/manifest.json">
<link rel="icon" href="/icon-192.png">
<link rel="apple-touch-icon" href="/icon-192.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="VanoAtlas">
<style>
:root{
  --bg:rgba(251,247,239,.88); --panel:rgba(255,253,248,.97); --panel2:rgba(240,232,212,.95); --panel3:rgba(244,236,220,.95);
  --side:rgba(244,236,220,.96); --line:#DDD5C4; --line2:#C9BFA8;
  --photowash:linear-gradient(180deg,rgba(251,247,239,.62),rgba(251,247,239,.88));
  --txt:#2C2620; --mut:#5C5347; --dim:#948A78;
  --acc:#1F4E37; --acc2:#1F4E37; --accbg:#EAF2EA;
  --red:#93360F; --redbg:#FDF0E8;
  --amber:#C9881E; --amberbg:rgba(201,136,30,.14);
  --green:#4E7A4E; --greenbg:#E8F2E8;
  --teal:#C9881E; --tealbg:rgba(201,136,30,.14);
  --pink:#BD4B1B; --r:10px;
  --st-todo:#BD4B1B; --st-wip:#1F4E37; --st-rev:#4E7A4E; --st-done:#4E7A4E;
  --pri-hi:#93360F; --pri-no:#1F4E37; --pri-lo:#948A78;
  --pc0:#1F4E37; --pc1:#BD4B1B; --pc2:#C9881E; --pc3:#4E7A4E;
  --pc4:#93360F; --pc5:#7A5C2E; --pc6:#3E6B54; --pc7:#A0561F;
  --logo1:#1F4E37; --logo2:#4E7A4E; --oninv:#FBF7EF;
  --sh1:0 4px 14px rgba(44,38,32,.10);
  --sh2:0 24px 70px rgba(44,38,32,.22);
  --sh3:0 10px 30px rgba(44,38,32,.18);
  --ovlc:rgba(44,38,32,.38);
  color-scheme:light;
}
:root[data-theme="night"]{
  --bg:rgba(10,14,28,.88); --panel:rgba(16,22,45,.97); --panel2:rgba(22,30,60,.95); --panel3:rgba(28,37,71,.95);
  --side:rgba(16,22,45,.96); --line:#232d54; --line2:#2d3a6b;
  --photowash:linear-gradient(180deg,rgba(4,7,18,.62),rgba(4,7,18,.90));
  --txt:#e8edfb; --mut:#8a95bb; --dim:#5c6690;
  --acc:#6366f1; --acc2:#818cf8; --accbg:rgba(99,102,241,.14);
  --red:#f87171; --redbg:rgba(248,113,113,.13);
  --amber:#fbbf24; --amberbg:rgba(251,191,36,.12);
  --green:#34d399; --greenbg:rgba(52,211,153,.12);
  --teal:#2dd4bf; --tealbg:rgba(45,212,191,.12);
  --pink:#f472b6;
  --st-todo:#8a95bb; --st-wip:#818cf8; --st-rev:#fbbf24; --st-done:#34d399;
  --pri-hi:#f87171; --pri-no:#818cf8; --pri-lo:#5c6690;
  --pc0:#6366f1; --pc1:#2dd4bf; --pc2:#f472b6; --pc3:#fbbf24;
  --pc4:#34d399; --pc5:#f87171; --pc6:#818cf8; --pc7:#fb923c;
  --logo1:#6366f1; --logo2:#8b5cf6; --oninv:#0a0e1c;
  --sh1:0 4px 14px rgba(0,0,0,.35);
  --sh2:0 24px 70px rgba(0,0,0,.5);
  --sh3:0 10px 30px rgba(0,0,0,.4);
  --ovlc:rgba(4,7,18,.66);
  color-scheme:dark;
}
:root[data-theme="quantum"]{
  --bg:rgba(8,6,24,.90); --panel:rgba(15,10,38,.97); --panel2:rgba(22,14,52,.95); --panel3:rgba(28,18,64,.95);
  --side:rgba(15,10,38,.96); --line:#2c1f5c; --line2:#3d2a7a;
  --photowash:linear-gradient(180deg,rgba(6,4,20,.65),rgba(6,4,20,.92));
  --txt:#eae6ff; --mut:#9c8fd6; --dim:#635698;
  --acc:#a855f7; --acc2:#22d3ee; --accbg:rgba(168,85,247,.16);
  --red:#fb7185; --redbg:rgba(251,113,133,.14);
  --amber:#facc15; --amberbg:rgba(250,204,21,.12);
  --green:#34d399; --greenbg:rgba(52,211,153,.12);
  --teal:#22d3ee; --tealbg:rgba(34,211,238,.13);
  --pink:#f472b6;
  --st-todo:#9c8fd6; --st-wip:#a855f7; --st-rev:#facc15; --st-done:#34d399;
  --pri-hi:#fb7185; --pri-no:#a855f7; --pri-lo:#635698;
  --pc0:#a855f7; --pc1:#22d3ee; --pc2:#f472b6; --pc3:#facc15;
  --pc4:#34d399; --pc5:#fb7185; --pc6:#818cf8; --pc7:#fb923c;
  --logo1:#a855f7; --logo2:#22d3ee; --oninv:#08061a;
  --sh1:0 4px 18px rgba(168,85,247,.25);
  --sh2:0 24px 80px rgba(80,20,180,.45);
  --sh3:0 10px 34px rgba(168,85,247,.32);
  --ovlc:rgba(6,4,20,.72);
  color-scheme:dark;
}
:root[data-theme="quantum"] .mark{animation:quantumGlow 3s ease-in-out infinite}
@keyframes quantumGlow{
  0%,100%{box-shadow:0 0 6px 0 rgba(168,85,247,.55),0 0 0 0 rgba(34,211,238,0)}
  50%{box-shadow:0 0 16px 4px rgba(168,85,247,.75),0 0 22px 6px rgba(34,211,238,.45)}
}
#view.viewenter{animation:viewIn .28s cubic-bezier(.2,.7,.3,1)}
@keyframes viewIn{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
.card,.panel,.kpi,.col,.task,.chip,input,select,textarea,#side,#top,#modal{
  transition:background-color .25s ease,border-color .25s ease,color .25s ease,box-shadow .25s ease;
}
.btn{transition:background-color .18s ease,color .18s ease,border-color .18s ease,transform .12s ease}
.btn:active{transform:scale(.96)}
.btn.ghost.on{background:var(--accbg);color:var(--acc2);border-color:transparent}
.task{transition:transform .15s ease,box-shadow .15s ease}
.task:hover{transform:translateY(-2px)}
.gnode circle{transition:r .15s,fill .15s}
.gnode:hover circle{r:12;fill:var(--acc2)}
.gnode:hover text{fill:var(--acc2);font-weight:600}
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%}
body{
  background:transparent;color:var(--txt);
  font:14px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",Inter,Roboto,sans-serif;
  -webkit-font-smoothing:antialiased;overflow:hidden;
}
::-webkit-scrollbar{width:9px;height:9px}
::-webkit-scrollbar-thumb{background:var(--line2);border-radius:6px}
::-webkit-scrollbar-track{background:transparent}
button{font:inherit;color:inherit;background:none;border:none;cursor:pointer}
input,select,textarea{
  font:inherit;color:var(--txt);background:var(--panel3);
  border:1px solid var(--line2);border-radius:8px;padding:7px 10px;outline:none;
  transition:border-color .12s;
}
input:focus,select:focus,textarea:focus{border-color:var(--acc)}
textarea{resize:vertical;min-height:80px}

#app{display:flex;flex-direction:column;height:100vh}
#side{
  width:100%;background:var(--side);border-right:none;border-bottom:1px solid var(--line);
  display:flex;flex-direction:row;align-items:center;padding:8px 14px;gap:2px;overflow-x:auto;flex:none;
}
#logo{display:flex;align-items:center;gap:8px;padding:0 12px 0 0;flex:none}
#logo .mark{
  width:28px;height:28px;border-radius:8px;display:grid;place-items:center;
  background:linear-gradient(135deg,var(--logo1),var(--logo2));color:#fff;font-weight:700;font-size:14px;
}
#logo b{font-size:14px;letter-spacing:.2px}
#logo span{display:none}
.nav{
  display:flex;align-items:center;gap:8px;padding:8px 12px;border-radius:8px;
  color:var(--mut);font-weight:500;width:auto;text-align:left;transition:all .12s;
  font-size:13px;white-space:nowrap;flex:none;
}
.nav:hover{background:var(--panel2);color:var(--txt)}
.nav.on{background:var(--accbg);color:var(--acc2)}
.nav svg{width:16px;height:16px;flex:none}
.nav .k{display:none}
#side .grow{flex:1;min-width:8px}
#sync,#theme,#icloudsync,#icloudcfg,#drivebk,#notifbtn{margin:0 0 0 6px;padding:8px 12px;border-radius:8px;background:var(--panel2);
  color:var(--mut);font-size:12.5px;display:flex;gap:8px;align-items:center;justify-content:center;transition:all .12s;flex:none;white-space:nowrap}
#sync:hover,#theme:hover,#icloudsync:hover,#icloudcfg:hover,#drivebk:hover,#notifbtn:hover{color:var(--txt);background:var(--panel3)}

#main{flex:1;display:flex;flex-direction:column;min-width:0}
#top{
  height:56px;min-height:56px;border-bottom:1px solid var(--line);
  display:flex;align-items:center;gap:12px;padding:0 20px;background:var(--panel);
}
#vtitle{font-size:16px;font-weight:650}
#search{width:250px;background:var(--panel2);border-color:var(--line)}
#top .sp{flex:1}
.btn{
  display:inline-flex;align-items:center;gap:7px;padding:8px 14px;border-radius:8px;
  font-weight:550;font-size:13px;transition:all .12s;white-space:nowrap;
}
.btn.pri{background:var(--acc);color:#fff}
.btn.pri:hover{background:#5457e8}
.btn.ghost{background:var(--panel2);color:var(--mut);border:1px solid var(--line)}
.btn.ghost:hover{color:var(--txt);border-color:var(--line2)}
.btn.danger{background:var(--redbg);color:var(--red)}
#view{flex:1;overflow:auto;padding:20px;background:var(--bg)}

.chip{display:inline-flex;align-items:center;gap:5px;font-size:11px;font-weight:600;
  padding:2px 8px;border-radius:20px;white-space:nowrap}
.chip.timerange{background:var(--panel3);color:var(--mut);font-size:10.5px;flex:none;
  font-variant-numeric:tabular-nums;letter-spacing:.2px}
.chip.timerange .tarrow{width:16px;height:1.5px;background:var(--dim);position:relative;flex:none;margin:0 1px}
.chip.timerange .tarrow::after{content:'';position:absolute;right:-1px;top:-2.5px;border:3px solid transparent;
  border-left-color:var(--dim)}
.dot{width:7px;height:7px;border-radius:50%;flex:none}
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--r)}
.empty{color:var(--dim);text-align:center;padding:40px 10px;font-size:13px}
h3.sec{font-size:12px;font-weight:650;color:var(--mut);text-transform:uppercase;
  letter-spacing:.7px;margin:0 0 10px}

.kpi{padding:16px;background:var(--panel);border:1px solid var(--line);border-radius:var(--r)}
.kpi b{font-size:26px;font-weight:700;display:block;line-height:1.15}
.kpi span{font-size:12px;color:var(--mut)}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:var(--r);padding:16px}
.row{display:flex;align-items:center;gap:10px;padding:8px 10px;border-radius:8px;
  transition:background .12s;cursor:pointer}
.row:hover{background:var(--panel2)}
.row .t{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px}
.row .d{font-size:11.5px;color:var(--mut);white-space:nowrap}
.pbar{height:6px;background:var(--panel3);border-radius:4px;overflow:hidden;flex:1}
.pbar i{display:block;height:100%;background:linear-gradient(90deg,var(--acc),var(--acc2));border-radius:4px;transition:width .3s}

#board{display:flex;gap:14px;align-items:flex-start;height:100%;min-height:400px}
.col{
  width:272px;min-width:272px;max-width:272px;background:var(--panel);border:1px solid var(--line);
  border-radius:var(--r);display:flex;flex-direction:column;max-height:100%;
}
.col.over{border-color:var(--acc);background:var(--panel2)}
.colhead{display:flex;align-items:center;gap:8px;padding:12px 14px;font-weight:650;font-size:13px}
.colhead .n{color:var(--dim);font-weight:600;font-size:12px}
.colhead .add{margin-left:auto;color:var(--dim);font-size:16px;padding:0 4px;border-radius:6px}
.colhead .add:hover{color:var(--acc2)}
.collist{padding:4px 10px 12px;overflow-y:auto;overflow-x:hidden;display:flex;flex-direction:column;gap:8px;min-height:30px;min-width:0}
.task{
  background:var(--panel2);border:1px solid var(--line);border-radius:9px;padding:11px 12px;
  cursor:grab;transition:transform .12s,border-color .12s,box-shadow .12s;min-width:0;max-width:100%;box-sizing:border-box;
}
.task:hover{border-color:var(--line2);transform:translateY(-1px);box-shadow:var(--sh1)}
.task.drag{opacity:.4}
.task .tt{font-weight:550;font-size:13px;line-height:1.35;display:flex;gap:7px;align-items:flex-start;min-width:0}
.task .tt span:last-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.task .tt .dot{margin-top:5px}
.task .meta{display:flex;flex-wrap:wrap;gap:5px;margin-top:8px;min-width:0}
.task .meta .chip{max-width:100%;overflow:hidden;text-overflow:ellipsis;min-width:0}
.task .desc{font-size:12px;color:var(--mut);margin-top:5px;display:-webkit-box;
  -webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.tmeta{display:flex;align-items:center;gap:7px;margin-top:8px;padding-top:7px;border-top:1px solid var(--line)}
.tbtn{width:22px;height:22px;flex:none;border-radius:50%;background:var(--panel3);color:var(--mut);
  display:flex;align-items:center;justify-content:center;font-size:10px;cursor:pointer;transition:all .12s}
.tbtn:hover{background:var(--accbg);color:var(--acc2)}
.tbtn.on{background:var(--red);color:#fff}
.ttime{font-size:11px;color:var(--dim)}

.projgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:14px}
.proj{padding:16px;cursor:pointer;transition:transform .12s,border-color .12s}
.proj:hover{transform:translateY(-2px);border-color:var(--line2)}
.proj h4{font-size:14.5px;margin-bottom:4px}
.proj .dom{font-size:11.5px;color:var(--mut)}
.proj .stats{display:flex;align-items:center;gap:10px;margin-top:12px;font-size:12px;color:var(--mut)}

#aghead{display:flex;align-items:center;gap:10px;margin-bottom:14px}
#agtitle{font-size:16px;font-weight:650;min-width:170px}
.aggrid{display:grid;grid-template-columns:repeat(7,1fr);gap:6px}
.agdow{font-size:11px;font-weight:650;color:var(--dim);text-transform:uppercase;
  letter-spacing:.5px;text-align:center;padding:4px 0}
.agcell{
  background:var(--panel);border:1px solid var(--line);border-radius:8px;min-height:96px;
  padding:6px;cursor:pointer;transition:border-color .12s;overflow:hidden;
}
.agcell:hover{border-color:var(--line2)}
.agcell.out{opacity:.38}
.agcell.today{border-color:var(--acc)}
.agcell.sel{border-color:var(--acc2);box-shadow:0 0 0 1px var(--acc2)}
.agcell .dn{font-size:11.5px;font-weight:600;color:var(--mut);margin-bottom:4px}
.agcell.today .dn{color:var(--acc2)}
.agev{font-size:10.5px;font-weight:550;padding:1.5px 6px;border-radius:5px;margin-bottom:3px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.agmore{font-size:10px;color:var(--dim)}
.agdots{display:none}
.agweek{display:grid;grid-template-columns:repeat(7,1fr);gap:8px}
.agwcol{background:var(--panel);border:1px solid var(--line);border-radius:8px;
  min-height:300px;padding:8px}
.agwcol.today{border-color:var(--acc)}
.agwcol h5{font-size:11px;color:var(--mut);text-align:center;margin-bottom:8px;font-weight:600}
.agwcol.today h5{color:var(--acc2)}
.agwev{font-size:11px;padding:5px 7px;border-radius:6px;margin-bottom:5px;cursor:pointer;line-height:1.3}
.agwev b{display:block;font-size:10px;opacity:.75;font-weight:600}

.dailywrap{max-width:640px}
.dcat{margin-bottom:18px}
.drow{display:flex;align-items:center;gap:10px;padding:9px 12px;background:var(--panel);
  border:1px solid var(--line);border-radius:8px;margin-bottom:6px;transition:opacity .15s}
.drow.done .t{text-decoration:line-through;color:var(--dim)}
.chk{width:18px;height:18px;border-radius:5px;border:1.5px solid var(--line2);flex:none;
  display:grid;place-items:center;font-size:11px;color:#fff;
  transition:background-color .15s,border-color .15s,transform .22s cubic-bezier(.34,1.56,.64,1)}
.chk.on{background:var(--green);border-color:var(--green);color:var(--oninv);transform:scale(1.08)}

#noteswrap{display:grid;grid-template-columns:240px 1fr;gap:16px;height:100%}
.notesidebar{background:var(--panel);border:1px solid var(--line);border-radius:var(--r);
  padding:10px 8px;display:flex;flex-direction:column;min-height:0;align-self:start;
  max-height:100%;box-shadow:var(--sh1)}
#notelist{overflow-y:auto;display:flex;flex-direction:column;gap:1px;padding-right:2px}
.notecat{display:flex;flex-direction:column}
.notecathead{display:flex;align-items:center;gap:6px;padding:7px 6px;cursor:pointer;
  border-radius:6px;font-size:11.5px;font-weight:650;color:var(--mut);
  text-transform:uppercase;letter-spacing:.3px;user-select:none}
.notecathead:hover{background:var(--panel2);color:var(--txt)}
.notecathead .chev{width:10px;flex:none;font-size:9px;transition:transform .12s;opacity:.7;text-transform:none}
.notecat.collapsed .notecathead .chev{transform:rotate(-90deg)}
.notecathead .cname{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.notecathead .ccount{font-size:10.5px;color:var(--dim);font-weight:600}
.notecathead .cadd{width:16px;height:16px;border-radius:5px;flex:none;display:grid;place-items:center;
  font-size:13px;color:var(--mut);opacity:0;transition:opacity .12s,background .12s;text-transform:none}
.notecathead:hover .cadd{opacity:1}
.notecathead .cadd:hover{background:var(--panel3);color:var(--acc2)}
.notecat-notes{display:flex;flex-direction:column;gap:0;margin-bottom:6px}
.notecat.collapsed .notecat-notes{display:none}
.noteitem{display:flex;align-items:center;gap:4px;padding:5px 6px 5px 20px;cursor:pointer;
  border-radius:6px;font-size:12.5px;color:var(--txt)}
.noteitem:hover{background:var(--panel2)}
.noteitem.on{background:var(--accbg);color:var(--acc2);font-weight:600}
.noteitem .nt{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.noteitem select.notemove{opacity:0;flex:none;width:14px;font-size:10px;background:none;border:none;
  color:var(--dim);padding:0;cursor:pointer;transition:opacity .12s;appearance:none;-webkit-appearance:none;text-align:center}
.noteitem:hover select.notemove,.noteitem select.notemove:focus{opacity:.85}
.notecat-empty{padding:4px 6px 6px 20px;font-size:11px;color:var(--dim);font-style:italic}
#noteedit{display:flex;flex-direction:column;gap:10px;min-height:0;height:100%}
.notetoolbar{display:flex;flex-wrap:wrap;gap:4px;padding:6px;border:1px solid var(--line);border-radius:8px;background:var(--panel3)}
.notetoolbar button{border:1px solid transparent;background:transparent;color:var(--txt);border-radius:6px;
  padding:5px 9px;font-size:12.5px;cursor:pointer;line-height:1;transition:background .12s,border-color .12s}
.notetoolbar button:hover{background:var(--panel2);border-color:var(--line)}
.notetoolbar button.micbtn.rec{background:rgba(220,60,60,.14);border-color:rgba(220,60,60,.5);color:#c53535;
  animation:micpulse 1.1s ease-in-out infinite}
@keyframes micpulse{0%,100%{box-shadow:0 0 0 0 rgba(220,60,60,.35)}50%{box-shadow:0 0 0 5px rgba(220,60,60,0)}}
.notetoolbar .tbsep{width:1px;align-self:stretch;background:var(--line);margin:2px 3px;flex:none}
.notetoolbar button.tb-b{font-weight:800}
.notetoolbar button.tb-i{font-style:italic}
.notetoolbar button.tb-u{text-decoration:underline}
.notetoolbar button.tb-s{text-decoration:line-through}
.notetoolbar select.dictlang{border:1px solid var(--line);border-radius:6px;background:var(--panel2);
  color:var(--txt);font-size:11.5px;padding:4px 6px;flex:none;max-width:150px}
.notesplit{display:flex;gap:10px;flex:1;min-height:60vh}
.notesplit textarea{flex:1;min-height:300px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px}
.notebody-word{flex:1;min-height:300px;background:#fff;color:#1a1a1a;border:1px solid var(--line);
  border-radius:8px;padding:22px 26px;font-family:Georgia,'Times New Roman',serif;font-size:14.5px;
  line-height:1.65;overflow:auto;outline:none}
.notebody-word h1{font-size:22px;margin:.6em 0 .3em}
.notebody-word h2{font-size:18px;margin:.6em 0 .3em}
.notebody-word h3{font-size:15.5px;margin:.6em 0 .3em}
.notebody-word p{margin:0 0 .9em}
.notebody-word blockquote{margin:.6em 0;padding:4px 16px;border-left:3px solid #c9a86a;color:#555;font-style:italic}
.notebody-word ul,.notebody-word ol{margin:.4em 0 .9em;padding-left:26px}
.notebody-word pre{background:#f3f1ea;border-radius:6px;padding:10px 12px;font-family:ui-monospace,Menlo,monospace;
  font-size:12.5px;overflow:auto;white-space:pre-wrap}
.notebody-word hr{border:none;border-top:1px solid #ccc;margin:1em 0}
.notewordtable{border-collapse:collapse;margin:.6em 0}
.notewordtable td{border:1px solid #ccc;padding:6px 10px;min-width:60px}
.notewordbreak{text-align:center;color:#999;font-size:11px;letter-spacing:1px;margin:1em 0;
  border-top:1px dashed #ccc;border-bottom:1px dashed #ccc;padding:4px 0}
.notewordfn{color:#8a5a2b;cursor:help;font-weight:600}
.latexmath{display:inline-block;background:#eef2fb;color:#2b4a8a;border:1px solid #d3ddf5;border-radius:4px;
  padding:0 5px;font-family:ui-monospace,Menlo,monospace;font-size:12.5px;cursor:default}
.notemodebtn{font-weight:600}
.pdfpane{flex:1.15;min-width:0;border:1px solid var(--line);border-radius:8px;background:#525659;
  display:flex;align-items:center;justify-content:center;overflow:hidden}
.splith{width:6px;flex:none;cursor:col-resize;background:var(--line);border-radius:3px;transition:background .12s}
.splith:hover,.splith.active{background:var(--acc)}
.pdfpane iframe{width:100%;height:100%;border:0;background:#fff}
.pdfpane .empty{color:#c7c9cb;font-size:12.5px}
.pdferr{padding:12px;font-size:11.5px;color:var(--red);white-space:pre-wrap;overflow:auto;
  height:100%;width:100%;box-sizing:border-box;margin:0;font-family:ui-monospace,Menlo,monospace}
@media (max-width:900px){ .notesplit{flex-direction:column} .pdfpane{min-height:260px} }

.winrow{display:flex;gap:12px;padding:13px 15px;margin-bottom:8px;align-items:flex-start}
.winrow .ic{font-size:19px;width:30px;text-align:center;flex:none}
.winrow h5{font-size:13.5px}
.winrow p{font-size:12px;color:var(--mut)}

.fintab{padding:7px 14px;border-radius:8px;font-size:13px;font-weight:550;color:var(--mut);
  background:var(--panel);border:1px solid var(--line)}
.fintab.on{background:var(--accbg);color:var(--acc2);border-color:transparent}
table.tbl{width:100%;border-collapse:collapse}
.tbl th{font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:var(--dim);
  text-align:left;padding:8px 10px;border-bottom:1px solid var(--line)}

#ovl{position:fixed;inset:0;background:var(--ovlc);backdrop-filter:blur(3px);
  display:none;place-items:center;z-index:50}
#ovl.show{display:grid}
#modal{width:460px;max-width:94vw;max-height:88vh;overflow-y:auto;background:var(--panel2);
  border:1px solid var(--line2);border-radius:14px;padding:20px;
  box-shadow:var(--sh2);animation:pop .16s ease}
@keyframes pop{from{transform:scale(.96);opacity:0}to{transform:scale(1);opacity:1}}
#modal h3{font-size:15px;margin-bottom:16px}
.field{margin-bottom:12px}
.field label{display:block;font-size:11.5px;font-weight:600;color:var(--mut);margin-bottom:5px}
.field input,.field select,.field textarea{width:100%}
.frow{display:grid;grid-template-columns:1fr 1fr;gap:10px}
#modal .acts{display:flex;gap:8px;margin-top:18px}
#modal .acts .sp{flex:1}

@media (max-width:1180px){
  #search{width:170px}
}
@media (max-width:1000px){
  #side{gap:1px}
  .nav{padding:9px 10px;font-size:0;gap:0;justify-content:center}
  .nav svg{width:18px;height:18px}
  #sync span,#theme span,#icloudsync span,#drivebk span,#notifbtn span{display:none}
  #sync,#theme,#icloudsync,#drivebk,#notifbtn{padding:9px 10px}
  #search{width:130px}
}

@media (max-width:760px){
  #app{flex-direction:column-reverse}
  #side{
    width:100%;min-width:0;height:60px;flex-direction:row;align-items:center;
    padding:6px 8px calc(6px + env(safe-area-inset-bottom));gap:2px;
    border-right:none;border-top:1px solid var(--line);overflow-x:auto;
  }
  #logo{display:none}
  .nav{width:auto;padding:9px 11px;font-size:0;gap:0;justify-content:center}
  .nav svg{width:20px;height:20px}
  .nav .k{display:none}
  #side .grow{min-width:4px}
  #sync,#theme,#icloudsync,#icloudcfg,#drivebk{margin:0 0 0 2px;padding:9px 11px}
  #synctxt,#themetxt,#icloudtxt,#drivetxt{display:none}
  #top{height:52px;min-height:52px;padding:0 12px;gap:8px}
  #vtitle{font-size:15px}
  #search{width:110px;flex:1;min-width:0}
  #view{padding:12px;-webkit-overflow-scrolling:touch}
  .col{width:248px;min-width:248px}
  .kpi{padding:12px}
  .kpi b{font-size:20px}
  .projgrid{grid-template-columns:1fr}
  #noteswrap{grid-template-columns:1fr;grid-template-rows:auto 1fr}
  #notelist{max-height:34vh;flex-direction:column;overflow-x:hidden;overflow-y:auto}
  .agcell{min-height:64px;padding:4px}
  .agev{display:none}
  .agcell .dn{margin-bottom:2px}
  .agdots{display:flex;gap:2px;flex-wrap:wrap}
  #aghead{flex-wrap:wrap}
  .agweek{grid-template-columns:1fr;gap:6px}
  .agwcol{min-height:0}
  #modal{width:100%;max-width:100vw;max-height:92vh;border-radius:14px 14px 0 0;
    align-self:end}
  .frow{grid-template-columns:1fr}
}
@media (max-width:760px){ #ovl.show{align-items:end} }

#side,#top,#view,.card,.panel,.kpi,.col,.task,#modal,.tbl,.agwcol,.agcell,.drow,.row,.notesidebar,
input,select,textarea,.pbar,#toast,#sync,#theme,#icloudsync,#icloudcfg,#drivebk{
  backdrop-filter:blur(18px) saturate(1.15);
  -webkit-backdrop-filter:blur(18px) saturate(1.15);
}

#toast{position:fixed;bottom:22px;left:50%;transform:translateX(-50%) translateY(80px);
  background:var(--panel3);border:1px solid var(--line2);color:var(--txt);
  padding:10px 18px;border-radius:10px;font-size:13px;z-index:60;
  transition:transform .25s ease;box-shadow:var(--sh3)}
#toast.show{transform:translateX(-50%) translateY(0)}

.hwovl{position:fixed;inset:0;background:rgba(4,7,18,.55);backdrop-filter:blur(6px);
  -webkit-backdrop-filter:blur(6px);display:none;place-items:center;z-index:70;padding:24px}
.hwovl.show{display:grid}
.hwpanel{display:flex;gap:16px;max-width:1100px;width:100%;max-height:92vh}
.hwpage-wrap{flex:1.3;overflow:auto;border-radius:10px;box-shadow:var(--sh2);
  display:flex;justify-content:center;padding:12px;background:rgba(0,0,0,.15)}
.hw-page{width:640px;min-height:880px;padding:56px 48px;box-sizing:border-box;
  font-size:22px;line-height:2;word-wrap:break-word;flex:none}
.hw-h{font-weight:400}
.hw-h1{font-size:1.7em;margin-bottom:.3em}
.hw-p{margin-bottom:.5em}
.hw-li{display:flex;gap:8px;margin-bottom:.3em}
.hw-bullet{opacity:.7}
.hw-math{font-family:KaTeX_Main,serif;display:inline-block;vertical-align:middle;margin:0 .15em}
.hw-math-fallback{font-family:ui-monospace,Menlo,monospace;font-size:.7em;opacity:.75}
.hwside{width:230px;flex:none;background:var(--panel);border:1px solid var(--line);
  border-radius:var(--r);padding:16px;display:flex;flex-direction:column;gap:12px;overflow-y:auto}
.hwside h3{font-size:14px}
.hwside .field label{display:block;font-size:11px;font-weight:600;color:var(--mut);margin-bottom:5px}
.hwside select,.hwside input[type=range]{width:100%}
.hwside-acts{display:flex;flex-direction:column;gap:8px;margin-top:auto}
.hwstatus{font-size:11px;color:var(--dim);min-height:14px}
@media (max-width:800px){ .hwpanel{flex-direction:column;max-height:96vh} .hw-page{width:100%;min-width:0} }
@media print{
  .bgphoto,.bgwash,#app,#ovl,#toast{display:none!important}
  .hwovl{position:static!important;background:none!important;padding:0!important;
    display:block!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
  .hwpanel{display:block!important;max-width:none!important;max-height:none!important}
  .hwpage-wrap{all:unset!important;display:block!important;overflow:visible!important;background:none!important}
  .hwside{display:none!important}
  #hwPage{width:auto!important;min-height:0!important;box-shadow:none!important;margin:0!important;
    backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
  @page{ size:A4; margin:12mm; }
}

:root{
  --bg:rgba(8,12,31,.86); --panel:rgba(14,18,42,.76); --panel2:rgba(22,28,64,.74); --panel3:rgba(27,34,79,.74);
  --side:rgba(8,11,28,.82); --line:rgba(137,152,255,.14); --line2:rgba(137,152,255,.25);
  --photowash:linear-gradient(180deg,rgba(6,8,20,.62),rgba(6,8,20,.88)); --txt:#f5f7ff; --mut:#b7bfeb; --dim:#7982b9;
  --acc:#8a6dff; --acc2:#b18cff; --accbg:rgba(138,109,255,.16); --red:#ff708e; --redbg:rgba(255,112,142,.14);
  --amber:#ffca57; --amberbg:rgba(255,202,87,.14); --green:#32d7a1; --greenbg:rgba(50,215,161,.12);
  --teal:#41c4ff; --tealbg:rgba(65,196,255,.14); --pink:#f67dff; --r:16px;
  --st-todo:#aab4f7; --st-wip:#8a6dff; --st-rev:#ffca57; --st-done:#32d7a1;
  --pri-hi:#ff708e; --pri-no:#5ea8ff; --pri-lo:#32d7a1; --pc0:#8a6dff; --pc1:#41c4ff; --pc2:#f67dff; --pc3:#32d7a1;
  --pc4:#ffca57; --pc5:#ff708e; --pc6:#9ea8ff; --pc7:#79d3ff; --logo1:#8a6dff; --logo2:#f67dff; --oninv:#09101e;
  --sh1:0 8px 20px rgba(8,10,28,.25); --sh2:0 25px 70px rgba(4,8,20,.46); --sh3:0 12px 32px rgba(14,12,44,.38);
  --ovlc:rgba(5,7,18,.66); color-scheme:dark;
}
:root[data-theme="autumn"]{
  --bg:rgba(251,247,239,.98); --panel:rgba(255,253,248,.97); --panel2:rgba(240,232,212,.95); --panel3:rgba(244,236,220,.96);
  --side:rgba(244,236,220,.98); --line:#DDD5C4; --line2:#C9BFA8; --photowash:none;
  --txt:#2C2620; --mut:#5C5347; --dim:#948A78; --acc:#1F4E37; --acc2:#4E7A4E; --accbg:#EAF2EA;
  --red:#93360F; --redbg:#FDF0E8; --amber:#C9881E; --amberbg:rgba(201,136,30,.14); --green:#4E7A4E; --greenbg:#E8F2E8;
  --teal:#C9881E; --tealbg:rgba(201,136,30,.14); --pink:#BD4B1B; --st-todo:#BD4B1B; --st-wip:#1F4E37; --st-rev:#C9881E; --st-done:#4E7A4E;
  --pri-hi:#93360F; --pri-no:#1F4E37; --pri-lo:#948A78; --pc0:#1F4E37; --pc1:#BD4B1B; --pc2:#C9881E; --pc3:#4E7A4E; --pc4:#93360F; --pc5:#7A5C2E; --pc6:#3E6B54; --pc7:#A0561F;
  --logo1:#1F4E37; --logo2:#4E7A4E; --oninv:#FBF7EF; --sh1:0 6px 18px rgba(44,38,32,.08); --sh2:0 24px 60px rgba(44,38,32,.14); --sh3:0 10px 26px rgba(44,38,32,.10); --ovlc:rgba(44,38,32,.20); color-scheme:light;
}
:root[data-theme="cyber"]{
  --bg:rgba(1,10,12,.9); --panel:rgba(3,18,23,.78); --panel2:rgba(6,26,32,.8); --panel3:rgba(5,33,42,.82);
  --side:rgba(1,12,16,.84); --line:rgba(0,231,255,.14); --line2:rgba(0,231,255,.24); --photowash:linear-gradient(180deg,rgba(0,8,11,.66),rgba(0,8,11,.9));
  --txt:#eaffff; --mut:#89b7c1; --dim:#54818d; --acc:#00f0ff; --acc2:#42ffb3; --accbg:rgba(0,240,255,.12); --red:#ff4e84; --redbg:rgba(255,78,132,.12);
  --amber:#ffe05b; --amberbg:rgba(255,224,91,.12); --green:#42ffb3; --greenbg:rgba(66,255,179,.10); --teal:#00f0ff; --tealbg:rgba(0,240,255,.12); --pink:#cd7dff;
  --st-todo:#8ccdd5; --st-wip:#00f0ff; --st-rev:#ffe05b; --st-done:#42ffb3; --pri-hi:#ff4e84; --pri-no:#00f0ff; --pri-lo:#42ffb3; --pc0:#00f0ff; --pc1:#42ffb3; --pc2:#cd7dff; --pc3:#ffe05b; --pc4:#ff4e84; --pc5:#53d7ff; --pc6:#7efff3; --pc7:#4ef8ca; --logo1:#00f0ff; --logo2:#42ffb3; --oninv:#001114; --sh1:0 8px 22px rgba(0,0,0,.28); --sh2:0 28px 80px rgba(0,240,255,.12); --sh3:0 14px 38px rgba(0,240,255,.14);
}
body{background:transparent;color:var(--txt)}
#app{display:grid;grid-template-columns:220px 1fr;height:100vh}
#side{width:220px;display:flex;flex-direction:column;align-items:stretch;padding:16px 14px;border-right:1px solid var(--line);background:linear-gradient(180deg,color-mix(in srgb,var(--side) 96%,transparent), color-mix(in srgb,var(--side) 86%,transparent));box-shadow:var(--sh2);gap:6px;overflow-y:auto;overflow-x:hidden}
#logo{display:flex;align-items:center;gap:12px;padding:4px 10px 16px;margin-bottom:4px}
#logo .mark{width:42px;height:42px;border-radius:14px;display:grid;place-items:center;background:linear-gradient(135deg,var(--logo1),var(--logo2));color:#fff;font-weight:700;font-size:14px;box-shadow:0 12px 22px color-mix(in srgb,var(--logo1) 22%, transparent)}
#logo .mark svg{width:28px;height:28px;display:block}
#logo b{font-size:14px;display:block;line-height:1.1}
#logo span{display:block;font-size:11px;color:var(--mut);margin-top:2px}
.nav{width:100%;padding:10px 12px;border-radius:12px;color:var(--mut);font-size:13px;gap:10px}
.nav:hover{background:var(--panel2);color:var(--txt)}
.nav.on{background:var(--accbg);color:var(--txt);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--acc2) 32%, transparent)}
.nav .k{display:none}
#side .grow{flex:1;min-height:16px}
#sync,#theme,#icloudsync,#icloudcfg,#drivebk,#notifbtn{margin:0;padding:10px 12px;border-radius:12px;background:var(--panel2);border:1px solid var(--line);justify-content:flex-start;color:var(--mut)}
#sync:hover,#theme:hover,#icloudsync:hover,#icloudcfg:hover,#drivebk:hover,#notifbtn:hover{color:var(--txt);border-color:var(--line2);background:var(--panel3)}
#main{min-width:0;display:flex;flex-direction:column}
#top{height:70px;min-height:70px;padding:0 22px;background:color-mix(in srgb,var(--panel) 94%, transparent);backdrop-filter:blur(10px);border-bottom:1px solid var(--line);gap:14px}
#vtitle{font-size:18px;font-weight:700}
#search{width:340px;max-width:44vw;background:var(--panel2);border:1px solid var(--line);border-radius:999px;padding:11px 16px}
#topactions{display:flex;align-items:center;gap:10px}
.topicon{width:36px;height:36px;border-radius:11px;display:grid;place-items:center;background:var(--panel2);border:1px solid var(--line);color:var(--mut)}
.topicon:hover{color:var(--txt);border-color:var(--line2)}
#profilepill{width:40px;height:40px;border-radius:50%;display:grid;place-items:center;background:linear-gradient(135deg,var(--logo1),var(--logo2));color:#fff;font-weight:700;box-shadow:var(--sh1)}
#newbtn{border-radius:999px;padding:10px 16px}
#view{padding:18px 20px 22px;background:transparent}
.panel,.card,.kpi,.col,.task,#top,#modal{backdrop-filter:blur(8px)}
.ydash{display:flex;flex-direction:column;gap:16px}
.hero-banner{position:relative;min-height:198px;border:1px solid var(--line);border-radius:24px;overflow:hidden;background-size:cover;background-position:center;box-shadow:var(--sh2);padding:26px 26px;display:flex;align-items:flex-end;justify-content:space-between}
.hero-banner::before{content:'';position:absolute;inset:0;background:linear-gradient(135deg,rgba(6,8,18,.58),rgba(6,8,18,.2) 45%,rgba(6,8,18,.62))}
:root[data-theme="autumn"] .hero-banner::before{background:linear-gradient(135deg,rgba(255,253,248,.18),rgba(255,253,248,.06) 45%,rgba(31,78,55,.08))}
.hero-banner>*{position:relative;z-index:1}
.hero-copy h1{font-size:22px;line-height:1.15;margin-bottom:8px}
.hero-copy p{font-size:12px;color:var(--mut);margin-bottom:12px;max-width:580px}
.hero-line{width:72px;height:3px;border-radius:999px;background:linear-gradient(90deg,var(--acc2),transparent)}
.hero-date{width:190px;min-height:148px;border-radius:18px;padding:18px 16px;background:color-mix(in srgb,var(--panel) 82%, transparent);backdrop-filter:blur(10px);border:1px solid var(--line);box-shadow:var(--sh1)}
.hero-date .d1{font-size:15px;font-weight:700;margin-bottom:4px}.hero-date .d2{font-size:13px;margin-bottom:12px}
.hero-date .q{font-size:12px;color:var(--mut);line-height:1.5}
.kpi-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
.show-kpi{padding:16px 18px;border-radius:18px;border:1px solid var(--line);background:color-mix(in srgb,var(--panel) 92%, transparent);box-shadow:var(--sh1);display:flex;align-items:center;gap:14px}
.show-kpi .ico{width:42px;height:42px;border-radius:14px;display:grid;place-items:center;font-size:18px;background:color-mix(in srgb,var(--panel3) 88%, transparent)}
.show-kpi b{display:block;font-size:16px;line-height:1.15}.show-kpi span{font-size:12px;color:var(--mut)}
.dashboard-grid{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(280px,.9fr);gap:16px}
.dashboard-stack{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.show-card{border:1px solid var(--line);border-radius:22px;background:color-mix(in srgb,var(--panel) 93%, transparent);box-shadow:var(--sh1);padding:16px 16px 14px}
.show-card h3{font-size:13px;font-weight:700;margin-bottom:12px}
.show-card .head{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px}
.filter-pills{display:flex;gap:8px;flex-wrap:wrap}
.filter-pills button,.theme-mini{border:none;cursor:pointer;padding:6px 12px;border-radius:999px;background:var(--panel2);color:var(--mut);font:inherit}
.filter-pills button.on,.theme-mini.on{background:var(--accbg);color:var(--txt)}
.taskline,.meetline,.noteline{display:grid;grid-template-columns:auto 1fr auto;gap:10px;align-items:start;padding:10px 0;border-top:1px solid color-mix(in srgb,var(--line) 70%, transparent)}
.taskline:first-of-type,.meetline:first-of-type,.noteline:first-of-type{border-top:none;padding-top:0}
.ck{width:16px;height:16px;border-radius:6px;border:1px solid var(--line2);margin-top:2px;background:var(--panel2)}
.taskline .meta,.meetline .meta,.noteline .meta{font-size:11px;color:var(--mut);margin-top:2px}
.priority-badge,.soft-badge{font-size:11px;padding:4px 10px;border-radius:999px;border:1px solid transparent;white-space:nowrap}
.right-rail{display:grid;gap:16px}
.quote-card{min-height:170px;background-size:cover;background-position:center;position:relative;overflow:hidden}
.quote-card::before{content:'';position:absolute;inset:0;background:linear-gradient(180deg,rgba(0,0,0,.16),rgba(0,0,0,.58))}
:root[data-theme="autumn"] .quote-card::before{background:linear-gradient(180deg,rgba(255,253,248,.04),rgba(44,38,32,.10))}
.quote-card>*{position:relative;z-index:1}
.quote-card .quote{font-size:13px;line-height:1.45;margin-top:46px;max-width:75%}
.progress-bars{display:grid;gap:12px}
.progress-row .label{display:flex;justify-content:space-between;font-size:12px;margin-bottom:6px}
.theme-strip{display:grid;grid-template-columns:1.3fr 1.1fr .8fr .8fr;gap:12px}
.tstrip-card{border:1px solid var(--line);border-radius:18px;background:color-mix(in srgb,var(--panel) 94%, transparent);box-shadow:var(--sh1);padding:14px}
.tstrip-card h4{font-size:12px;margin-bottom:10px}
.theme-previews{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
.theme-preview{cursor:pointer;border-radius:14px;overflow:hidden;border:2px solid transparent;background:var(--panel2)}
.theme-preview.on{border-color:color-mix(in srgb,var(--acc2) 72%, transparent);box-shadow:0 0 0 1px color-mix(in srgb,var(--acc2) 22%, transparent)}
.theme-preview img{display:block;width:100%;height:86px;object-fit:cover}.theme-preview .lab{padding:8px 8px 10px;font-size:12px}
.swatches{display:flex;gap:10px;flex-wrap:wrap}.swatch{width:22px;height:22px;border-radius:50%;border:2px solid rgba(255,255,255,.28)}
.shortcut-list{display:grid;gap:8px}.shortcut{display:flex;align-items:center;gap:10px;font-size:12px}.shortcut kbd{min-width:22px;padding:4px 7px;border-radius:7px;background:var(--panel2);border:1px solid var(--line);font:inherit;text-align:center}
.zenbtn{display:inline-flex;align-items:center;justify-content:center;padding:12px 16px;border-radius:999px;background:linear-gradient(135deg,var(--logo1),var(--logo2));color:white;font-weight:700;width:100%;margin-top:8px}
.demo-note{font-size:11px;color:var(--mut)}
@media (max-width:1180px){
  .kpi-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .dashboard-grid{grid-template-columns:1fr}
  .dashboard-stack{grid-template-columns:1fr}
  .theme-strip{grid-template-columns:1fr 1fr}
}
@media (max-width:900px){
  #app{display:flex}
  #side{width:100%;height:auto;flex-direction:row;align-items:center;overflow-x:auto;overflow-y:hidden;border-right:none;border-bottom:1px solid var(--line)}
  #logo{padding:4px 12px 4px 2px;margin-bottom:0}.nav{width:auto;white-space:nowrap}
  #side .grow{display:none}
  #sync span,#theme span,#icloudsync span,#drivebk span,#notifbtn span{display:none}
  #top{padding:0 14px;gap:10px}#search{width:100%;max-width:none}
  .hero-banner{padding:18px}.hero-date{display:none}
  .theme-strip{grid-template-columns:1fr}
}


html,body{width:100%;height:100%;overflow:hidden;background:var(--app-bg)!important;scroll-behavior:smooth}
:root{
  --app-bg:#0b1028;
  --hero-bg:linear-gradient(135deg,#22285d 0%,#171d49 42%,#251a4e 100%);
  --hero-glow:radial-gradient(circle at 78% 22%,rgba(151,111,255,.35),transparent 34%),radial-gradient(circle at 28% 72%,rgba(66,196,255,.18),transparent 40%);
}
:root[data-theme="autumn"]{
  --app-bg:#FBF7EF;
  --hero-bg:linear-gradient(135deg,#F7EEDB 0%,#EFE2C6 48%,#E6EEDC 100%);
  --hero-glow:radial-gradient(circle at 78% 22%,rgba(201,136,30,.16),transparent 32%),radial-gradient(circle at 26% 74%,rgba(31,78,55,.13),transparent 38%);
}
:root[data-theme="cyber"]{
  --app-bg:#020b0e;
  --hero-bg:linear-gradient(135deg,#03151b 0%,#061f29 48%,#021318 100%);
  --hero-glow:radial-gradient(circle at 78% 22%,rgba(0,240,255,.22),transparent 32%),radial-gradient(circle at 24% 74%,rgba(66,255,179,.16),transparent 40%);
}
#app{height:100dvh;min-height:0;background:var(--app-bg);overflow:hidden}
#side{height:100dvh;min-height:0;position:sticky;top:0;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain;scrollbar-gutter:stable;box-shadow:none!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
#main{height:100dvh;min-height:0;overflow:hidden}
#top{position:sticky;top:0;z-index:30;flex:0 0 70px;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:0 1px 0 var(--line)}
#view{flex:1;min-height:0;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain;-webkit-overflow-scrolling:touch;scrollbar-gutter:stable both-edges;padding:20px clamp(16px,2vw,28px) 34px;background:var(--app-bg)!important;scroll-behavior:smooth}
#view>*{max-width:1680px;margin-left:auto;margin-right:auto}
.panel,.card,.kpi,.col,.task,#modal,.show-card,.show-kpi,.tstrip-card,.hero-date{backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
.card,.panel,.kpi,.col,.task,.show-card,.show-kpi,.tstrip-card,.hero-banner,.nav,.btn,input,select,textarea{
  transition:background-color .22s cubic-bezier(.2,.7,.2,1),border-color .22s cubic-bezier(.2,.7,.2,1),color .18s ease,box-shadow .22s ease,transform .18s cubic-bezier(.2,.7,.2,1);
}
.card:hover,.show-card:hover,.show-kpi:hover,.tstrip-card:hover{transform:translateY(-2px)}
#view.viewenter{animation:viewInSmooth .34s cubic-bezier(.2,.75,.2,1)}
@keyframes viewInSmooth{from{opacity:0;transform:translate3d(0,10px,0)}to{opacity:1;transform:translate3d(0,0,0)}}
.ydash{gap:18px;min-width:0}
.hero-banner{min-height:210px;background-image:var(--hero-glow),var(--hero-bg)!important;background-size:cover!important;background-position:center!important;box-shadow:var(--sh1)!important;isolation:isolate}
.hero-banner::before{background:linear-gradient(135deg,rgba(255,255,255,.035),transparent 42%,rgba(0,0,0,.10))!important}
:root[data-theme="autumn"] .hero-banner::before{background:linear-gradient(135deg,rgba(255,253,248,.48),transparent 48%,rgba(31,78,55,.06))!important}
.quote-card{background-image:var(--hero-glow),var(--hero-bg)!important;min-height:150px;box-shadow:var(--sh1)!important}
.quote-card::before{background:linear-gradient(180deg,transparent,rgba(0,0,0,.10))!important}
:root[data-theme="autumn"] .quote-card::before{background:linear-gradient(180deg,rgba(255,253,248,.16),rgba(44,38,32,.04))!important}
.kpi-grid{grid-template-columns:repeat(4,minmax(170px,1fr));gap:14px}
.dashboard-grid{align-items:start;grid-template-columns:minmax(0,1.55fr) minmax(300px,.85fr)}
.dashboard-stack{align-items:start;grid-template-columns:repeat(2,minmax(0,1fr))}
.right-rail{align-self:start}
.show-card,.tstrip-card{min-width:0;overflow:hidden}
.taskline,.meetline,.noteline{min-width:0}
.taskline>div:nth-child(2),.meetline>div:nth-child(2),.noteline>div:nth-child(2){min-width:0}
.taskline>div:nth-child(2)>div:first-child,.meetline>div:nth-child(2)>div:first-child,.noteline>div:nth-child(2)>div:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.theme-strip{grid-template-columns:minmax(0,1.6fr) minmax(220px,.8fr) minmax(220px,.8fr);align-items:start}
.theme-previews{grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.theme-preview{position:relative;min-width:0;height:138px;border-radius:16px;overflow:hidden;background:var(--panel2);border:1px solid var(--line);box-shadow:none}
.theme-preview .theme-art{height:92px;position:relative;overflow:hidden;background:var(--preview-bg)}
.theme-preview .theme-art::before{content:'';position:absolute;left:10px;top:10px;width:25%;bottom:10px;border-radius:8px;background:var(--preview-side)}
.theme-preview .theme-art::after{content:'';position:absolute;left:39%;right:10px;top:14px;height:18px;border-radius:8px;background:var(--preview-card);box-shadow:0 28px 0 var(--preview-card),0 56px 0 var(--preview-card)}
.theme-preview[data-theme-preview="aurora"]{--preview-bg:linear-gradient(135deg,#181d4d,#251852);--preview-side:rgba(13,17,42,.92);--preview-card:rgba(128,101,255,.28)}
.theme-preview[data-theme-preview="autumn"]{--preview-bg:linear-gradient(135deg,#FBF7EF,#EFE2C6);--preview-side:#F4ECDC;--preview-card:#DCE7D8}
.theme-preview[data-theme-preview="cyber"]{--preview-bg:linear-gradient(135deg,#03141a,#04252f);--preview-side:rgba(1,12,16,.96);--preview-card:rgba(0,240,255,.18)}
:root[data-theme="ivory"]{
  --bg:#F7F5F0; --panel:#FFFFFF; --panel2:#F1EEE7; --panel3:#F6F3ED; --side:#F3F0E9; --line:#E4DED2; --line2:#D3CBBB; --photowash:none;
  --txt:#1C1B19; --mut:#5D5A52; --dim:#9A958A; --acc:#8C6A2F; --acc2:#B08A45; --accbg:#F4ECDD;
  --red:#A33A2B; --redbg:rgba(163,58,43,.14); --amber:#B7791F; --amberbg:rgba(183,121,31,.14); --green:#4F7A52; --greenbg:rgba(79,122,82,.14);
  --teal:#2F6F7A; --tealbg:rgba(47,111,122,.14); --pink:#A34D6B;
  --st-todo:#A34D6B; --st-wip:#8C6A2F; --st-rev:#B7791F; --st-done:#4F7A52; --pri-hi:#A33A2B; --pri-no:#8C6A2F; --pri-lo:#9A958A; --pc0:#8C6A2F;--pc1:#2F6F7A;--pc2:#A34D6B;--pc3:#4F7A52;--pc4:#B7791F;--pc5:#6B5B95;--pc6:#3E6B8A;--pc7:#A0561F;
  --logo1:#1C1B19; --logo2:#8C6A2F; --oninv:#F7F5F0; --sh1:0 6px 18px rgba(30,30,40,.07); --sh2:0 24px 60px rgba(30,30,40,.13); --sh3:0 10px 26px rgba(30,30,40,.10); --ovlc:rgba(30,30,40,.22);
  --app-bg:#F7F5F0; --hero-bg:linear-gradient(135deg,#FFFFFF 0%,#F4EFE4 55%,#EDE6D6 100%); --hero-glow:radial-gradient(circle at 78% 22%,rgba(176,138,69,.16),transparent 34%),radial-gradient(circle at 26% 74%,rgba(47,111,122,.08),transparent 40%); color-scheme:light;
}
.theme-preview[data-theme-preview="ivory"]{--preview-bg:linear-gradient(135deg,#FFFFFF,#EDE6D6);--preview-side:#F3F0E9;--preview-card:#E9DCC2}
:root[data-theme="ivory"] .hero-banner::before{background:linear-gradient(135deg,rgba(255,255,255,.5),transparent 48%,rgba(0,0,0,.03))!important}:root[data-theme="ivory"] .quote-card::before{background:linear-gradient(180deg,rgba(255,255,255,.18),rgba(0,0,0,.03))!important}
:root[data-theme="midnight"]{
  --bg:#0A0A0D; --panel:#131318; --panel2:#1A1A21; --panel3:#202029; --side:#0E0E12; --line:rgba(255,255,255,.07); --line2:rgba(255,255,255,.13); --photowash:none;
  --txt:#EDEAE3; --mut:#A8A397; --dim:#6E6A62; --acc:#D6B57E; --acc2:#E9CD98; --accbg:rgba(214,181,126,.13);
  --red:#F08A80; --redbg:rgba(240,138,128,.14); --amber:#E7B75F; --amberbg:rgba(231,183,95,.14); --green:#8BC79A; --greenbg:rgba(139,199,154,.14);
  --teal:#7FB8C8; --tealbg:rgba(127,184,200,.14); --pink:#E59AB8;
  --st-todo:#E59AB8; --st-wip:#D6B57E; --st-rev:#E7B75F; --st-done:#8BC79A; --pri-hi:#F08A80; --pri-no:#D6B57E; --pri-lo:#6E6A62; --pc0:#D6B57E;--pc1:#7FB8C8;--pc2:#E59AB8;--pc3:#8BC79A;--pc4:#E7B75F;--pc5:#F08A80;--pc6:#B4A6E8;--pc7:#9CC7E8;
  --logo1:#2A2A33; --logo2:#D6B57E; --oninv:#0A0A0D; --sh1:0 8px 20px rgba(0,0,0,.30); --sh2:0 25px 70px rgba(0,0,0,.50); --sh3:0 12px 32px rgba(0,0,0,.40); --ovlc:rgba(0,0,0,.62);
  --app-bg:#0A0A0D; --hero-bg:linear-gradient(135deg,#18181E 0%,#101014 55%,#1B1712 100%); --hero-glow:radial-gradient(circle at 78% 22%,rgba(214,181,126,.16),transparent 34%),radial-gradient(circle at 24% 76%,rgba(127,184,200,.08),transparent 40%); color-scheme:dark;
}
.theme-preview[data-theme-preview="midnight"]{--preview-bg:linear-gradient(135deg,#18181E,#0A0A0D);--preview-side:#0E0E12;--preview-card:rgba(214,181,126,.30)}
:root[data-theme="ocean"]{
  --bg:#06111D; --panel:#0B1A2B; --panel2:#10233A; --panel3:#142B46; --side:#071425; --line:rgba(125,211,252,.10); --line2:rgba(125,211,252,.19); --photowash:none;
  --txt:#E6F1FA; --mut:#93AEC6; --dim:#5E7891; --acc:#38BDF8; --acc2:#5EEAD4; --accbg:rgba(56,189,248,.14);
  --red:#FB7185; --redbg:rgba(251,113,133,.14); --amber:#FBBF24; --amberbg:rgba(251,191,36,.14); --green:#34D399; --greenbg:rgba(52,211,153,.14);
  --teal:#5EEAD4; --tealbg:rgba(94,234,212,.14); --pink:#C084FC;
  --st-todo:#C084FC; --st-wip:#38BDF8; --st-rev:#FBBF24; --st-done:#34D399; --pri-hi:#FB7185; --pri-no:#38BDF8; --pri-lo:#5E7891; --pc0:#38BDF8;--pc1:#5EEAD4;--pc2:#C084FC;--pc3:#34D399;--pc4:#FBBF24;--pc5:#FB7185;--pc6:#818CF8;--pc7:#7DD3FC;
  --logo1:#0EA5E9; --logo2:#14B8A6; --oninv:#06111D; --sh1:0 8px 20px rgba(0,0,0,.30); --sh2:0 25px 70px rgba(0,0,0,.50); --sh3:0 12px 32px rgba(0,0,0,.40); --ovlc:rgba(0,0,0,.62);
  --app-bg:#06111D; --hero-bg:linear-gradient(135deg,#0B2540 0%,#082033 50%,#0A2E3A 100%); --hero-glow:radial-gradient(circle at 78% 22%,rgba(56,189,248,.24),transparent 34%),radial-gradient(circle at 24% 76%,rgba(94,234,212,.13),transparent 40%); color-scheme:dark;
}
.theme-preview[data-theme-preview="ocean"]{--preview-bg:linear-gradient(135deg,#0B2540,#06111D);--preview-side:#071425;--preview-card:rgba(56,189,248,.30)}
:root[data-theme="sakura"]{
  --bg:#FFF8F9; --panel:#FFFFFF; --panel2:#FBECEF; --panel3:#FDF3F5; --side:#FCF1F3; --line:#F0DDE2; --line2:#E4C6CF; --photowash:none;
  --txt:#2B1E23; --mut:#6E5560; --dim:#A68E98; --acc:#B03A66; --acc2:#D46A8F; --accbg:#FBE6EE;
  --red:#B4232C; --redbg:rgba(180,35,44,.14); --amber:#C0841A; --amberbg:rgba(192,132,26,.14); --green:#4C8A62; --greenbg:rgba(76,138,98,.14);
  --teal:#5C7FB0; --tealbg:rgba(92,127,176,.14); --pink:#B03A66;
  --st-todo:#B03A66; --st-wip:#B03A66; --st-rev:#C0841A; --st-done:#4C8A62; --pri-hi:#B4232C; --pri-no:#B03A66; --pri-lo:#A68E98; --pc0:#B03A66;--pc1:#5C7FB0;--pc2:#C0841A;--pc3:#4C8A62;--pc4:#8E5BA6;--pc5:#D46A8F;--pc6:#2F8F8A;--pc7:#A0561F;
  --logo1:#B03A66; --logo2:#E89AB4; --oninv:#FFF8F9; --sh1:0 6px 18px rgba(30,30,40,.07); --sh2:0 24px 60px rgba(30,30,40,.13); --sh3:0 10px 26px rgba(30,30,40,.10); --ovlc:rgba(30,30,40,.22);
  --app-bg:#FFF8F9; --hero-bg:linear-gradient(135deg,#FFF1F4 0%,#FDE4EC 50%,#F6E9F4 100%); --hero-glow:radial-gradient(circle at 78% 22%,rgba(212,106,143,.18),transparent 34%),radial-gradient(circle at 26% 74%,rgba(92,127,176,.08),transparent 40%); color-scheme:light;
}
.theme-preview[data-theme-preview="sakura"]{--preview-bg:linear-gradient(135deg,#FFF1F4,#F6E9F4);--preview-side:#FCF1F3;--preview-card:#F6CFDC}
:root[data-theme="sakura"] .hero-banner::before{background:linear-gradient(135deg,rgba(255,255,255,.5),transparent 48%,rgba(0,0,0,.03))!important}:root[data-theme="sakura"] .quote-card::before{background:linear-gradient(180deg,rgba(255,255,255,.18),rgba(0,0,0,.03))!important}
:root[data-theme="nord"]{
  --bg:#EEF1F6; --panel:#FFFFFF; --panel2:#E6EBF2; --panel3:#EDF1F7; --side:#E8EDF4; --line:#D6DEE9; --line2:#C3CEDD; --photowash:none;
  --txt:#1E2633; --mut:#4C566A; --dim:#8792A6; --acc:#3B5BA9; --acc2:#5E81AC; --accbg:#E3EAF6;
  --red:#BF616A; --redbg:rgba(191,97,106,.14); --amber:#C68A2B; --amberbg:rgba(198,138,43,.14); --green:#5E8C61; --greenbg:rgba(94,140,97,.14);
  --teal:#3C8D93; --tealbg:rgba(60,141,147,.14); --pink:#B48EAD;
  --st-todo:#B48EAD; --st-wip:#3B5BA9; --st-rev:#C68A2B; --st-done:#5E8C61; --pri-hi:#BF616A; --pri-no:#3B5BA9; --pri-lo:#8792A6; --pc0:#3B5BA9;--pc1:#3C8D93;--pc2:#B48EAD;--pc3:#5E8C61;--pc4:#C68A2B;--pc5:#BF616A;--pc6:#5E81AC;--pc7:#88C0D0;
  --logo1:#2E3440; --logo2:#5E81AC; --oninv:#EEF1F6; --sh1:0 6px 18px rgba(30,30,40,.07); --sh2:0 24px 60px rgba(30,30,40,.13); --sh3:0 10px 26px rgba(30,30,40,.10); --ovlc:rgba(30,30,40,.22);
  --app-bg:#EEF1F6; --hero-bg:linear-gradient(135deg,#F5F8FC 0%,#E4EBF5 55%,#DCE6F2 100%); --hero-glow:radial-gradient(circle at 78% 22%,rgba(94,129,172,.18),transparent 34%),radial-gradient(circle at 24% 76%,rgba(136,192,208,.14),transparent 40%); color-scheme:light;
}
.theme-preview[data-theme-preview="nord"]{--preview-bg:linear-gradient(135deg,#F5F8FC,#DCE6F2);--preview-side:#E8EDF4;--preview-card:#C9D7EA}
:root[data-theme="nord"] .hero-banner::before{background:linear-gradient(135deg,rgba(255,255,255,.5),transparent 48%,rgba(0,0,0,.03))!important}:root[data-theme="nord"] .quote-card::before{background:linear-gradient(180deg,rgba(255,255,255,.18),rgba(0,0,0,.03))!important}
:root[data-theme="forest"]{
  --bg:#0B1410; --panel:#111D17; --panel2:#17271F; --panel3:#1C3026; --side:#0D1813; --line:rgba(167,211,160,.10); --line2:rgba(167,211,160,.19); --photowash:none;
  --txt:#E7F0E8; --mut:#A3B8A7; --dim:#6A8270; --acc:#7FB685; --acc2:#B5D99C; --accbg:rgba(127,182,133,.15);
  --red:#E58C7A; --redbg:rgba(229,140,122,.14); --amber:#E2C275; --amberbg:rgba(226,194,117,.14); --green:#7FB685; --greenbg:rgba(127,182,133,.14);
  --teal:#8CC7B5; --tealbg:rgba(140,199,181,.14); --pink:#D8A0C0;
  --st-todo:#D8A0C0; --st-wip:#7FB685; --st-rev:#E2C275; --st-done:#7FB685; --pri-hi:#E58C7A; --pri-no:#7FB685; --pri-lo:#6A8270; --pc0:#7FB685;--pc1:#8CC7B5;--pc2:#D8A0C0;--pc3:#E2C275;--pc4:#E58C7A;--pc5:#B5D99C;--pc6:#9FB7E0;--pc7:#C9A27E;
  --logo1:#2F5D3A; --logo2:#7FB685; --oninv:#0B1410; --sh1:0 8px 20px rgba(0,0,0,.30); --sh2:0 25px 70px rgba(0,0,0,.50); --sh3:0 12px 32px rgba(0,0,0,.40); --ovlc:rgba(0,0,0,.62);
  --app-bg:#0B1410; --hero-bg:linear-gradient(135deg,#15281D 0%,#0F1F17 55%,#1C2A1A 100%); --hero-glow:radial-gradient(circle at 78% 22%,rgba(181,217,156,.16),transparent 34%),radial-gradient(circle at 24% 76%,rgba(140,199,181,.10),transparent 40%); color-scheme:dark;
}
.theme-preview[data-theme-preview="forest"]{--preview-bg:linear-gradient(135deg,#15281D,#0B1410);--preview-side:#0D1813;--preview-card:rgba(127,182,133,.32)}
body{-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale;text-rendering:optimizeLegibility}
.show-kpi b,.kpi b{font-variant-numeric:tabular-nums}
.theme-previews{grid-template-columns:repeat(auto-fill,minmax(118px,1fr))!important;gap:10px!important}
.theme-preview .lab{height:auto!important;padding:8px 10px 9px!important}.theme-preview .lab .demo-note{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.theme-preview{height:auto!important;transition:transform .25s cubic-bezier(.2,.75,.2,1),box-shadow .25s ease,border-color .2s ease}
.theme-preview .theme-art{height:74px!important}
.theme-preview:hover{transform:translateY(-3px);box-shadow:var(--sh3)}
::view-transition-old(root),::view-transition-new(root){animation-duration:.5s;animation-timing-function:cubic-bezier(.2,.75,.2,1)}
@keyframes vaRise{from{opacity:0;transform:translate3d(0,14px,0) scale(.985)}to{opacity:1;transform:none}}
@keyframes vaGrow{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@keyframes vaDrift{0%{transform:translate3d(-6%,-4%,0) scale(1)}100%{transform:translate3d(6%,5%,0) scale(1.08)}}
@keyframes vaToast{from{opacity:0;transform:translateX(-50%) translateY(14px) scale(.97)}to{opacity:1;transform:translateX(-50%) translateY(0) scale(1)}}
@keyframes vaShine{from{background-position:-200% 0}to{background-position:200% 0}}
@media (prefers-reduced-motion:no-preference){
  #view.va-stagger :is(.kpi-grid,.dashboard-stack,.right-rail,.theme-strip,.cols,.grid)>*{animation:vaRise .5s cubic-bezier(.2,.75,.2,1) both}
  #view.va-stagger :is(.kpi-grid,.dashboard-stack,.right-rail,.theme-strip,.cols,.grid)>*:nth-child(2){animation-delay:.04s}
  #view.va-stagger :is(.kpi-grid,.dashboard-stack,.right-rail,.theme-strip,.cols,.grid)>*:nth-child(3){animation-delay:.08s}
  #view.va-stagger :is(.kpi-grid,.dashboard-stack,.right-rail,.theme-strip,.cols,.grid)>*:nth-child(4){animation-delay:.12s}
  #view.va-stagger :is(.kpi-grid,.dashboard-stack,.right-rail,.theme-strip,.cols,.grid)>*:nth-child(5){animation-delay:.16s}
  #view.va-stagger :is(.kpi-grid,.dashboard-stack,.right-rail,.theme-strip,.cols,.grid)>*:nth-child(6){animation-delay:.2s}
  #view.va-stagger :is(.kpi-grid,.dashboard-stack,.right-rail,.theme-strip,.cols,.grid)>*:nth-child(n+7){animation-delay:.24s}
  #view.va-stagger .pbar i{transform-origin:left center;animation:vaGrow 1.1s cubic-bezier(.2,.75,.2,1) both}
  .hero-banner::after{content:'';position:absolute;inset:-35%;z-index:0;pointer-events:none;
    background:radial-gradient(circle at 35% 40%,color-mix(in srgb,var(--acc2) 16%,transparent),transparent 38%);animation:vaDrift 16s ease-in-out infinite alternate}
  .btn:active,.nav:active,.topicon:active,.theme-mini:active,.filter-pills button:active{transform:scale(.97)}
  .nav{transition:background-color .2s ease,color .2s ease,transform .15s ease}
  .nav:hover{transform:translateX(2px)}
  #toast.show{animation:vaToast .32s cubic-bezier(.2,.75,.2,1)}
}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation-duration:.01ms!important;animation-iteration-count:1!important;transition-duration:.01ms!important}}

.theme-preview .lab{height:46px;display:flex;flex-direction:column;justify-content:center;padding:7px 10px}
#board{overflow-x:auto;overflow-y:visible;padding-bottom:8px;scroll-snap-type:x proximity;overscroll-behavior-inline:contain}
.col{scroll-snap-align:start}
@media (max-width:1280px){
  .kpi-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .dashboard-grid{grid-template-columns:1fr}
  .theme-strip{grid-template-columns:1fr 1fr}
  .theme-strip>.tstrip-card:first-child{grid-column:1/-1!important}
}
@media (max-width:980px){
  #app{display:flex;flex-direction:column;height:100dvh}
  #side{width:100%;height:auto;max-height:none;min-height:58px;flex:0 0 auto;position:relative;top:auto;flex-direction:row;align-items:center;overflow-x:auto;overflow-y:hidden;padding:8px 10px;scrollbar-width:none;box-shadow:0 1px 0 var(--line)!important}
  #side::-webkit-scrollbar{display:none}
  #logo{margin:0;padding:0 12px 0 2px;position:sticky;left:0;z-index:3;background:var(--side)}
  #logo span{display:none}.nav{width:auto;min-width:max-content;padding:9px 11px}.nav svg{width:15px;height:15px}
  #side .grow{display:none}
  #sync,#theme,#icloudsync,#icloudcfg,#drivebk,#notifbtn{min-width:42px;width:auto;padding:9px 10px;justify-content:center}
  #sync span,#theme span,#icloudsync span,#drivebk span,#notifbtn span{display:none!important}
  #main{height:auto;flex:1;min-height:0}
  #top{height:62px;min-height:62px;flex-basis:62px;padding:0 12px}
  #vtitle{display:none}#search{flex:1;width:auto;max-width:none;min-width:0}.topicon{display:none}#langbtn{display:grid!important}#profilepill{width:34px;height:34px}#newbtn{padding:9px 12px}
  #view{padding:14px 12px 26px}
  .hero-banner{min-height:180px;padding:20px}.hero-date{display:none}
  .dashboard-stack{grid-template-columns:1fr}
}
@media (max-width:680px){
  .kpi-grid{grid-template-columns:1fr 1fr;gap:10px}.show-kpi{padding:13px}.show-kpi .ico{width:36px;height:36px}.show-kpi b{font-size:15px}
  .theme-strip{grid-template-columns:1fr}.theme-strip>.tstrip-card:first-child{grid-column:auto!important}
  .theme-previews{grid-template-columns:1fr}.theme-preview{height:126px}.theme-preview .theme-art{height:80px}
  .hero-banner{border-radius:18px}.show-card,.tstrip-card{border-radius:16px}
}
@media (prefers-reduced-motion:reduce){
  html,#view{scroll-behavior:auto}.card,.panel,.kpi,.col,.task,.show-card,.show-kpi,.tstrip-card,.hero-banner,.nav,.btn,input,select,textarea{transition:none!important}#view.viewenter{animation:none!important}
}


#focusbtn,#healthbtn{margin:0;padding:10px 12px;border-radius:12px;background:var(--panel2);border:1px solid var(--line);color:var(--mut);display:flex;align-items:center;gap:9px;justify-content:flex-start;font-size:12.5px}
#focusbtn:hover,#healthbtn:hover{color:var(--txt);background:var(--panel3);border-color:var(--line2)}
.analytics-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin-bottom:16px}
.metric-card{background:var(--panel);border:1px solid var(--line);border-radius:18px;padding:16px;min-width:0}
.metric-card .big{font-size:25px;font-weight:760;letter-spacing:-.03em}.metric-card .sub{font-size:11px;color:var(--mut);margin-top:4px}
.analytics-layout{display:grid;grid-template-columns:minmax(0,1.65fr) minmax(280px,.75fr);gap:16px;align-items:start}
.chart-card{background:var(--panel);border:1px solid var(--line);border-radius:20px;padding:18px;overflow:hidden;min-width:0}
.chart-head{display:flex;align-items:center;gap:12px;justify-content:space-between;margin-bottom:12px;flex-wrap:wrap}.chart-head h3{font-size:14px}
.chart-legend{display:flex;gap:12px;flex-wrap:wrap;font-size:11px;color:var(--mut)}.legend-dot{width:8px;height:8px;border-radius:50%;display:inline-block;margin-right:5px}
.month-chart{width:100%;height:auto;min-height:260px;display:block;overflow:visible}.month-chart text{font-family:inherit}
.insight-list{display:grid;gap:10px}.insight{padding:12px;border-radius:14px;background:var(--panel2);border:1px solid var(--line)}.insight b{display:block;font-size:12px}.insight span{display:block;color:var(--mut);font-size:11px;margin-top:3px;line-height:1.45}
.matrix{display:grid;grid-template-columns:1fr 1fr;gap:14px}.matrix-q{background:var(--panel);border:1px solid var(--line);border-radius:20px;padding:16px;min-height:260px}.matrix-q h3{font-size:13px;margin-bottom:4px}.matrix-q .qhelp{font-size:11px;color:var(--mut);margin-bottom:12px}.matrix-task{padding:10px;border-radius:12px;background:var(--panel2);border:1px solid var(--line);margin-bottom:8px;cursor:pointer;transition:transform .15s ease,border-color .15s ease}.matrix-task:hover{transform:translateY(-1px);border-color:var(--line2)}
.focus-overlay{position:fixed;inset:0;z-index:1500;background:color-mix(in srgb,var(--app-bg) 96%, transparent);display:none;align-items:center;justify-content:center;padding:24px}.focus-overlay.show{display:flex}.focus-panel{width:min(680px,96vw);border-radius:28px;background:var(--panel);border:1px solid var(--line);box-shadow:var(--sh2);padding:28px;text-align:center}.focus-ring{width:210px;height:210px;margin:22px auto;border-radius:50%;display:grid;place-items:center;background:conic-gradient(var(--acc) var(--focus-pct,0%),var(--panel2) 0);position:relative}.focus-ring::after{content:'';position:absolute;inset:12px;border-radius:50%;background:var(--panel)}.focus-time{font-size:44px;font-weight:780;letter-spacing:-.04em;position:relative;z-index:2}.focus-task{font-size:15px;font-weight:650;margin-top:5px}.focus-sub{font-size:12px;color:var(--mut);margin-top:4px}.focus-actions{display:flex;justify-content:center;gap:10px;flex-wrap:wrap;margin-top:18px}
.cmd-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}.cmd-action{padding:13px 14px;border-radius:14px;background:var(--panel2);border:1px solid var(--line);text-align:left;cursor:pointer}.cmd-action:hover{border-color:var(--line2);background:var(--panel3)}.cmd-action b{display:block;font-size:12px}.cmd-action span{display:block;font-size:10.5px;color:var(--mut);margin-top:3px}
.health-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:12px 0}.health-cell{padding:12px;border-radius:13px;background:var(--panel2);border:1px solid var(--line)}.health-cell b{font-size:18px;display:block}.health-cell span{font-size:10.5px;color:var(--mut)}
.planner-bar{height:10px;border-radius:999px;background:var(--panel3);overflow:hidden}.planner-bar i{height:100%;display:block;border-radius:inherit;background:linear-gradient(90deg,var(--acc),var(--acc2));transition:width .25s ease}
body.zen-shell #side,body.zen-shell #top{display:none!important}body.zen-shell #app{grid-template-columns:1fr!important}body.zen-shell #main{height:100dvh!important}body.zen-shell #view{padding-top:28px!important}
@media(max-width:1100px){.analytics-grid{grid-template-columns:repeat(2,1fr)}.analytics-layout{grid-template-columns:1fr}.matrix{grid-template-columns:1fr}}
@media(max-width:680px){.analytics-grid{grid-template-columns:1fr 1fr}.health-grid{grid-template-columns:1fr 1fr}.cmd-grid{grid-template-columns:1fr}.focus-ring{width:175px;height:175px}.focus-time{font-size:36px}}


#palovl{position:fixed;inset:0;z-index:300;display:none;align-items:flex-start;justify-content:center;padding-top:11vh;background:var(--ovlc);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px)}
#palovl.show{display:flex}
.pal-box{width:660px;max-width:94vw;background:var(--panel);border:1px solid var(--line2);border-radius:18px;box-shadow:var(--sh2);overflow:hidden;animation:v6pop .14s ease-out}
@keyframes v6pop{from{transform:translateY(-6px) scale(.985);opacity:0}to{transform:none;opacity:1}}
#palin{width:100%;border:0!important;border-bottom:1px solid var(--line)!important;border-radius:0!important;background:transparent!important;font-size:16px;padding:16px 18px;box-shadow:none!important}
#palres{max-height:56vh;overflow:auto;padding:6px}
.pal-head{font-size:10px;letter-spacing:.12em;text-transform:uppercase;color:var(--dim);padding:10px 12px 4px;font-weight:700}
.pal-row{display:flex;align-items:center;gap:10px;padding:9px 12px;border-radius:10px;cursor:pointer}
.pal-row.sel{background:var(--accbg)}
.pal-row kbd,.pal-foot kbd,.v6-keys kbd{font-size:10.5px;background:var(--panel3);border:1px solid var(--line);border-radius:5px;padding:1px 6px;color:var(--mut);font-family:inherit}
.pal-row kbd{margin-left:auto}
.pal-ty{flex:none;width:58px;font-size:9.5px;text-transform:uppercase;letter-spacing:.08em;color:var(--dim);font-weight:700}
.pal-main{flex:1;min-width:0;font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pal-main small{display:block;font-size:11px;color:var(--mut);overflow:hidden;text-overflow:ellipsis}
.pal-main mark{background:none;color:var(--acc2);font-weight:700}
.pal-capture{margin:6px;padding:12px;border-radius:12px;background:var(--accbg);border:1px dashed var(--line2)}
.pal-tip{padding:6px 12px 10px;font-size:12px;color:var(--mut);line-height:1.6}
.pal-foot{display:flex;gap:14px;flex-wrap:wrap;padding:9px 14px;border-top:1px solid var(--line);font-size:11px;color:var(--dim)}
.v6-keys{display:grid;grid-template-columns:1fr 1fr;gap:8px 18px;margin-top:12px}
.v6-keys div{display:flex;gap:10px;align-items:center;font-size:12.5px}.v6-keys kbd{min-width:74px;text-align:center}
.v6-irow{display:flex;gap:12px;align-items:flex-start;padding:12px 8px;border-top:1px solid var(--line)}.v6-irow:first-child{border-top:0}
.v6-acts{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}.v6-acts.col{flex-direction:column;flex-wrap:nowrap}
.v6-acts .btn{padding:5px 10px;font-size:11.5px;white-space:nowrap}
.v6-plan{display:grid;grid-template-columns:290px 1fr;gap:14px;align-items:start}
.v6-pool{position:sticky;top:0;max-height:calc(100vh - 150px);overflow:auto}
.v6-chipcard{position:relative;padding:9px 11px 9px 14px;border-radius:11px;background:var(--panel2);border:1px solid var(--line);margin-bottom:7px;cursor:grab}
.v6-chipcard:hover{border-color:var(--line2)}.v6-chipcard.dragging,.v6-blk.dragging{opacity:.45}
.v6-pri{position:absolute;left:5px;top:10px;bottom:10px;width:3px;border-radius:3px}
.v6-unsched{margin-top:10px;padding:12px;border:1.5px dashed var(--line2);border-radius:11px;text-align:center;font-size:11.5px;color:var(--dim)}
.v6-unsched.drop,.v6-lane.drop{background:var(--accbg);border-color:var(--acc)}
.v6-grid{position:relative;display:grid;grid-template-columns:56px 1fr}
.v6-hours{position:relative}.v6-hours div{position:absolute;right:8px;transform:translateY(-6px);font-size:10.5px;color:var(--dim)}
.v6-lane{position:relative;border-left:1px solid var(--line);border-radius:0 8px 8px 0}
.v6-hline{position:absolute;left:0;right:0;border-top:1px solid var(--line);opacity:.7}
.v6-now{position:absolute;left:-4px;right:0;border-top:2px solid var(--red);z-index:3}.v6-now::before{content:'';position:absolute;left:-4px;top:-5px;width:8px;height:8px;border-radius:50%;background:var(--red)}
.v6-blk{position:absolute;border:1px solid;border-radius:10px;padding:4px 9px;font-size:11.5px;overflow:hidden;cursor:pointer;z-index:2;line-height:1.35;box-shadow:var(--sh1)}
.v6-blk b{font-weight:700;opacity:.85;margin-right:4px}.v6-blk.done{opacity:.5;text-decoration:line-through}
.v6-blk[draggable]{cursor:grab}
.v6-blk-acts{position:absolute;right:4px;top:3px;display:none;gap:2px}.v6-blk:hover .v6-blk-acts{display:flex}
.v6-blk-acts button{width:20px;height:20px;border-radius:6px;background:var(--panel);color:var(--txt);font-size:12px;line-height:1;border:1px solid var(--line)}
.v6-tl{position:relative;overflow-x:auto;padding:14px 16px 18px}
.v6-tlrow{display:grid;grid-template-columns:230px 1fr;gap:12px;align-items:center;min-height:56px;position:relative;z-index:1}
.v6-tlhead{min-height:26px}
.v6-tlname{display:flex;gap:9px;align-items:center;cursor:pointer;min-width:0}.v6-tlname .dot{width:10px;height:10px;border-radius:50%;flex:none}
.v6-tltrack{position:relative;height:40px;min-width:520px}
.v6-tlhead .v6-tltrack{height:22px}
.v6-tlmonth{position:absolute;top:2px;font-size:10.5px;color:var(--dim);transform:translateX(-50%)}
.v6-tltoday{position:absolute;top:0;font-size:10px;color:var(--red);transform:translateX(-50%)}
.v6-tlbar{position:absolute;top:9px;height:22px;border:1.5px solid;border-radius:8px;overflow:hidden;cursor:pointer}
.v6-tlbar i{display:block;height:100%}
.v6-tldot{position:absolute;top:16px;width:9px;height:9px;border-radius:50%;transform:translateX(-50%);border:2px solid var(--panel);cursor:pointer;z-index:2}
.v6-tlms{position:absolute;top:13px;width:13px;height:13px;transform:translateX(-50%) rotate(45deg);border:2px solid var(--panel);cursor:pointer;z-index:2;border-radius:2px}
.v6-tlms.done{opacity:.45}
.v6-tlmslab{position:absolute;top:31px;font-size:9.5px;color:var(--mut);transform:translateX(-50%);white-space:nowrap;pointer-events:none}
.v6-tlgrid{position:absolute;left:258px;right:16px;top:14px;bottom:18px;pointer-events:none}
.v6-tlgrid i{position:absolute;top:0;bottom:0;border-left:1px dashed var(--line)}.v6-tlgrid i.today{border-left:2px solid var(--red);opacity:.7}
.v6-strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:14px 0 4px}
.v6-tile{display:flex;gap:12px;align-items:center;text-align:left;padding:14px;border:1px solid var(--line);border-radius:18px;background:color-mix(in srgb,var(--panel) 94%,transparent);box-shadow:var(--sh1);cursor:pointer;color:var(--txt)}
.v6-tile:hover{border-color:var(--line2);transform:translateY(-2px)}
.v6-ic{width:38px;height:38px;border-radius:12px;display:grid;place-items:center;background:var(--accbg);font-size:17px;flex:none}
.v6-tile b{display:block;font-size:20px;line-height:1.1}.v6-tile small{display:block;font-size:11.5px;color:var(--mut)}.v6-tile em{display:block;font-style:normal;font-size:10.5px;color:var(--acc2)}
.v6-next{padding:14px;border:1px solid var(--line2);border-radius:18px;background:linear-gradient(135deg,var(--accbg),color-mix(in srgb,var(--panel) 90%,transparent));box-shadow:var(--sh1)}
.v6-next-t{font-weight:700;font-size:13.5px;margin-top:3px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media(max-width:1100px){.v6-strip{grid-template-columns:repeat(2,minmax(0,1fr))}.v6-res,.v6-rev{grid-template-columns:1fr}}
@media(max-width:760px){.v6-plan{grid-template-columns:1fr}.v6-pool{position:static;max-height:none}.v6-tlrow{grid-template-columns:130px 1fr}.v6-tlgrid{left:158px}.v6-keys{grid-template-columns:1fr}.v6-acts.col{flex-direction:row;flex-wrap:wrap}.v6-paper{flex-wrap:wrap}}

.v6-next{grid-column:span 2}

:root[data-theme="printemps"]{
  --bg:#fdeef3; --panel:rgba(255,255,255,.86); --panel2:color-mix(in srgb,#a02c5a 9%,rgba(255,255,255,.86)); --panel3:color-mix(in srgb,#a02c5a 5%,rgba(255,255,255,.86)); --side:rgba(255,255,255,.86); --line:rgba(43,36,51,.14); --line2:color-mix(in srgb,#2b2433 26%,transparent); --photowash:none;
  --txt:#2b2433; --mut:#5a4f66; --dim:color-mix(in srgb,#5a4f66 70%,#fdeef3); --acc:#a02c5a; --acc2:#d46a8f; --accbg:color-mix(in srgb,#a02c5a 14%,transparent);
  --red:#c0392b; --redbg:rgba(192,57,43,.14); --amber:#c0841a; --amberbg:rgba(192,132,26,.14); --green:#3f8a5a; --greenbg:rgba(63,138,90,.14);
  --teal:#3f7fb0; --tealbg:rgba(63,127,176,.14); --pink:#a02c5a;
  --st-todo:#a02c5a; --st-wip:#a02c5a; --st-rev:#c0841a; --st-done:#3f8a5a; --pri-hi:#c0392b; --pri-no:#a02c5a; --pri-lo:#5a4f66; --pc0:#a02c5a;--pc1:#3f7fb0;--pc2:#c0841a;--pc3:#3f8a5a;--pc4:#8e5ba6;--pc5:#d46a8f;--pc6:#2f8f8a;--pc7:#a0561f;
  --logo1:#a02c5a; --logo2:#d46a8f; --oninv:#ffffff; --sh1:0 6px 18px rgba(30,30,40,.10); --sh2:0 10px 40px rgba(30,30,40,.10); --sh3:0 10px 26px rgba(30,30,40,.10); --ovlc:rgba(30,30,40,.22);
  --app-bg:#fdeef3; --season-bg:linear-gradient(160deg,#fdeef3,#eaf6e4); --amb1:rgba(244,166,192,.55); --amb2:rgba(170,214,160,.55);
  --hero-bg:linear-gradient(135deg,color-mix(in srgb,rgba(255,255,255,.86) 92%,#a02c5a),rgba(255,255,255,.86)); --hero-glow:radial-gradient(circle at 78% 22%,rgba(244,166,192,.55),transparent 40%),radial-gradient(circle at 26% 74%,rgba(170,214,160,.55),transparent 44%); color-scheme:light;
}
.theme-preview[data-theme-preview="printemps"]{--preview-bg:linear-gradient(160deg,#fdeef3,#eaf6e4);--preview-side:rgba(255,255,255,.86);--preview-card:color-mix(in srgb,#a02c5a 30%,transparent)}
:root[data-theme="ete"]{
  --bg:#fff6d9; --panel:rgba(255,252,240,.88); --panel2:color-mix(in srgb,#8a4b00 9%,rgba(255,252,240,.88)); --panel3:color-mix(in srgb,#8a4b00 5%,rgba(255,252,240,.88)); --side:rgba(255,252,240,.88); --line:rgba(42,36,18,.16); --line2:color-mix(in srgb,#2a2412 26%,transparent); --photowash:none;
  --txt:#2a2412; --mut:#5c4f2a; --dim:color-mix(in srgb,#5c4f2a 70%,#fff6d9); --acc:#8a4b00; --acc2:#c47a12; --accbg:color-mix(in srgb,#8a4b00 14%,transparent);
  --red:#c0392b; --redbg:rgba(192,57,43,.14); --amber:#c0841a; --amberbg:rgba(192,132,26,.14); --green:#3f8a5a; --greenbg:rgba(63,138,90,.14);
  --teal:#3f7fb0; --tealbg:rgba(63,127,176,.14); --pink:#8a4b00;
  --st-todo:#8a4b00; --st-wip:#8a4b00; --st-rev:#c0841a; --st-done:#3f8a5a; --pri-hi:#c0392b; --pri-no:#8a4b00; --pri-lo:#5c4f2a; --pc0:#8a4b00;--pc1:#3f7fb0;--pc2:#c0841a;--pc3:#3f8a5a;--pc4:#8e5ba6;--pc5:#c47a12;--pc6:#2f8f8a;--pc7:#a0561f;
  --logo1:#8a4b00; --logo2:#c47a12; --oninv:#ffffff; --sh1:0 6px 18px rgba(30,30,40,.10); --sh2:0 10px 40px rgba(30,30,40,.10); --sh3:0 10px 26px rgba(30,30,40,.10); --ovlc:rgba(30,30,40,.22);
  --app-bg:#fff6d9; --season-bg:linear-gradient(160deg,#fff6d9,#ffe6b8); --amb1:rgba(255,206,92,.55); --amb2:rgba(255,160,90,.40);
  --hero-bg:linear-gradient(135deg,color-mix(in srgb,rgba(255,252,240,.88) 92%,#8a4b00),rgba(255,252,240,.88)); --hero-glow:radial-gradient(circle at 78% 22%,rgba(255,206,92,.55),transparent 40%),radial-gradient(circle at 26% 74%,rgba(255,160,90,.40),transparent 44%); color-scheme:light;
}
.theme-preview[data-theme-preview="ete"]{--preview-bg:linear-gradient(160deg,#fff6d9,#ffe6b8);--preview-side:rgba(255,252,240,.88);--preview-card:color-mix(in srgb,#8a4b00 30%,transparent)}
:root[data-theme="automne"]{
  --bg:#fbe9d6; --panel:rgba(255,248,238,.88); --panel2:color-mix(in srgb,#8f3410 9%,rgba(255,248,238,.88)); --panel3:color-mix(in srgb,#8f3410 5%,rgba(255,248,238,.88)); --side:rgba(255,248,238,.88); --line:rgba(51,32,15,.16); --line2:color-mix(in srgb,#33200f 26%,transparent); --photowash:none;
  --txt:#33200f; --mut:#644a30; --dim:color-mix(in srgb,#644a30 70%,#fbe9d6); --acc:#8f3410; --acc2:#c8501e; --accbg:color-mix(in srgb,#8f3410 14%,transparent);
  --red:#c0392b; --redbg:rgba(192,57,43,.14); --amber:#c0841a; --amberbg:rgba(192,132,26,.14); --green:#3f8a5a; --greenbg:rgba(63,138,90,.14);
  --teal:#3f7fb0; --tealbg:rgba(63,127,176,.14); --pink:#8f3410;
  --st-todo:#8f3410; --st-wip:#8f3410; --st-rev:#c0841a; --st-done:#3f8a5a; --pri-hi:#c0392b; --pri-no:#8f3410; --pri-lo:#644a30; --pc0:#8f3410;--pc1:#3f7fb0;--pc2:#c0841a;--pc3:#3f8a5a;--pc4:#8e5ba6;--pc5:#c8501e;--pc6:#2f8f8a;--pc7:#a0561f;
  --logo1:#8f3410; --logo2:#c8501e; --oninv:#ffffff; --sh1:0 6px 18px rgba(30,30,40,.10); --sh2:0 10px 40px rgba(30,30,40,.10); --sh3:0 10px 26px rgba(30,30,40,.10); --ovlc:rgba(30,30,40,.22);
  --app-bg:#fbe9d6; --season-bg:linear-gradient(160deg,#fbe9d6,#f1cfa8); --amb1:rgba(214,110,40,.40); --amb2:rgba(168,70,30,.32);
  --hero-bg:linear-gradient(135deg,color-mix(in srgb,rgba(255,248,238,.88) 92%,#8f3410),rgba(255,248,238,.88)); --hero-glow:radial-gradient(circle at 78% 22%,rgba(214,110,40,.40),transparent 40%),radial-gradient(circle at 26% 74%,rgba(168,70,30,.32),transparent 44%); color-scheme:light;
}
.theme-preview[data-theme-preview="automne"]{--preview-bg:linear-gradient(160deg,#fbe9d6,#f1cfa8);--preview-side:rgba(255,248,238,.88);--preview-card:color-mix(in srgb,#8f3410 30%,transparent)}
:root[data-theme="hiver"]{
  --bg:#0e1a2c; --panel:rgba(12,22,38,.80); --panel2:color-mix(in srgb,#8fc2ff 9%,rgba(12,22,38,.80)); --panel3:color-mix(in srgb,#8fc2ff 5%,rgba(12,22,38,.80)); --side:rgba(12,22,38,.80); --line:rgba(233,241,251,.20); --line2:color-mix(in srgb,#e9f1fb 26%,transparent); --photowash:none;
  --txt:#e9f1fb; --mut:#b3c4da; --dim:color-mix(in srgb,#b3c4da 70%,#0e1a2c); --acc:#8fc2ff; --acc2:#b9d8ff; --accbg:color-mix(in srgb,#8fc2ff 14%,transparent);
  --red:#c0392b; --redbg:rgba(192,57,43,.14); --amber:#c0841a; --amberbg:rgba(192,132,26,.14); --green:#3f8a5a; --greenbg:rgba(63,138,90,.14);
  --teal:#3f7fb0; --tealbg:rgba(63,127,176,.14); --pink:#8fc2ff;
  --st-todo:#8fc2ff; --st-wip:#8fc2ff; --st-rev:#c0841a; --st-done:#3f8a5a; --pri-hi:#c0392b; --pri-no:#8fc2ff; --pri-lo:#b3c4da; --pc0:#8fc2ff;--pc1:#3f7fb0;--pc2:#c0841a;--pc3:#3f8a5a;--pc4:#8e5ba6;--pc5:#b9d8ff;--pc6:#2f8f8a;--pc7:#a0561f;
  --logo1:#8fc2ff; --logo2:#b9d8ff; --oninv:#0e1a2c; --sh1:0 6px 18px rgba(0,0,0,.35); --sh2:0 10px 40px rgba(0,0,0,.35); --sh3:0 10px 26px rgba(0,0,0,.35); --ovlc:rgba(0,0,0,.45);
  --app-bg:#0e1a2c; --season-bg:linear-gradient(160deg,#0e1a2c,#1c3350); --amb1:rgba(90,140,210,.35); --amb2:rgba(130,110,200,.25);
  --hero-bg:linear-gradient(135deg,color-mix(in srgb,rgba(12,22,38,.80) 92%,#8fc2ff),rgba(12,22,38,.80)); --hero-glow:radial-gradient(circle at 78% 22%,rgba(90,140,210,.35),transparent 40%),radial-gradient(circle at 26% 74%,rgba(130,110,200,.25),transparent 44%); color-scheme:dark;
}
.theme-preview[data-theme-preview="hiver"]{--preview-bg:linear-gradient(160deg,#0e1a2c,#1c3350);--preview-side:rgba(12,22,38,.80);--preview-card:color-mix(in srgb,#8fc2ff 30%,transparent)}
html.season-on{background:var(--season-bg)!important;transition:background 1.2s ease}
html.season-on body,html.season-on #app,html.season-on #view{background:transparent!important}
html.season-on #app{position:relative;z-index:1}
html.season-on .panel,html.season-on .card,html.season-on .kpi,html.season-on #side,html.season-on #top{backdrop-filter:blur(6px)!important;-webkit-backdrop-filter:blur(6px)!important}
#seasonAura,#seasonFx{position:fixed;inset:0;pointer-events:none;z-index:0;display:none}
#seasonFx{z-index:40}
html.season-on #seasonAura,html.season-on #seasonFx{display:block}
#seasonAura{overflow:hidden}
#seasonAura i{position:absolute;width:70vmax;height:70vmax;border-radius:50%;will-change:transform}
#seasonAura i:nth-child(1){background:radial-gradient(circle,var(--amb1),transparent 65%);top:-25vmax;left:-20vmax;animation:seasonDrift1 48s ease-in-out infinite alternate}
#seasonAura i:nth-child(2){background:radial-gradient(circle,var(--amb2),transparent 65%);bottom:-30vmax;right:-25vmax;animation:seasonDrift2 62s ease-in-out infinite alternate}
@keyframes seasonDrift1{to{transform:translate3d(28vw,18vh,0) scale(1.15)}}
@keyframes seasonDrift2{to{transform:translate3d(-26vw,-16vh,0) scale(1.1)}}
html.season-on body{font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif!important;line-height:1.6;transition:color .8s ease}
html.season-on .panel,html.season-on .card,html.season-on .kpi{border:1px solid var(--line)!important;border-radius:20px!important;box-shadow:0 10px 40px rgba(0,0,0,.10)!important;transition:background .8s ease,border-color .8s ease}

:root[data-theme="terracotta"]{
  --bg:#F5F4ED; --panel:#FFFFFF; --panel2:#F0EEE6; --panel3:#FAF9F5; --side:#EEECE2; --line:#E5E2D6; --line2:#D6D1C1; --photowash:none;
  --txt:#1F1E1D; --mut:#5E5D59; --dim:#97948A; --acc:#C96442; --acc2:#D97757; --accbg:#F7E7DE;
  --red:#B53333; --redbg:rgba(181,51,51,.12); --amber:#B7791F; --amberbg:rgba(183,121,31,.13); --green:#4F7A52; --greenbg:rgba(79,122,82,.13);
  --teal:#3E6E78; --tealbg:rgba(62,110,120,.13); --pink:#A6496B;
  --st-todo:#A6496B; --st-wip:#D97757; --st-rev:#B7791F; --st-done:#4F7A52; --pri-hi:#B53333; --pri-no:#C96442; --pri-lo:#97948A; --pc0:#D97757;--pc1:#3E6E78;--pc2:#A6496B;--pc3:#4F7A52;--pc4:#B7791F;--pc5:#7A5FA6;--pc6:#3E6B8A;--pc7:#8C5A3C;
  --logo1:#1F1E1D; --logo2:#D97757; --oninv:#FAF9F5; --sh1:0 6px 18px rgba(60,40,20,.06); --sh2:0 24px 60px rgba(60,40,20,.12); --sh3:0 12px 30px rgba(60,40,20,.10); --ovlc:rgba(31,30,29,.28);
  --app-bg:#F5F4ED; --hero-bg:linear-gradient(135deg,#FFFFFF 0%,#FBF3EC 55%,#F4E2D6 100%); --hero-glow:radial-gradient(circle at 78% 22%,rgba(217,119,87,.22),transparent 36%),radial-gradient(circle at 24% 76%,rgba(201,100,66,.08),transparent 42%);
  --tc-a1:rgba(217,119,87,.20); --tc-a2:rgba(232,180,140,.22); --tc-a3:rgba(201,100,66,.10); color-scheme:light;
}
:root[data-theme="ember"]{
  --bg:#262624; --panel:#30302E; --panel2:#383835; --panel3:#3E3E3A; --side:#1F1E1D; --line:rgba(250,249,245,.08); --line2:rgba(250,249,245,.15); --photowash:none;
  --txt:#FAF9F5; --mut:#C2C0B6; --dim:#85837B; --acc:#D97757; --acc2:#E8916F; --accbg:rgba(217,119,87,.15);
  --red:#F08A80; --redbg:rgba(240,138,128,.14); --amber:#E7B75F; --amberbg:rgba(231,183,95,.14); --green:#8BC79A; --greenbg:rgba(139,199,154,.14);
  --teal:#7FB8C8; --tealbg:rgba(127,184,200,.14); --pink:#E59AB8;
  --st-todo:#E59AB8; --st-wip:#D97757; --st-rev:#E7B75F; --st-done:#8BC79A; --pri-hi:#F08A80; --pri-no:#D97757; --pri-lo:#85837B; --pc0:#D97757;--pc1:#7FB8C8;--pc2:#E59AB8;--pc3:#8BC79A;--pc4:#E7B75F;--pc5:#B4A6E8;--pc6:#9CC7E8;--pc7:#E8916F;
  --logo1:#3A3936; --logo2:#D97757; --oninv:#1F1E1D; --sh1:0 8px 20px rgba(0,0,0,.28); --sh2:0 25px 70px rgba(0,0,0,.48); --sh3:0 12px 32px rgba(0,0,0,.38); --ovlc:rgba(0,0,0,.6);
  --app-bg:#262624; --hero-bg:linear-gradient(135deg,#34332F 0%,#2B2A27 55%,#3A2C25 100%); --hero-glow:radial-gradient(circle at 78% 22%,rgba(217,119,87,.20),transparent 36%),radial-gradient(circle at 24% 76%,rgba(232,145,111,.07),transparent 42%);
  --tc-a1:rgba(217,119,87,.13); --tc-a2:rgba(232,145,111,.08); --tc-a3:rgba(160,80,50,.12); color-scheme:dark;
}
.theme-preview[data-theme-preview="terracotta"]{--preview-bg:linear-gradient(135deg,#FFFFFF,#F4E2D6);--preview-side:#EEECE2;--preview-card:#EDB89F}
.theme-preview[data-theme-preview="ember"]{--preview-bg:linear-gradient(135deg,#34332F,#262624);--preview-side:#1F1E1D;--preview-card:rgba(217,119,87,.45)}
:root[data-theme="terracotta"] .hero-banner::before{background:linear-gradient(135deg,rgba(255,255,255,.5),transparent 48%,rgba(0,0,0,.02))!important}
:is([data-theme="terracotta"],[data-theme="ember"]) #vtitle,:is([data-theme="terracotta"],[data-theme="ember"]) .hero-banner :is(h1,h2){font-family:ui-serif,"Iowan Old Style","Palatino Linotype",Georgia,serif;letter-spacing:-.01em;font-weight:600}
:is([data-theme="terracotta"],[data-theme="ember"]) .btn.pri{background:linear-gradient(110deg,var(--acc) 0%,var(--acc2) 45%,var(--acc) 100%);background-size:220% 100%;color:#fff;transition:background-position .6s cubic-bezier(.2,.75,.2,1),transform .15s ease,box-shadow .25s ease}
:is([data-theme="terracotta"],[data-theme="ember"]) .btn.pri:hover{background-position:100% 0;box-shadow:0 6px 18px color-mix(in srgb,var(--acc) 35%,transparent)}
:is([data-theme="terracotta"],[data-theme="ember"]) #app{position:relative;z-index:1;background:transparent!important}
#tcAura{position:fixed;inset:0;pointer-events:none;z-index:0;overflow:hidden;display:none;contain:strict}
:is([data-theme="terracotta"],[data-theme="ember"]) #tcAura{display:block}
#tcAura i{position:absolute;border-radius:50%;will-change:transform}
#tcAura i:nth-child(1){width:62vmax;height:62vmax;top:-22vmax;right:-18vmax;background:radial-gradient(circle,var(--tc-a1),transparent 64%)}
#tcAura i:nth-child(2){width:54vmax;height:54vmax;bottom:-24vmax;left:-14vmax;background:radial-gradient(circle,var(--tc-a2),transparent 64%)}
#tcAura i:nth-child(3){width:38vmax;height:38vmax;top:40%;left:42%;background:radial-gradient(circle,var(--tc-a3),transparent 66%)}
#tcBar{position:fixed;top:0;left:0;right:0;height:2px;z-index:9999;pointer-events:none;opacity:0;transition:opacity .25s ease;background:linear-gradient(90deg,transparent,var(--acc2),var(--acc),transparent);background-size:40% 100%;background-repeat:no-repeat}
#tcBar.on{opacity:1;animation:tcBar 1.1s cubic-bezier(.4,0,.2,1) infinite}
@keyframes tcBar{from{background-position:-40% 0}to{background-position:140% 0}}
@keyframes tcDrift1{to{transform:translate3d(-18vw,14vh,0) scale(1.12)}}
@keyframes tcDrift2{to{transform:translate3d(20vw,-12vh,0) scale(1.08)}}
@keyframes tcDrift3{0%{transform:translate3d(0,0,0) scale(1)}50%{transform:translate3d(-12vw,-10vh,0) scale(1.18)}100%{transform:translate3d(10vw,8vh,0) scale(.92)}}
@keyframes tcViewIn{from{opacity:0;transform:translate3d(0,12px,0) scale(.992)}to{opacity:1;transform:none}}
@keyframes tcRipple{to{transform:translate(-50%,-50%) scale(1);opacity:0}}
@keyframes tcReveal{from{clip-path:circle(0 at var(--vtx,50%) var(--vty,50%))}to{clip-path:circle(150vmax at var(--vtx,50%) var(--vty,50%))}}
@keyframes tcNavIn{from{transform:scaleY(0)}to{transform:scaleY(1)}}
@media (prefers-reduced-motion:no-preference){
  #tcAura i:nth-child(1){animation:tcDrift1 46s ease-in-out infinite alternate}
  #tcAura i:nth-child(2){animation:tcDrift2 58s ease-in-out infinite alternate}
  #tcAura i:nth-child(3){animation:tcDrift3 72s ease-in-out infinite alternate}
  :is([data-theme="terracotta"],[data-theme="ember"]) #view.viewenter{animation:tcViewIn .42s cubic-bezier(.2,.75,.2,1)}
  :is([data-theme="terracotta"],[data-theme="ember"]) :is(.card,.kpi,.panel){background-image:radial-gradient(380px circle at var(--mx,-600px) var(--my,-600px),color-mix(in srgb,var(--acc2) 9%,transparent),transparent 62%);transition:border-color .25s ease,box-shadow .3s ease,transform .3s cubic-bezier(.2,.75,.2,1)}
  :is([data-theme="terracotta"],[data-theme="ember"]) :is(.card,.panel):hover{border-color:color-mix(in srgb,var(--acc2) 34%,var(--line))}
  :is([data-theme="terracotta"],[data-theme="ember"]) .kpi:hover{transform:translateY(-3px);box-shadow:var(--sh3);border-color:color-mix(in srgb,var(--acc2) 40%,var(--line))}
  :is([data-theme="terracotta"],[data-theme="ember"]) .nav{position:relative}
  :is([data-theme="terracotta"],[data-theme="ember"]) .nav.on::before{content:'';position:absolute;left:0;top:18%;bottom:18%;width:3px;border-radius:3px;background:linear-gradient(180deg,var(--acc2),var(--acc));transform-origin:center;animation:tcNavIn .35s cubic-bezier(.2,.75,.2,1)}
  :is([data-theme="terracotta"],[data-theme="ember"]) .btn{position:relative;overflow:hidden}
  .tc-ripple{position:absolute;border-radius:50%;pointer-events:none;width:240px;height:240px;transform:translate(-50%,-50%) scale(0);background:radial-gradient(circle,rgba(255,255,255,.45),transparent 60%);animation:tcRipple .6s cubic-bezier(.2,.75,.2,1) forwards}
  ::view-transition-new(root){animation:tcReveal .7s cubic-bezier(.2,.75,.2,1)}
  ::view-transition-old(root){animation:none}
}
</style>
</head>
<body>
<div id="tcAura" aria-hidden="true"><i></i><i></i><i></i></div><div id="tcBar" aria-hidden="true"></div>
<div id="seasonAura" aria-hidden="true"><i></i><i></i></div><canvas id="seasonFx" aria-hidden="true"></canvas>
<div id="app">
  <div id="side">
    <div id="logo">
      <div class="mark"><svg viewBox="0 0 64 64" aria-hidden="true"><path fill="rgba(255,255,255,.95)" d="M8 45 22 20l8 13 6-8 20 20H8z"/><path fill="rgba(255,255,255,.72)" d="M13 45 26 24l6 10 4-5 15 16H13z"/></svg></div>
      <div><b>VanoAtlas</b></div>
    </div>
    <button class="nav" data-v="dash"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/></svg>Dashboard<span class="k">1</span></button>
    <button class="nav" data-v="board"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="10" y="4" width="5" height="10" rx="1.5"/><rect x="17" y="4" width="5" height="13" rx="1.5"/></svg>Tasks<span class="k">2</span></button>
    <button class="nav" data-v="projects"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>Projects<span class="k">3</span></button>
    <button class="nav" data-v="agenda"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M8 3v4M16 3v4M3 10h18"/></svg>Meetings<span class="k">4</span></button>
    <button class="nav" data-v="daily"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 11l3 3 8-8"/><path d="M20 12v6a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9"/></svg>Daily Tasks<span class="k">5</span></button>
    <button class="nav" data-v="planner"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6"/></svg>Day Planner</button>
    <button class="nav" data-v="timeline"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h10M7 12h12M5 18h8"/><circle cx="16" cy="6" r="1.6"/><circle cx="4" cy="12" r="1.6"/><circle cx="16" cy="18" r="1.6"/></svg>Timeline</button>
    <button class="nav" data-v="inbox"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 13l3-8h10l3 8v6H4z"/><path d="M4 13h5l1.500 2.500h3L15 13h5"/></svg>Inbox</button>
    <button class="nav" data-v="notes"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/></svg>Notes<span class="k">6</span></button>
    <div class="grow"></div>
    <button id="focusbtn" onclick="openFocusMode()" title="Focus session"><span style="font-size:15px">◎</span><span>Focus Session</span></button>
    <button id="healthbtn" onclick="openDataHealth()" title="Data health"><span style="font-size:14px">◇</span><span>Data Health</span></button>
    <button id="theme" onclick="toggleTheme()" title="Night mode"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg><span id="themetxt">Night mode</span></button>
    <button id="sync" onclick="syncGcal()" title="Sync Google Calendar"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12a9 9 0 1 1-2.6-6.3M21 3v6h-6"/></svg><span id="synctxt">Sync Google Calendar</span></button>
    <div style="display:flex;gap:4px;align-items:stretch">
      <button id="icloudsync" style="flex:1" onclick="syncOrConnectIcloud()" title="iCloud Calendar"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 18H7a4 4 0 0 1-1-7.9 5 5 0 0 1 9.8-1.7A4.5 4.5 0 0 1 18 18z"/></svg><span id="icloudtxt">Connect iCloud Calendar</span></button>
      <button id="icloudcfg" title="iCloud settings" onclick="openIcloudSettings()" style="flex:none;padding:0 10px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg></button>
    </div>
    <button id="drivebk" onclick="backupDrive()" title="Backup to Drive"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3v12M7 10l5 5 5-5M5 21h14"/></svg><span id="drivetxt">Backup to Drive</span></button>
  </div>
  <div id="main">
    <div id="top">
      <span id="vtitle">Dashboard</span>
      <span id="net" class="chip" style="display:none;background:var(--amberbg);color:var(--amber);cursor:pointer" onclick="tryReconnect()" title="Tap to retry sync"></span>
      <span class="sp"></span>
      <input id="search" placeholder="Search anything...">
      <div id="topactions">
        <button class="topicon" id="langbtn" title="Passer en français" onclick="vaLangToggle()" style="width:auto;min-width:40px;padding:0 10px;font-weight:700;font-size:12px;letter-spacing:.04em">FR</button>
        <button class="topicon" title="Notifications" onclick="openNotifSettings()"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg></button>
        <button class="topicon" title="Command Center" onclick="openCommandCenter()"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 4h16v12H4z"/><path d="m22 6-10 7L2 6"/></svg></button>
        <div id="profilepill" title="Your name" style="cursor:pointer" onclick="vaSetName()">◆</div>
      </div>
      <button class="btn pri" id="newbtn" onclick="quickNew()">+ New</button>
    </div>
    <div id="view"></div>
  </div>
</div>
<div id="focusovl" class="focus-overlay"><div id="focuspanel" class="focus-panel"></div></div>
<div id="ovl"><div id="modal"></div></div>
<div id="graphovl" class="hwovl" style="position:fixed;overflow:auto;padding:40px 20px"></div>
<div id="hwovl" class="hwovl">
  <div class="hwpanel">
    <div class="hwpage-wrap"><div id="hwPage" class="hw-page"></div></div>
    <div class="hwside">
      <h3>Handwrite note</h3>
      <div class="field"><label>Writing style</label>
        <select id="hwFontSel" onchange="hwUpdateSettings()"></select>
      </div>
      <div class="field"><label>Paper</label>
        <select id="hwPaper" onchange="hwUpdateSettings()">
          <option value="grid">Grid paper</option>
          <option value="lines">Lined paper</option>
          <option value="dots">Dotted paper</option>
          <option value="cream">Aged cream paper</option>
        </select>
      </div>
      <div class="field"><label>Ink</label>
        <select id="hwInk" onchange="hwUpdateSettings()">
          <option value="blue">Fountain pen blue</option>
          <option value="black">Black</option>
          <option value="sepia">Sepia</option>
        </select>
      </div>
      <div class="field"><label>Irregularity <span id="hwIrregVal"></span></label>
        <input type="range" id="hwIrreg" min="0" max="100" value="40" oninput="hwUpdateSettings()">
      </div>
      <button class="btn ghost" onclick="hwReshuffle()">🔀 Shuffle variation</button>
      <div class="hwside-acts">
        <button class="btn ghost" onclick="hwExportImage()">🖼 Export image</button>
        <button class="btn ghost" onclick="hwExportPdf()">⤓ Export PDF</button>
        <button class="btn pri" onclick="closeHandwrite()">Close</button>
      </div>
      <div id="hwStatus" class="hwstatus"></div>
    </div>
  </div>
</div>
<div id="toast"></div>
<script>
let S = {};
let VIEW = localStorage.getItem('m2view') || 'dash';
if(!['dash','board','projects','agenda','daily','notes','wins','planner','timeline','inbox','analytics','matrix'].includes(VIEW)) VIEW='dash';
let Q = '';
let PROJFILTER = 0;
let AGDATE = new Date();
let AGMODE = localStorage.getItem('m2agmode') || 'month';
let AGSEL = iso(new Date());
let NOTESEL = 0, FINTAB = 'overview', DAILYDATE = iso(new Date());
const NOTE_CATS = ['New ideas','Projects','Research','Teaching','Personal','Archive'];
let NOTECATDEFAULT = localStorage.getItem('m2_notecat_default') || 'New ideas';
let NOTECATS_COLLAPSED = (()=>{ try{ return JSON.parse(localStorage.getItem('m2_notecats_collapsed')||'[]'); }catch(e){ return []; } })();
let _compileTimer = null, _compileGen = 0;

const STATUSES  = ['To Do','In Progress','In Review','Done'];
const STATCOL   = {'To Do':'var(--st-todo)','In Progress':'var(--st-wip)','In Review':'var(--st-rev)','Done':'var(--st-done)'};
const PRIORITIES= ['High','Normal','Low'];
const PRICOL    = {High:'var(--pri-hi)',Normal:'var(--pri-no)',Low:'var(--pri-lo)'};
const TASK_TYPES= ['Writing','Computation','Reading','Seminar','Code','Admin','Other'];
const MTG_TYPES = ['Advisory Meeting','Class','Seminar','Conference','Thesis Defense','Team Meeting','Workshop','Office Hours','Other'];
const WIN_TYPES = ['Proof','Publication','Conference','Award','Chapter','Seminar Talk','Teaching','Collaboration','Milestone','Other'];
const WIN_ICONS = {Proof:'∎',Publication:'📄',Conference:'🎤',Award:'🏆',Chapter:'📖','Seminar Talk':'🎓',Teaching:'✏️',Collaboration:'🤝',Milestone:'⬦',Other:'✦'};
const DAILY_CATS= ['Research','Personal','Health','Sport','Shopping','Administrative','Social','Other'];
const PROJCOLS  = ['var(--pc0)','var(--pc1)','var(--pc2)','var(--pc3)','var(--pc4)','var(--pc5)','var(--pc6)','var(--pc7)'];

function iso(d){ return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0'); }
function esc(s){ return String(s??'').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function fmtd(s){ if(!s) return ''; const d=new Date(s+'T00:00:00'); return isNaN(d)?s:d.toLocaleDateString('en-US',{month:'short',day:'numeric'}); }
function fmtdy(s){ if(!s) return ''; const d=new Date(s+'T00:00:00'); return isNaN(d)?s:d.toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric'}); }
function daysTo(s){ const t=new Date(); t.setHours(0,0,0,0); return Math.round((new Date(s+'T00:00:00')-t)/864e5); }
function projName(id){ const p=(S.projects||[]).find(p=>p.id==id); return p?p.title:''; }
function projColor(id){ return id?PROJCOLS[id%PROJCOLS.length]:'var(--dim)'; }

function fmtDur(min){
  min=Math.round(min||0);
  const h=Math.floor(min/60), m=min%60;
  return h?(h+'h'+(m?m+'m':'')):(m+'m');
}
async function toggleTimer(taskId){
  const open=(S.time_entries||[]).find(e=>e.task_id==taskId && !e.ended_at);
  const now=new Date().toISOString();
  if(open){
    const dur=Math.max(1,Math.round((Date.now()-new Date(open.started_at).getTime())/60000));
    await mutate('PUT','time_entries',open.id,{ended_at:now,duration_min:dur});
  }else{
    const other=(S.time_entries||[]).find(e=>!e.ended_at);
    if(other){
      const d=Math.max(1,Math.round((Date.now()-new Date(other.started_at).getTime())/60000));
      await mutate('PUT','time_entries',other.id,{ended_at:now,duration_min:d});
    }
    await mutate('POST','time_entries',null,{task_id:taskId,started_at:now,ended_at:'',duration_min:0});
  }
  await load();
}
function toast(m){ const t=document.getElementById('toast'); t.textContent=m; t.classList.add('show'); clearTimeout(t._h); t._h=setTimeout(()=>t.classList.remove('show'),2400); }

const API_INFLIGHT=new Map(), API_MICRO=new Map();
const API_MICRO_OK=['/api/settings','/api/icloud/status'];
let API_BUSY=0, API_BAR_T=0;
function apiBar(d){ API_BUSY=Math.max(0,API_BUSY+d); const b=document.getElementById('tcBar'); if(!b) return;
  if(API_BUSY>0){ if(!API_BAR_T) API_BAR_T=setTimeout(()=>{ if(API_BUSY>0) b.classList.add('on'); },220); }
  else { clearTimeout(API_BAR_T); API_BAR_T=0; b.classList.remove('on'); } }
async function apiRaw(method,path,body){
  apiBar(1);
  try{ const r = await fetch(path,{method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined}); return await r.json(); }
  finally{ apiBar(-1); }
}
function api(method,path,body){
  if(method!=='GET'){ API_MICRO.clear(); return apiRaw(method,path,body); }
  const base=path.split('?')[0];
  if(API_MICRO_OK.includes(base)){ const m=API_MICRO.get(path); if(m&&Date.now()-m.t<1500) return Promise.resolve(m.v); }
  if(API_INFLIGHT.has(path)) return API_INFLIGHT.get(path);
  const pr=apiRaw('GET',path).then(v=>{ if(API_MICRO_OK.includes(base)) API_MICRO.set(path,{t:Date.now(),v}); return v; }).finally(()=>API_INFLIGHT.delete(path));
  API_INFLIGHT.set(path,pr); return pr;
}

let OFFLINE=false;
let QUEUE=JSON.parse(localStorage.getItem('m2queue')||'[]');
let TMP=+(localStorage.getItem('m2tmp')||-1);
function tmpId(){ TMP-=1; localStorage.setItem('m2tmp',TMP); return TMP; }
function qSave(){ localStorage.setItem('m2queue',JSON.stringify(QUEUE)); netBadge(); }
function cSave(){ try{ localStorage.setItem('m2cache',JSON.stringify(S)); }catch(e){} }
function setOffline(v){ if(OFFLINE!==v){ OFFLINE=v; if(!v&&QUEUE.length===0) toast('Back online'); } netBadge(); }
function netBadge(){
  const n=document.getElementById('net'); if(!n) return;
  if(OFFLINE){ n.style.display='inline-flex'; n.textContent='● offline'+(QUEUE.length?' · '+QUEUE.length+' pending':''); }
  else if(QUEUE.length){ n.style.display='inline-flex'; n.textContent='↻ '+QUEUE.length+' to sync'; }
  else n.style.display='none';
}
function applyLocal(method,table,id,body){
  if(method==='POST'){ const r=Object.assign({id:id,created_at:new Date().toISOString().slice(0,19)},body); (S[table]=S[table]||[]).push(r); }
  else if(method==='PUT'){ const r=(S[table]||[]).find(x=>x.id==id); if(r) Object.assign(r,body); }
  else if(method==='DELETE'){ S[table]=(S[table]||[]).filter(x=>x.id!=id); }
  cSave();
}
async function mutate(method,table,id,body){
  if(!OFFLINE){
    try{
      const path='/api/'+table+(method==='POST'?'':'/'+id);
      return await api(method,path,body);
    }catch(e){ setOffline(true); }
  }
  if(method==='POST'){ id=tmpId(); QUEUE.push({method,table,tmpId:id,body}); }
  else QUEUE.push({method,table,id,body});
  applyLocal(method,table,id,body); qSave();
  return {ok:true,queued:true,id:id};
}
async function flushQueue(){
  const map={};
  while(QUEUE.length){
    const e=QUEUE[0];
    let id=e.id; if(id<0&&map[id]!==undefined) id=map[id];
    const body=Object.assign({},e.body);
    if(body.project_id<0&&map[body.project_id]!==undefined) body.project_id=map[body.project_id];
    if(e.method==='POST'){ const r=await api('POST','/api/'+e.table,body); map[e.tmpId]=r.id; }
    else if(id>0){ await api(e.method,'/api/'+e.table+'/'+id,body); }
    QUEUE.shift(); qSave();
  }
}
async function load(){
  try{
    await flushQueue();
    S=await api('GET','/api/all');
    setOffline(false); cSave();
  }catch(e){
    setOffline(true);
    S=JSON.parse(localStorage.getItem('m2cache')||'{}');
  }
  render(); netBadge();
}
async function tryReconnect(){
  try{ await api('GET','/api/ping'); const had=QUEUE.length; setOffline(false); await load();
       if(had) toast('Synced '+had+' change'+(had>1?'s':'')+' to your Mac'); }
  catch(e){ toast('Still offline — changes are saved on this device'); }
}
window.addEventListener('online',()=>tryReconnect());
setInterval(()=>{ if(OFFLINE||QUEUE.length) tryReconnect(); },15000);
setInterval(()=>{
  const ae=document.activeElement;
  const busy = ae && (['INPUT','TEXTAREA','SELECT'].includes(ae.tagName) || ae.isContentEditable);
  const modalOpen = document.getElementById('ovl').classList.contains('show');
  if(!busy && !modalOpen && !OFFLINE) load();
}, 120000);
if('serviceWorker' in navigator){ try{ navigator.serviceWorker.register('/sw.js',{updateViaCache:'none'}).then(r=>r.update()); }catch(e){} }

async function save(t,obj,id){ await mutate(id?'PUT':'POST',t,id,obj); await load(); }
async function del(t,id){ await mutate('DELETE',t,id); await load(); }

function modal(title, fields, initial, onSave, onDelete){
  const ovl=document.getElementById('ovl'), m=document.getElementById('modal');
  let h='<h3>'+esc(title)+'</h3>';
  let i=0, pending=[];
  while(i<fields.length){
    const f=fields[i], nx=fields[i+1];
    const half=f.half&&nx&&nx.half;
    const one=f=>{
      const v=initial[f.k]??f.def??'';
      let inp;
      if(f.type==='textarea') inp='<textarea data-k="'+f.k+'" rows="'+(f.rows||3)+'">'+esc(v)+'</textarea>';
      else if(f.type==='select'){
        inp='<select data-k="'+f.k+'">'+f.options.map(o=>{
          const val=Array.isArray(o)?o[0]:o, lab=Array.isArray(o)?o[1]:o;
          return '<option value="'+esc(val)+'"'+(String(val)==String(v)?' selected':'')+'>'+esc(lab)+'</option>';
        }).join('')+'</select>';
      }
      else inp='<input data-k="'+f.k+'" type="'+(f.type||'text')+'" value="'+esc(v)+'">';
      return '<div class="field"><label>'+esc(f.label)+'</label>'+inp+'</div>';
    };
    if(half){ h+='<div class="frow">'+one(f)+one(nx)+'</div>'; i+=2; }
    else { h+=one(f); i+=1; }
  }
  h+='<div class="acts">'+(onDelete?'<button class="btn danger" id="mdel">Delete</button>':'')+
     '<span class="sp"></span><button class="btn ghost" id="mcancel">Cancel</button>'+
     '<button class="btn pri" id="mok">Save</button></div>';
  m.innerHTML=h; ovl.classList.add('show');
  const close=()=>ovl.classList.remove('show');
  m.querySelector('#mcancel').onclick=close;
  ovl.onclick=e=>{ if(e.target===ovl) close(); };
  if(onDelete) m.querySelector('#mdel').onclick=()=>{ close(); onDelete(); };
  m.querySelector('#mok').onclick=()=>{
    const out={};
    m.querySelectorAll('[data-k]').forEach(el=>{ out[el.dataset.k]=el.type==='number'?parseFloat(el.value||0):el.value; });
    if(fields.some(f=>f.k==='title') && !String(out.title||'').trim()){ toast('Title is required'); return; }
    close(); onSave(out);
  };
  const first=m.querySelector('input,textarea,select'); if(first) first.focus();
}
function projOptions(){ return [[ '', '— none —' ]].concat((S.projects||[]).map(p=>[p.id,p.title])); }

let NOTIF_SETTINGS=null;
async function loadNotifSettings(){
  try{ NOTIF_SETTINGS=await api('GET','/api/settings'); }
  catch(e){ NOTIF_SETTINGS={notif_enabled:'1',notif_tasks:'1',notif_meetings:'1',notif_daily_time:'08:00',notif_lead_minutes:'15'}; }
  return NOTIF_SETTINGS;
}
async function openNotifSettings(){
  const s=await loadNotifSettings();
  modal('Notifications',[
    {k:'notif_enabled',label:'Notifications',type:'select',options:[['1','On'],['0','Off']],def:s.notif_enabled,half:true},
    {k:'notif_lead_minutes',label:'Remind before meetings',type:'select',options:[['5','5 min'],['10','10 min'],['15','15 min'],['30','30 min'],['60','1 hour']],def:s.notif_lead_minutes,half:true},
    {k:'notif_meetings',label:'Meeting reminders',type:'select',options:[['1','On'],['0','Off']],def:s.notif_meetings,half:true},
    {k:'notif_tasks',label:'Daily task/meeting summary',type:'select',options:[['1','On'],['0','Off']],def:s.notif_tasks,half:true},
    {k:'notif_daily_time',label:'Daily summary time',type:'time',def:s.notif_daily_time,half:true},
  ],s,async o=>{
    const wasOff=s.notif_enabled!=='1';
    await api('POST','/api/settings',o);
    toast('Saved');
    if(wasOff&&o.notif_enabled==='1'){ try{ await api('POST','/api/notify/test',{}); toast('Test notification sent'); }catch(e){} }
  },null);
}

function subtasksToText(raw){
  let arr=[]; try{ arr=JSON.parse(raw||'[]'); }catch(e){}
  if(!Array.isArray(arr)) arr=[];
  return arr.map(s=>'['+(s.done?'x':' ')+'] '+(s.text||'')).join('\n');
}
function textToSubtasks(text){
  return JSON.stringify(String(text||'').split('\n').map(l=>l.trim()).filter(Boolean).map(l=>{
    const m=l.match(/^\[( |x|X)\]\s*(.*)$/);
    return m?{done:m[1].toLowerCase()==='x',text:m[2]}:{done:false,text:l};
  }));
}
function subtaskProgress(raw){
  let arr=[]; try{ arr=JSON.parse(raw||'[]'); }catch(e){}
  if(!Array.isArray(arr)||!arr.length) return null;
  return {done:arr.filter(s=>s.done).length, total:arr.length};
}
function taskTags(t){ return String(t.tags||'').split(',').map(s=>s.trim()).filter(Boolean); }

function editTask(t){
  t=t||{};
  const initial=Object.assign({},t,{subtasks_text:subtasksToText(t.subtasks)});
  modal(t.id?'Edit task':'New task',[
    {k:'title',label:'Title'},
    {k:'description',label:'Description',type:'textarea'},
    {k:'project_id',label:'Project',type:'select',options:projOptions(),half:true},
    {k:'task_type',label:'Type',type:'select',options:TASK_TYPES,def:'Other',half:true},
    {k:'status',label:'Status',type:'select',options:STATUSES,def:t.status||'To Do',half:true},
    {k:'priority',label:'Priority',type:'select',options:PRIORITIES,def:'Normal',half:true},
    {k:'deadline',label:'Deadline',type:'date',half:true},
    {k:'planned_date',label:'Planned work day',type:'date',half:true},
    {k:'estimate_min',label:'Estimated time (minutes)',type:'number',half:true},
    {k:'energy',label:'Energy',type:'select',options:['Low','Medium','High'],def:t.energy||'Medium',half:true},
    {k:'tags',label:'Tags (comma-separated)'},
    {k:'subtasks_text',label:'Subtasks — one per line, "[x] done" / "[ ] todo"',type:'textarea',rows:4},
  ],initial,o=>{
    o.subtasks=textToSubtasks(o.subtasks_text); delete o.subtasks_text;
    return save('tasks',o,t.id).then(()=>toast(t.id?'Task updated':'Task created'));
  },
  t.id?()=>del('tasks',t.id).then(()=>toast('Task deleted')):null);
}
function editProject(p){
  p=p||{};
  modal(p.id?'Edit project':'New project',[
    {k:'title',label:'Title'},
    {k:'description',label:'Description',type:'textarea'},
    {k:'domain',label:'Domain (e.g. Algebraic geometry)',half:true},
    {k:'status',label:'Status',type:'select',options:['In Progress','Planned','On Hold','Done'],def:'In Progress',half:true},
    {k:'deadline',label:'Deadline',type:'date'},
  ],p,o=>save('projects',o,p.id).then(()=>toast('Saved')),
  p.id?()=>del('projects',p.id).then(()=>toast('Project deleted')):null);
}
function editMeeting(m,date){
  m=m||{meeting_date:date||iso(new Date())};
  modal(m.id?'Edit event':'New event',[
    {k:'title',label:'Title'},
    {k:'meeting_date',label:'Date',type:'date',half:true},
    {k:'meeting_type',label:'Type',type:'select',options:MTG_TYPES,def:'Other',half:true},
    {k:'start_time',label:'Start',type:'time',half:true},
    {k:'end_time',label:'End',type:'time',half:true},
    {k:'recur_freq',label:'Repeats',type:'select',options:[['','Does not repeat'],['weekly','Weekly (e.g. a course)']],def:'',half:true},
    {k:'recur_until',label:'Repeat until',type:'date',half:true},
    {k:'location',label:'Location',half:true},
    {k:'project_id',label:'Project',type:'select',options:projOptions(),half:true},
    {k:'attendees',label:'Attendees'},
    {k:'notes',label:'Notes',type:'textarea'},
  ],m,o=>save('meetings',o,m.id).then(()=>toast(m.id?'Saved':(o.recur_freq==='weekly'?'Saved — repeats weekly':'Saved'))),
  m.id?()=>del('meetings',m.id).then(()=>toast('Event deleted')):null);
}
function editMilestone(ms,date){
  ms=ms||{milestone_date:date||iso(new Date())};
  modal(ms.id?'Edit milestone':'New milestone',[
    {k:'title',label:'Title'},
    {k:'description',label:'Description',type:'textarea'},
    {k:'milestone_date',label:'Date',type:'date',half:true},
    {k:'project_id',label:'Project',type:'select',options:projOptions(),half:true},
    {k:'done',label:'Done',type:'select',options:[[0,'No'],[1,'Yes']],def:0},
  ],ms,o=>save('milestones',o,ms.id).then(()=>toast('Saved')),
  ms.id?()=>del('milestones',ms.id).then(()=>toast('Milestone deleted')):null);
}
function editWin(w){
  w=w||{win_date:iso(new Date())};
  modal(w.id?'Edit win':'New win',[
    {k:'title',label:'Title'},
    {k:'win_type',label:'Type',type:'select',options:WIN_TYPES,def:'Milestone',half:true},
    {k:'win_date',label:'Date',type:'date',half:true},
    {k:'project_id',label:'Project',type:'select',options:projOptions()},
    {k:'description',label:'Description',type:'textarea'},
  ],w,o=>save('achievements',o,w.id).then(()=>toast('Saved')),
  w.id?()=>del('achievements',w.id).then(()=>toast('Deleted')):null);
}
function editNoteMeta(n){
  n=n||{};
  modal(n.id?'Note details':'New note',[
    {k:'title',label:'Title'},
    {k:'category',label:'Category',type:'select',options:NOTE_CATS,def:NOTECATDEFAULT,half:true},
    {k:'note_date',label:'Date',type:'date',def:iso(new Date()),half:true},
    {k:'tags',label:'Tags (comma separated)',half:true},
    {k:'project_id',label:'Project',type:'select',options:projOptions(),half:true},
  ],n,async o=>{
    if(o.category) { NOTECATDEFAULT=o.category; localStorage.setItem('m2_notecat_default',o.category); }
    if(!n.id){
      o.content='';
      const r=await mutate('POST','notes',null,o);
      NOTESEL=r.id;
      await load();
    } else {
      await save('notes',o,n.id);
    }
    toast('Saved');
  },
  n.id?()=>{NOTESEL=0; del('notes',n.id).then(()=>toast('Deleted'));}:null);
}
function getNoteMode(id){ return localStorage.getItem('m2_notemode_'+id)||'latex'; }
function setNoteModeStored(id,mode){ localStorage.setItem('m2_notemode_'+id,mode); }
function toggleNoteMode(id){
  const latex=getNoteBodyLatex(id);
  const n=(S.notes||[]).find(x=>x.id==id);
  if(n) n.content=latex;
  setNoteModeStored(id, getNoteMode(id)==='word'?'latex':'word');
  mutate('PUT','notes',id,{content:latex});
  render();
  compileNotePdf(id,false);
}
function getNoteBodyLatex(id){
  const el=document.getElementById('notebody');
  if(!el){ const n=(S.notes||[]).find(x=>x.id==id); return n?(n.content||''):''; }
  if(el.tagName==='TEXTAREA') return el.value;
  return htmlToLatex(el);
}
function escLatexText(s){
  const map={'\\':'\\textbackslash{}','%':'\\%','&':'\\&','#':'\\#','_':'\\_','{':'\\{','}':'\\}','~':'\\textasciitilde{}','^':'\\textasciicircum{}'};
  return String(s).replace(/[\\%&#_{}~^]/g, ch=>map[ch]);
}
function unescLatexPlain(s){
  return String(s)
    .replace(/\\textbackslash\{\}/g,'\\')
    .replace(/\\textasciitilde\{\}/g,'~')
    .replace(/\\textasciicircum\{\}/g,'^')
    .replace(/\\([%&#_{}])/g,'$1');
}
function escLatexInline(s){
  const plain=unescLatexPlain(String(s));
  return plain.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function cssColorToLatex(c){
  c=(c||'').trim();
  const named={'#c0392b':'red','red':'red','rgb(192, 57, 43)':'red','#f5e28a':'yellow','yellow':'yellow'};
  if(named[c.toLowerCase()]) return named[c.toLowerCase()];
  const m=c.match(/^rgb\((\d+),\s*(\d+),\s*(\d+)\)$/);
  if(m){
    const hex='#'+[m[1],m[2],m[3]].map(v=>(+v).toString(16).padStart(2,'0')).join('');
    return named[hex]||hex.replace('#','');
  }
  return c.replace('#','').replace(/[^a-zA-Z0-9]/g,'')||'black';
}

function latexToHtml(src){
  src=src||'';
  const chips=[];
  const protect=(s)=>{ const i=chips.length; chips.push(s); return '\u0001CHIP'+i+'\u0001'; };
  src=src.replace(/\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\$[^$\n]+?\$|\\\([\s\S]+?\\\)/g, m=>protect(m));
  src=src.replace(/\\begin\{(equation\*?|align\*?|pmatrix|bmatrix|matrix)\}[\s\S]*?\\end\{\1\}/g, m=>protect(m));
  src=src.replace(/\\begin\{verbatim\}([\s\S]*?)\\end\{verbatim\}/g, (m,body)=>'\u0002PRE\u0002'+escHtml(body)+'\u0002/PRE\u0002');
  src=src.replace(/\\noindent\\rule\{\\linewidth\}\{[^}]*\}/g, ()=>'\u0002HR\u0002');
  src=src.replace(/\\newpage/g, ()=>'\u0002PB\u0002');
  src=src.replace(/\\footnote\{((?:[^{}]|\{[^{}]*\})*)\}/g, (m,body)=>'\u0002FN\u0002'+escHtmlAttr(unescLatexPlain(body))+'\u0002/FN\u0002');

  const inlineFmt=(text)=>{
    let t=text;
    for(let pass=0; pass<3; pass++){
      t=t.replace(/\\textbf\{((?:[^{}]|\{[^{}]*\})*)\}/g,'<b>$1</b>');
      t=t.replace(/\\textit\{((?:[^{}]|\{[^{}]*\})*)\}/g,'<i>$1</i>');
      t=t.replace(/\\underline\{((?:[^{}]|\{[^{}]*\})*)\}/g,'<u>$1</u>');
      t=t.replace(/\\sout\{((?:[^{}]|\{[^{}]*\})*)\}/g,'<s>$1</s>');
      t=t.replace(/\\textsuperscript\{((?:[^{}]|\{[^{}]*\})*)\}/g,'<sup>$1</sup>');
      t=t.replace(/\\textsubscript\{((?:[^{}]|\{[^{}]*\})*)\}/g,'<sub>$1</sub>');
      t=t.replace(/\\textcolor\{([a-zA-Z0-9#]+)\}\{((?:[^{}]|\{[^{}]*\})*)\}/g,'<span style="color:$1">$2</span>');
      t=t.replace(/\\colorbox\{([a-zA-Z0-9#]+)\}\{((?:[^{}]|\{[^{}]*\})*)\}/g,'<span style="background:$1">$2</span>');
      t=t.replace(/\\href\{([^}]*)\}\{((?:[^{}]|\{[^{}]*\})*)\}/g,'<a href="$1">$2</a>');
    }
    return t;
  };

  const lines=src.split('\n');
  let html=''; const stack=[]; let para=[];
  const flushPara=()=>{ if(para.length){ html+='<p>'+para.join('<br>')+'</p>'; para=[]; } };
  for(const raw of lines){
    const line=raw;
    let m;
    if(/^\s*\\begin\{itemize\}\s*$/.test(line)){ flushPara(); html+='<ul>'; stack.push('itemize'); continue; }
    if(/^\s*\\begin\{enumerate\}\s*$/.test(line)){ flushPara(); html+='<ol>'; stack.push('enumerate'); continue; }
    if(/^\s*\\end\{itemize\}\s*$/.test(line)){ html+='</ul>'; stack.pop(); continue; }
    if(/^\s*\\end\{enumerate\}\s*$/.test(line)){ html+='</ol>'; stack.pop(); continue; }
    if(/^\s*\\begin\{quote\}\s*$/.test(line)){ flushPara(); html+='<blockquote>'; stack.push('quote'); continue; }
    if(/^\s*\\end\{quote\}\s*$/.test(line)){ html+='</blockquote>'; stack.pop(); continue; }
    if(/^\s*\\begin\{center\}\s*$/.test(line)){ flushPara(); html+='<div style="text-align:center">'; stack.push('center'); continue; }
    if(/^\s*\\end\{center\}\s*$/.test(line)){ html+='</div>'; stack.pop(); continue; }
    if(/^\s*\\begin\{tabular\}\{[^}]*\}\s*$/.test(line)){ flushPara(); html+='<table class="notewordtable"><tbody>'; stack.push('tabular'); continue; }
    if(/^\s*\\end\{tabular\}\s*$/.test(line)){ html+='</tbody></table>'; stack.pop(); continue; }
    if(stack[stack.length-1]==='tabular'){
      if(/^\s*\\hline\s*$/.test(line)) continue;
      if(!line.trim()) continue;
      const cells=line.replace(/\\\\\s*$/,'').split('&').map(c=>c.trim());
      html+='<tr>'+cells.map(c=>'<td>'+inlineFmt(escLatexInline(c))+'</td>').join('')+'</tr>';
      continue;
    }
    if(stack[stack.length-1]==='itemize' || stack[stack.length-1]==='enumerate'){
      if((m=line.match(/^\s*\\item\s?(.*)$/))){ html+='<li>'+inlineFmt(escLatexInline(m[1]))+'</li>'; continue; }
      if(!line.trim()) continue;
      html+='<li>'+inlineFmt(escLatexInline(line.trim()))+'</li>'; continue;
    }
    if((m=line.match(/^\s*\\section\{((?:[^{}]|\{[^{}]*\})*)\}\s*$/))){ flushPara(); html+='<h1>'+inlineFmt(escLatexInline(m[1]))+'</h1>'; continue; }
    if((m=line.match(/^\s*\\subsection\{((?:[^{}]|\{[^{}]*\})*)\}\s*$/))){ flushPara(); html+='<h2>'+inlineFmt(escLatexInline(m[1]))+'</h2>'; continue; }
    if((m=line.match(/^\s*\\subsubsection\{((?:[^{}]|\{[^{}]*\})*)\}\s*$/))){ flushPara(); html+='<h3>'+inlineFmt(escLatexInline(m[1]))+'</h3>'; continue; }
    if(stack[stack.length-1]==='quote' || stack[stack.length-1]==='center'){
      if(!line.trim()) continue;
      html+=inlineFmt(escLatexInline(line))+'<br>'; continue;
    }
    if(!line.trim()){ flushPara(); continue; }
    para.push(inlineFmt(escLatexInline(line)));
  }
  flushPara();
  while(stack.length){
    const e=stack.pop();
    html+= e==='itemize'?'</ul>': e==='enumerate'?'</ol>': e==='quote'?'</blockquote>': e==='center'?'</div>': e==='tabular'?'</tbody></table>':'';
  }

  html=html.replace(/\u0001CHIP(\d+)\u0001/g, (m,i)=>'<span class="latexmath" contenteditable="false">'+escHtml(chips[+i])+'</span>');
  html=html.replace(/\u0002PRE\u0002([\s\S]*?)\u0002\/PRE\u0002/g, (m,body)=>'<pre>'+body+'</pre>');
  html=html.replace(/\u0002HR\u0002/g, '<hr>');
  html=html.replace(/\u0002PB\u0002/g, '<div class="notewordbreak" contenteditable="false">····· page break ·····</div>');
  html=html.replace(/\u0002FN\u0002([\s\S]*?)\u0002\/FN\u0002/g, (m,body)=>'<sup class="notewordfn" contenteditable="false" title="'+body+'">[fn]</sup>');
  return html || '<p><br></p>';
}

function collectTag(el,tagName){
  let out=[];
  for(const c of el.childNodes){
    if(c.nodeType!==1) continue;
    if(c.tagName.toLowerCase()===tagName) out.push(c);
    else out=out.concat(collectTag(c,tagName));
  }
  return out;
}
function htmlToLatex(root){
  function walk(node){
    let out='';
    for(const child of node.childNodes){
      if(child.nodeType===3){ out+=escLatexText(child.textContent); continue; }
      if(child.nodeType!==1) continue;
      const tag=child.tagName.toLowerCase();
      const cls=(child.className||'')+'';
      if(cls.indexOf('latexmath')>=0){ out+=child.textContent; continue; }
      if(cls.indexOf('notewordbreak')>=0){ out+='\n\\newpage\n'; continue; }
      if(cls.indexOf('notewordfn')>=0){ out+='\\footnote{'+escLatexText(child.getAttribute('title')||'')+'}'; continue; }
      const inner=()=>walk(child);
      switch(tag){
        case 'b': case 'strong': out+='\\textbf{'+inner()+'}'; break;
        case 'i': case 'em': out+='\\textit{'+inner()+'}'; break;
        case 'u': out+='\\underline{'+inner()+'}'; break;
        case 's': case 'strike': case 'del': out+='\\sout{'+inner()+'}'; break;
        case 'sup': out+='\\textsuperscript{'+inner()+'}'; break;
        case 'sub': out+='\\textsubscript{'+inner()+'}'; break;
        case 'h1': out+='\\section{'+inner()+'}\n'; break;
        case 'h2': out+='\\subsection{'+inner()+'}\n'; break;
        case 'h3': out+='\\subsubsection{'+inner()+'}\n'; break;
        case 'blockquote': out+='\\begin{quote}\n'+inner()+'\n\\end{quote}\n'; break;
        case 'ul': out+='\\begin{itemize}\n'+listItems(child)+'\\end{itemize}\n'; break;
        case 'ol': out+='\\begin{enumerate}\n'+listItems(child)+'\\end{enumerate}\n'; break;
        case 'a': out+='\\href{'+(child.getAttribute('href')||'')+'}{'+inner()+'}'; break;
        case 'hr': out+='\\noindent\\rule{\\linewidth}{0.4pt}\n'; break;
        case 'br': out+='\n'; break;
        case 'pre': out+='\\begin{verbatim}\n'+child.textContent+'\n\\end{verbatim}\n'; break;
        case 'table': out+='\\begin{tabular}{'+tableCols(child)+'}\n\\hline\n'+tableRows(child)+'\\hline\n\\end{tabular}\n'; break;
        case 'div': case 'p':
          if(child.style && child.style.textAlign==='center') out+='\\begin{center}\n'+inner()+'\n\\end{center}\n';
          else { const t=inner(); if(t.trim()) out+=t+'\n\n'; }
          break;
        case 'span': {
          const color=(child.style&&child.style.color)||'';
          const bg=(child.style&&(child.style.background||child.style.backgroundColor))||'';
          if(color) out+='\\textcolor{'+cssColorToLatex(color)+'}{'+inner()+'}';
          else if(bg) out+='\\colorbox{'+cssColorToLatex(bg)+'}{'+inner()+'}';
          else out+=inner();
          break;
        }
        default: out+=inner();
      }
    }
    return out;
  }
  function listItems(listEl){
    let out='';
    for(const li of listEl.childNodes){
      if(li.nodeType===1 && li.tagName.toLowerCase()==='li') out+='  \\item '+walk(li)+'\n';
    }
    return out;
  }
  function tableCols(tableEl){
    const rows=collectTag(tableEl,'tr');
    let n=1;
    if(rows.length) n=Array.prototype.filter.call(rows[0].childNodes,c=>c.nodeType===1).length||1;
    return Array(Math.max(n,1)).fill('l').join('|');
  }
  function tableRows(tableEl){
    let out='';
    collectTag(tableEl,'tr').forEach(tr=>{
      const cells=Array.prototype.filter.call(tr.childNodes,c=>c.nodeType===1).map(td=>walk(td).trim());
      out+=cells.join(' & ')+' \\\\\n';
    });
    return out;
  }
  return walk(root).replace(/\n{3,}/g,'\n\n').trim();
}

const NOTE_TOOLS=[
  {label:'B',title:'Bold',before:'\\textbf{',after:'}',placeholder:'bold text',cls:'tb-b',wys:{cmd:'bold'}},
  {label:'I',title:'Italic',before:'\\textit{',after:'}',placeholder:'italic text',cls:'tb-i',wys:{cmd:'italic'}},
  {label:'U',title:'Underline',before:'\\underline{',after:'}',placeholder:'underlined text',cls:'tb-u',wys:{cmd:'underline'}},
  {label:'S',title:'Strikethrough',before:'\\sout{',after:'}',placeholder:'struck text',cls:'tb-s',wys:{cmd:'strikeThrough'}},
  {label:'x²',title:'Superscript',before:'\\textsuperscript{',after:'}',placeholder:'sup',wys:{cmd:'superscript'}},
  {label:'x₂',title:'Subscript',before:'\\textsubscript{',after:'}',placeholder:'sub',wys:{cmd:'subscript'}},
  {label:'<span style="color:#c0392b">A</span>',title:'Text color',before:'\\textcolor{red}{',after:'}',placeholder:'colored text',wys:{cmd:'foreColor',val:'#c0392b'}},
  {label:'<span style="background:#f5e28a;padding:0 2px;border-radius:2px">H</span>',title:'Highlight',before:'\\colorbox{yellow}{',after:'}',placeholder:'highlighted text',wys:{cmd:'hiliteColor',val:'#f5e28a'}},
  {sep:true},
  {label:'H1',title:'Section heading',before:'\\section{',after:'}',placeholder:'Heading',line:true,wys:{cmd:'formatBlock',val:'H1'}},
  {label:'H2',title:'Subsection heading',before:'\\subsection{',after:'}',placeholder:'Subheading',line:true,wys:{cmd:'formatBlock',val:'H2'}},
  {label:'H3',title:'Subsubsection heading',before:'\\subsubsection{',after:'}',placeholder:'Subheading',line:true,wys:{cmd:'formatBlock',val:'H3'}},
  {label:'❝',title:'Quote',block:['\\begin{quote}','','\\end{quote}'],placeholder:'Quoted text',wys:{cmd:'formatBlock',val:'BLOCKQUOTE'}},
  {label:'Ctr',title:'Center align',block:['\\begin{center}','','\\end{center}'],placeholder:'Centered text',wys:{cmd:'justifyCenter'}},
  {sep:true},
  {label:'•',title:'Bullet list',block:['\\begin{itemize}','  \\item ','\\end{itemize}'],placeholder:'item',wys:{cmd:'insertUnorderedList'}},
  {label:'1.',title:'Numbered list',block:['\\begin{enumerate}','  \\item ','\\end{enumerate}'],placeholder:'item',wys:{cmd:'insertOrderedList'}},
  {sep:true},
  {label:'∑',title:'Equation',block:['\\begin{equation}','','\\end{equation}'],placeholder:'a^2+b^2=c^2',wys:{atomic:true}},
  {label:'Align',title:'Aligned equations',block:['\\begin{align}','','\\end{align}'],placeholder:'a &= b \\\\\nc &= d',wys:{atomic:true}},
  {label:'Mtx',title:'Matrix',before:'$\\begin{pmatrix} ',after:' \\end{pmatrix}$',placeholder:'a & b \\\\ c & d',wys:{atomic:true}},
  {sep:true},
  {label:'⊞',title:'Table',raw:'\\begin{tabular}{|l|l|}\n\\hline\nHeader 1 & Header 2 \\\\\n\\hline\nRow 1 & Row 1 \\\\\nRow 2 & Row 2 \\\\\n\\hline\n\\end{tabular}\n',wys:{table:true}},
  {label:'&lt;/&gt;',title:'Code block',block:['\\begin{verbatim}','','\\end{verbatim}'],placeholder:'code here',wys:{cmd:'formatBlock',val:'PRE'}},
  {label:'―',title:'Horizontal rule',raw:'\\noindent\\rule{\\linewidth}{0.4pt}\n',wys:{cmd:'insertHorizontalRule'}},
  {label:'PB',title:'Page break',raw:'\\newpage\n',wys:{pagebreak:true}},
  {label:'fn¹',title:'Footnote',before:'\\footnote{',after:'}',placeholder:'footnote text',wys:{footnote:true}},
  {label:'🔗',title:'Link',before:'\\href{https://}{',after:'}',placeholder:'link text',wys:{link:true}},
];
function escHtml(s){ return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
function escHtmlAttr(s){ return escHtml(s).replace(/"/g,'&quot;'); }
function insertAtomicChip(src){
  document.execCommand('insertHTML',false,
    '<span class="latexmath" contenteditable="false">'+escHtml(src)+'</span>&nbsp;');
}
function wysToolbarAction(id,el,t){
  el.focus();
  const w=t.wys;
  if(!w) return;
  if(w.cmd==='formatBlock'){
    document.execCommand('formatBlock',false,'<'+w.val+'>');
  } else if(w.cmd==='foreColor'||w.cmd==='hiliteColor'){
    try{ document.execCommand(w.cmd,false,w.val); }
    catch(err){ document.execCommand('backColor',false,w.val); }
  } else if(w.cmd){
    document.execCommand(w.cmd,false,null);
  } else if(w.atomic){
    const body=t.placeholder||'';
    const src=t.block?(t.block[0]+'\n'+t.block[1]+body+'\n'+t.block[2]):((t.before||'')+body+(t.after||''));
    insertAtomicChip(src);
  } else if(w.table){
    document.execCommand('insertHTML',false,
      '<table class="notewordtable"><tbody><tr><td>Header 1</td><td>Header 2</td></tr>'+
      '<tr><td>Row 1</td><td>Row 1</td></tr><tr><td>Row 2</td><td>Row 2</td></tr></tbody></table><p><br></p>');
  } else if(w.pagebreak){
    document.execCommand('insertHTML',false,
      '<div class="notewordbreak" contenteditable="false">····· page break ·····</div><p><br></p>');
  } else if(w.footnote){
    const txt=prompt('Footnote text:','');
    if(txt) document.execCommand('insertHTML',false,
      '<sup class="notewordfn" contenteditable="false" title="'+escHtmlAttr(txt)+'">[fn]</sup>');
  } else if(w.link){
    const url=prompt('Link URL:','https://');
    if(url){
      const sel=window.getSelection();
      if(sel && !sel.isCollapsed) document.execCommand('createLink',false,url);
      else document.execCommand('insertHTML',false,'<a href="'+escHtmlAttr(url)+'">'+escHtmlAttr(url)+'</a>');
    }
  }
  onNoteWordInput(id);
}
function noteToolbarClick(id,idx){
  const t=NOTE_TOOLS[idx];
  if(!t||t.sep) return;
  const el=document.getElementById('notebody');
  if(!el) return;
  if(getNoteMode(id)==='word'){ wysToolbarAction(id,el,t); return; }
  const ta=el;
  const s=ta.selectionStart, e=ta.selectionEnd;
  const val=ta.value;
  const sel=val.slice(s,e);
  let insert, selStart, selEnd;
  if(t.raw){
    insert=t.raw;
    selStart=selEnd=s+insert.length;
  } else if(t.block){
    const body=sel||t.placeholder;
    insert=t.block[0]+'\n'+t.block[1]+body+'\n'+t.block[2];
    selStart=s+t.block[0].length+1+t.block[1].length;
    selEnd=selStart+body.length;
  } else {
    const body=sel||t.placeholder;
    insert=t.before+body+t.after;
    selStart=s+t.before.length;
    selEnd=selStart+body.length;
  }
  ta.value=val.slice(0,s)+insert+val.slice(e);
  ta.focus();
  ta.setSelectionRange(selStart,selEnd);
  onNoteInput(id);
}
function quickNew(){
  if(VIEW==='board'||VIEW==='dash') editTask();
  else if(VIEW==='projects') editProject();
  else if(VIEW==='agenda') editMeeting(null,AGSEL);
  else if(VIEW==='daily') editDaily();
  else if(VIEW==='analytics'||VIEW==='matrix') editTask();
  else if(VIEW==='notes') editNoteMeta();
  else if(VIEW==='wins') editWin();
  else if(VIEW==='inbox') openPalette('+ ');
  else if(VIEW==='planner'||VIEW==='review') editTask({planned_date:PLANDATE});
  else if(VIEW==='timeline') editMilestone(null,iso(new Date()));
  else if(VIEW==='graph') editNoteMeta();
}

const TITLES={dash:'Dashboard',board:'Tasks',projects:'Projects',agenda:'Meetings',daily:'Daily Tasks',analytics:'Productivity Analytics',matrix:'Priority Matrix',notes:'Notes',wins:'Achievements'};
function setView(v){ VIEW=v; localStorage.setItem('m2view',v); render(); }
function render(){
  document.querySelectorAll('.nav').forEach(b=>b.classList.toggle('on',b.dataset.v===VIEW));
  document.getElementById('vtitle').textContent=TITLES[VIEW];
  const el=document.getElementById('view');
  ({dash:rDash,board:rBoard,projects:rProjects,agenda:rAgenda,daily:rDaily,analytics:rAnalytics,matrix:rMatrix,
    notes:rNotes,wins:rWins,
    inbox:rInbox,planner:rPlanner,timeline:rTimeline})[VIEW](el);
  if(VIEW==='daily'){ try{ el.insertAdjacentHTML('afterbegin',plCard()); }catch(e){ console.error(e); } }
  if(VIEW==='dash'){ try{ const hb=el.querySelector('.hero-banner'); const strip=v6DashStrip(); if(hb) hb.insertAdjacentHTML('afterend',strip); else el.insertAdjacentHTML('afterbegin',strip); }catch(e){ console.error(e); } }
  if(window._vaLastView!==VIEW){ window._vaLastView=VIEW; el.classList.remove('viewenter','va-stagger'); void el.offsetWidth; el.classList.add('viewenter','va-stagger'); }
}
function match(s){ return !Q || String(s||'').toLowerCase().includes(Q); }


function vaSetName(){ const n=prompt('Your first name (shown on the dashboard):', APP_USER||''); if(n===null) return; try{ localStorage.setItem('va_name', n.trim()); }catch(e){} location.reload(); }
const APP_USER=(()=>{ try{ return localStorage.getItem('va_name')||''; }catch(e){ return ''; } })();
const DEMO_THEMES={
  terracotta:{label:'Terracotta', mood:'Warm · Clear · Focused', quote:'Think clearly, write simply.', accent:'◆'},
  ember:{label:'Ember', mood:'Dark · Warm · Quiet', quote:'Slow fire, deep work.', accent:'◆'},
  aurora:{label:'Aurora', mood:'Modern · Elegant · Inspiring', quote:'Discipline today, freedom tomorrow.', accent:'✦'},
  autumn:{label:'Autumn', mood:'Warm · Natural · Focused', quote:'Consistency turns small steps into real progress.', accent:'🍂'},
  cyber:{label:'Cyber / Matrix', mood:'High-tech · Futuristic · Focused', quote:'Turn ideas into reality.', accent:'⌁'},
  ivory:{label:'Ivory', mood:'Calm · Editorial · Clear', quote:'Clarity is a form of kindness.', accent:'✧'},
  midnight:{label:'Midnight', mood:'Dark · Refined · Quiet', quote:'Deep work, quiet mind.', accent:'☾'},
  ocean:{label:'Ocean', mood:'Deep · Fluid · Serene', quote:'Still water runs deep.', accent:'≋'},
  sakura:{label:'Sakura', mood:'Soft · Light · Gentle', quote:'Small blossoms, every day.', accent:'✿'},
  nord:{label:'Nord', mood:'Cool · Clean · Precise', quote:'Simple is hard; that is the point.', accent:'❄'},
  forest:{label:'Forest', mood:'Grounded · Natural · Calm', quote:'Grow slowly, root deeply.', accent:'❦'},
  printemps:{label:'Spring', mood:'Petals · Soft · Bright', quote:'A calm space to focus.', accent:'✿'},
  ete:{label:'Summer', mood:'Fireflies · Warm · Golden', quote:'Light comes slowly.', accent:'☀'},
  automne:{label:'Fall', mood:'Leaves · Warm · Calm', quote:'Let go of what no longer serves.', accent:'❧'},
  hiver:{label:'Winter', mood:'Snow · Night blue · Silent', quote:'Silence helps thinking.', accent:'❄'}
};
function activeTheme(){ let t=localStorage.getItem('m2theme')||'aurora'; if(t==='minimal') t='autumn'; return DEMO_THEMES[t]?t:'aurora'; }
function partOfDay(){ const h=new Date().getHours(); return h<12?'morning':h<18?'afternoon':'evening'; }
function themeSwitch(next){ const go=()=>{ const r=document.documentElement.style; r.removeProperty('--acc'); r.removeProperty('--acc2'); try{ localStorage.removeItem('m2accent'); }catch(e){} applyTheme(next); render(); }; if(document.startViewTransition&&!matchMedia('(prefers-reduced-motion: reduce)').matches) document.startViewTransition(go); else go(); }
let DASH_TASK_FILTER='All';
function setDashTaskFilter(v){DASH_TASK_FILTER=v;render();}
function setAccentColor(c){document.documentElement.style.setProperty('--acc',c);document.documentElement.style.setProperty('--acc2',c);localStorage.setItem('m2accent',c);}
const _savedAccent=localStorage.getItem('m2accent');if(_savedAccent)setAccentColor(_savedAccent);


function rDash(el){
  const T=S.tasks||[], M=S.meetings||[], N=S.notes||[], P=S.projects||[], W=S.achievements||[];
  const today=iso(new Date());
  const theme=activeTheme(), meta=DEMO_THEMES[theme];
  const activeTasks=T.filter(t=>t.status!=='Done');
  const todayPool=T.filter(t=>((t.status!=='Done')&&((t.planned_date||'')===today||(t.deadline&&daysTo(t.deadline)<=0)||(!t.planned_date&&!t.deadline))) || (t.status==='Done'&&String(t.completed_at||'').slice(0,10)===today));
  const tasksToday=todayPool.filter(t=>DASH_TASK_FILTER==='All'?(t.status!=='Done'||String(t.completed_at||'').slice(0,10)===today):t.status===DASH_TASK_FILTER).slice(0,5);
  const meetings=agendaItems().filter(x=>x.kind==='meeting' && x.date>=today)
      .sort((a,b)=>(a.date+a.time).localeCompare(b.date+b.time)).slice(0,4);
  const notes=(N.slice().sort((a,b)=>(b.updated_at||b.created_at||'').localeCompare(a.updated_at||a.created_at||''))).slice(0,4);
  const done=T.filter(t=>t.status==='Done').length;
  const projPct=P.length?Math.round(P.map(p=>{const pt=T.filter(t=>t.project_id==p.id); return pt.length?100*pt.filter(t=>t.status==='Done').length/pt.length:0;}).reduce((a,b)=>a+b,0)/P.length):0;
  const daily=(S.daily_tasks||[]).filter(d=>d.task_date===today);
  const dailyDone=daily.filter(d=>d.done).length;
  const streak = dailyDone || activeTasks.length ? Math.max(1, Math.min(7, dailyDone + Math.min(5, done?1:0) + (W.length?1:0))) : 0;
  const prgTasks=T.length?Math.round(100*done/Math.max(1,T.length)):0;
  const pad = s=>esc(String(s||''));
  const meetHtml = meetings.length ? meetings.map(m=>`<div class="meetline" style="cursor:pointer" onclick="editMeeting(S.meetings.find(x=>x.id==${m.src.id}))"><div style="width:42px;font-size:13px;color:var(--txt);padding-top:2px">${pad(m.time||'09:00')}</div><div><div>${pad(m.title.replace(/^↻\s*/,''))}</div><div class="meta">${pad(m.date===today?'Today':fmtd(m.date))}${m.loc?' · '+pad(m.loc):''}</div></div><div class="soft-badge" style="background:var(--tealbg);color:var(--teal)">Event</div></div>`).join('') : '<div class="empty">No upcoming meetings</div>';
  const tasksHtml = tasksToday.length ? tasksToday.map(t=>{
      const p=String(t.priority||'Normal');
      const tone=p==='High'?['var(--redbg)','var(--red)']:p==='Low'?['var(--greenbg)','var(--green)']:['var(--amberbg)','var(--amber)'];
      return `<div class="taskline" style="cursor:pointer" onclick="editTask(S.tasks.find(x=>x.id==${t.id}))"><div class="ck"></div><div><div>${pad(t.title)}</div><div class="meta">${pad(projName(t.project_id)||t.task_type||'General')}${t.deadline?' · '+pad(fmtd(t.deadline)):''}${t.estimate_min?' · ~'+fmtDur(t.estimate_min):''}</div></div><div class="priority-badge" style="background:${tone[0]};color:${tone[1]}">${pad(p)}</div></div>`;
    }).join('') : '<div class="empty">No tasks yet</div>';
  const notesHtml = notes.length ? notes.map(n=>`<div class="noteline" style="cursor:pointer" onclick="NOTESEL=${n.id};setView('notes')"><div style="width:14px;height:14px;border-radius:4px;background:var(--accbg);margin-top:3px"></div><div><div>${pad(n.title||'Untitled')}</div><div class="meta">${pad((n.tags||'').split(',').filter(Boolean).slice(0,2).map(x=>'#'+x.trim()).join(' '))||pad(n.category||'Note')}</div></div><div class="meta">${pad(fmtd((n.note_date||n.updated_at||n.created_at||'').slice(0,10)))}</div></div>`).join('') : '<div class="empty">No notes yet</div>';
  const themePreview = key => `<div class="theme-preview ${theme===key?'on':''}" data-theme-preview="${key}" onclick="themeSwitch('${key}')"><div class="theme-art"></div><div class="lab"><div style="font-weight:700">${pad(DEMO_THEMES[key].label)}</div><div class="demo-note">${pad(DEMO_THEMES[key].mood)}</div></div></div>`;
  const DQ=dashQuotes();
  el.innerHTML = `
    <div class="ydash">
      <section class="hero-banner">
        <div class="hero-copy">
          <h1>Good ${partOfDay()}${APP_USER?', '+esc(APP_USER):''} ${meta.accent}</h1>
          <p>“${pad(DQ[0].text)}” <span class="vq-a">— ${pad(DQ[0].author)}</span>${qActs(DQ[0],0)}</p>
          <div class="hero-line"></div>
        </div>
        <div class="hero-date">
          <div class="d1">${new Date().toLocaleDateString('en-US',{weekday:'long'})}</div>
          <div class="d2">${new Date().toLocaleDateString('en-US',{month:'long', day:'numeric', year:'numeric'})}</div>
          <div class="q">“${pad(DQ[1].text)}” <span class="vq-a">— ${pad(DQ[1].author)}</span>${qActs(DQ[1],1)}</div>
        </div>
      </section>

      <div class="kpi-grid">
        <div class="show-kpi"><div class="ico">📁</div><div><b>${P.length}</b><span>Active Projects</span></div></div>
        <div class="show-kpi"><div class="ico">☑️</div><div><b>${tasksToday.length}</b><span>Tasks Today</span></div></div>
        <div class="show-kpi"><div class="ico">📅</div><div><b>${meetings.length}</b><span>Upcoming Meetings</span></div></div>
        <div class="show-kpi"><div class="ico">🏆</div><div><b>${W.length}</b><span>Recent Wins</span></div></div>
      </div>

      <div class="dashboard-grid">
        <div class="dashboard-stack">
          <section class="show-card">
            <div class="head"><h3>Today's Tasks</h3><button class="theme-mini on" onclick="setView('board')">Open Tasks</button></div>
            <div class="filter-pills" style="margin-bottom:12px">${['All','To Do','In Progress','Done'].map(f=>`<button class="${DASH_TASK_FILTER===f?'on':''}" onclick="setDashTaskFilter('${f}')">${f}</button>`).join('')}</div>
            ${tasksHtml}
          </section>
          <section class="show-card">
            <div class="head"><h3>Upcoming</h3><button class="theme-mini" onclick="setView('agenda')">View all</button></div>
            ${meetHtml}
          </section>
        </div>

        <div class="right-rail">
          <section class="show-card quote-card">
            <h3>Focus</h3>
            <div class="quote">“${pad(DQ[2].text)}”<div class="vq-a" style="margin-top:6px">— ${pad(DQ[2].author)}</div></div>${qActs(DQ[2],2)}
          </section>
          <section class="show-card">
            <div class="head"><h3>Quick Notes</h3><button class="theme-mini" onclick="setView('notes')">Open</button></div>
            ${notesHtml}
          </section>
          <section class="show-card">
            <div class="head"><h3>Progress Overview</h3><div class="demo-note">This week</div></div>
            <div class="progress-bars">
              <div class="progress-row"><div class="label"><span>Tasks Completed</span><span>${done}/${T.length}</span></div><div class="pbar"><i style="width:${prgTasks}%"></i></div></div>
              <div class="progress-row"><div class="label"><span>Project Progress</span><span>${projPct}%</span></div><div class="pbar"><i style="width:${projPct}%;background:linear-gradient(90deg,var(--acc),var(--pink))"></i></div></div>
              <div class="progress-row"><div class="label"><span>Daily Streak</span><span>${streak}/7</span></div><div class="pbar"><i style="width:${Math.round((streak/7)*100)}%;background:linear-gradient(90deg,var(--amber),var(--pink))"></i></div></div>
              <div class="demo-note">Routine done today: ${dailyDone}/${daily.length || 0}</div>
            </div>
          </section>
        </div>
      </div>

      <div class="theme-strip">
        <section class="tstrip-card" style="grid-column:span 2">
          <h4>Themes</h4>
          <div class="theme-previews">${THEMES.map(themePreview).join('')}</div>
        </section>
        <section class="tstrip-card">
          <h4>Customizable Colors</h4>
          <div class="swatches">
            <button class="swatch" onclick="setAccentColor('#a855f7')" title="Use #a855f7" style="background:#a855f7"></button><button class="swatch" onclick="setAccentColor('#22d3ee')" title="Use #22d3ee" style="background:#22d3ee"></button><button class="swatch" onclick="setAccentColor('#f472b6')" title="Use #f472b6" style="background:#f472b6"></button><button class="swatch" onclick="setAccentColor('#facc15')" title="Use #facc15" style="background:#facc15"></button><button class="swatch" onclick="setAccentColor('#34d399')" title="Use #34d399" style="background:#34d399"></button><button class="swatch" onclick="setAccentColor('#60a5fa')" title="Use #60a5fa" style="background:#60a5fa"></button>
          </div>
          <div class="demo-note" style="margin-top:10px">Primary color adapts automatically to the active theme.</div>
        </section>
        <section class="tstrip-card">
          <h4>Zen Mode</h4>
          <div class="demo-note">Hide distractions and stay focused.</div>
          <button class="zenbtn" onclick="openFocusMode()">Activate Focus / Zen Mode</button>
        </section>
        <section class="tstrip-card">
          <h4>Fluid Animations</h4>
          <div class="demo-note">Smooth transitions · hover effects · micro-animations</div>
          <div class="demo-note" style="margin-top:10px">Wallpaper follows the selected theme.</div>
        </section>
        <section class="tstrip-card">
          <h4>Quick Themes</h4>
          <div class="filter-pills">${THEMES.map(k=>`<button class="${theme===k?'on':''}" onclick="themeSwitch('${k}')">${k==='autumn'?'Automne':pad((DEMO_THEMES[k]||{label:k}).label.split(' /')[0])}</button>`).join('')}</div>
        </section>
        <section class="tstrip-card">
          <h4>Shortcuts & Productivity</h4>
          <div class="shortcut-list"><div class="shortcut"><kbd>⌘K</kbd> Everything</div><div class="shortcut"><kbd>/</kbd> Search</div><div class="shortcut"><kbd>N</kbd> New task</div><div class="shortcut"><kbd>T</kbd> Theme</div><div class="shortcut"><kbd>1</kbd> Dashboard</div></div>
        </section>
      </div>
    </div>`;
}

function kpi(n,label,color){ return '<div class="kpi"><b style="color:'+color+'">'+n+'</b><span>'+label+'</span></div>'; }



let ANMONTH=localStorage.getItem('m2_anmonth')||iso(new Date()).slice(0,7);
function minsBetween(a,b){
  if(!a||!b) return 0;
  const [ah,am]=a.split(':').map(Number),[bh,bm]=b.split(':').map(Number);
  if([ah,am,bh,bm].some(Number.isNaN)) return 0;
  return Math.max(0,(bh*60+bm)-(ah*60+am));
}
function monthStats(month){
  const [yy,mm]=month.split('-').map(Number), days=new Date(yy,mm,0).getDate();
  const rows=Array.from({length:days},(_,i)=>({day:i+1,date:`${month}-${String(i+1).padStart(2,'0')}`,focus:0,planned:0,meet:0,done:0,routine:0}));
  const byDate=Object.fromEntries(rows.map(r=>[r.date,r]));
  (S.time_entries||[]).forEach(e=>{ const d=String(e.started_at||'').slice(0,10); if(byDate[d]) byDate[d].focus+=Number(e.duration_min||0); });
  (S.tasks||[]).forEach(t=>{
    const pd=t.planned_date||t.deadline||''; if(byDate[pd]) byDate[pd].planned+=Number(t.estimate_min||0);
    const cd=String(t.completed_at||'').slice(0,10); if(byDate[cd]) byDate[cd].done+=1;
  });
  (S.meetings||[]).forEach(m=>meetingOccurrences(m).forEach(d=>{ if(byDate[d]) byDate[d].meet+=minsBetween(m.start_time||m.meeting_time,m.end_time); }));
  (S.daily_tasks||[]).forEach(x=>{ if(x.done&&byDate[x.task_date]) byDate[x.task_date].routine+=1; });
  return rows;
}
function sumRows(rows,k){ return rows.reduce((s,r)=>s+Number(r[k]||0),0); }
function fmtHours(min){ return (min/60).toFixed(min>=600?0:1)+'h'; }
function monthlySvg(rows){
  const W=980,H=330,L=42,R=16,T=20,B=38,innerW=W-L-R,innerH=H-T-B;
  const max=Math.max(60,...rows.map(r=>Math.max(r.focus,r.planned,r.meet)));
  const x=i=>L+(i+.5)*innerW/rows.length, y=v=>T+innerH-(v/max)*innerH;
  const bw=Math.max(3,innerW/rows.length*.34);
  let s=`<svg class="month-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Monthly productivity chart">`;
  [0,.25,.5,.75,1].forEach(p=>{const yy=T+innerH*(1-p),v=Math.round(max*p);s+=`<line x1="${L}" y1="${yy}" x2="${W-R}" y2="${yy}" stroke="var(--line)"/><text x="${L-7}" y="${yy+4}" text-anchor="end" font-size="10" fill="var(--dim)">${v}</text>`});
  rows.forEach((r,i)=>{const xx=x(i); const hf=Math.max(0,T+innerH-y(r.focus)); const hm=Math.max(0,T+innerH-y(r.meet));
    s+=`<rect x="${xx-bw-.5}" y="${y(r.focus)}" width="${bw}" height="${hf}" rx="2" fill="var(--acc)"><title>Day ${r.day}: ${r.focus} focus min</title></rect>`;
    s+=`<rect x="${xx+.5}" y="${y(r.meet)}" width="${bw}" height="${hm}" rx="2" fill="var(--teal)" opacity=".75"><title>Day ${r.day}: ${r.meet} meeting min</title></rect>`;
    if(i%Math.ceil(rows.length/10)===0||i===rows.length-1) s+=`<text x="${xx}" y="${H-12}" text-anchor="middle" font-size="10" fill="var(--dim)">${r.day}</text>`;
  });
  const pts=rows.map((r,i)=>`${x(i)},${y(r.planned)}`).join(' ');
  s+=`<polyline points="${pts}" fill="none" stroke="var(--amber)" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>`;
  rows.forEach((r,i)=>{if(r.planned>0)s+=`<circle cx="${x(i)}" cy="${y(r.planned)}" r="2.5" fill="var(--amber)"><title>Day ${r.day}: ${r.planned} planned min</title></circle>`});
  return s+'</svg>';
}
function activitySvg(rows){
  const W=980,H=220,L=38,R=12,T=15,B=34,innerW=W-L-R,innerH=H-T-B;
  const max=Math.max(1,...rows.map(r=>r.done+r.routine)); const step=innerW/rows.length,bw=Math.max(3,step*.54);
  let s=`<svg class="month-chart" style="min-height:200px" viewBox="0 0 ${W} ${H}">`;
  rows.forEach((r,i)=>{const xx=L+i*step+(step-bw)/2;const vd=r.done,vr=r.routine;const hd=vd/max*innerH,hr=vr/max*innerH;
    s+=`<rect x="${xx}" y="${T+innerH-hd}" width="${bw}" height="${hd}" rx="2" fill="var(--green)"><title>Day ${r.day}: ${vd} completed tasks</title></rect>`;
    s+=`<rect x="${xx}" y="${T+innerH-hd-hr}" width="${bw}" height="${hr}" rx="2" fill="var(--pink)" opacity=".72"><title>Day ${r.day}: ${vr} completed routines</title></rect>`;
    if(i%Math.ceil(rows.length/10)===0||i===rows.length-1)s+=`<text x="${xx+bw/2}" y="${H-10}" text-anchor="middle" font-size="10" fill="var(--dim)">${r.day}</text>`;
  }); return s+'</svg>';
}
function setAnalyticsMonth(v){ANMONTH=v;localStorage.setItem('m2_anmonth',v);render();}
function rAnalytics(el){
  const rows=monthStats(ANMONTH),focus=sumRows(rows,'focus'),planned=sumRows(rows,'planned'),meet=sumRows(rows,'meet'),done=sumRows(rows,'done'),routine=sumRows(rows,'routine');
  const tracked=focus+meet, variance=planned?Math.round((focus-planned)/planned*100):0;
  const best=rows.slice().sort((a,b)=>(b.focus+b.done*30+b.routine*15)-(a.focus+a.done*30+a.routine*15))[0];
  const avg=rows.length?Math.round(focus/rows.length):0;
  el.innerHTML=`<div class="chart-head" style="margin-bottom:16px"><div><h2 style="font-size:19px">Monthly Productivity</h2><div class="demo-note">Planned time, actual focus, meetings, completions and routines. Completion history is recorded precisely from v5 onward.</div></div><input type="month" value="${ANMONTH}" onchange="setAnalyticsMonth(this.value)" style="width:170px"></div>
  <div class="analytics-grid">
    <div class="metric-card"><div class="big">${fmtHours(focus)}</div><div class="sub">Focused work tracked</div></div>
    <div class="metric-card"><div class="big">${fmtHours(planned)}</div><div class="sub">Estimated / planned work</div></div>
    <div class="metric-card"><div class="big">${fmtHours(meet)}</div><div class="sub">Meeting time</div></div>
    <div class="metric-card"><div class="big">${done}</div><div class="sub">Tasks completed this month</div></div>
  </div>
  <div class="analytics-layout">
    <div style="display:grid;gap:16px">
      <section class="chart-card"><div class="chart-head"><h3>Time: plan vs reality</h3><div class="chart-legend"><span><i class="legend-dot" style="background:var(--acc)"></i>Focus</span><span><i class="legend-dot" style="background:var(--teal)"></i>Meetings</span><span><i class="legend-dot" style="background:var(--amber)"></i>Estimated</span></div></div>${monthlySvg(rows)}</section>
      <section class="chart-card"><div class="chart-head"><h3>Daily activity</h3><div class="chart-legend"><span><i class="legend-dot" style="background:var(--green)"></i>Completed tasks</span><span><i class="legend-dot" style="background:var(--pink)"></i>Routines</span></div></div>${activitySvg(rows)}</section>
    </div>
    <div style="display:grid;gap:16px">
      <section class="chart-card"><h3 style="font-size:14px;margin-bottom:12px">Month insights</h3><div class="insight-list">
        <div class="insight"><b>Tracked workload</b><span>${fmtHours(tracked)} across focused work + meetings.</span></div>
        <div class="insight"><b>Estimate variance</b><span>${planned?`${variance>0?'+':''}${variance}% actual focus vs planned estimates.`:'Add estimated minutes to tasks to compare plan vs reality.'}</span></div>
        <div class="insight"><b>Best activity day</b><span>${best&&best.focus+best.done+best.routine?`${fmtdy(best.date)} · ${best.focus} focus min · ${best.done} tasks done.`:'Not enough tracked activity yet.'}</span></div>
        <div class="insight"><b>Daily focus average</b><span>${avg} minutes/day across this calendar month.</span></div>
        <div class="insight"><b>Routine completions</b><span>${routine} completed daily-routine items.</span></div>
      </div></section>
      <section class="chart-card"><h3 style="font-size:14px;margin-bottom:12px">Workload planner</h3>${workloadPlannerHtml()}</section>
    </div>
  </div>`;
}
function workloadPlannerHtml(){
  const today=iso(new Date()), tasks=(S.tasks||[]).filter(t=>t.status!=='Done'&&(t.planned_date===today||(!t.planned_date&&t.deadline===today)));
  const planned=tasks.reduce((s,t)=>s+Number(t.estimate_min||0),0), cap=480, pct=Math.min(100,Math.round(planned/cap*100));
  return `<div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:8px"><span>Today planned</span><b>${fmtDur(planned)} / 8h</b></div><div class="planner-bar"><i style="width:${pct}%"></i></div><div class="demo-note" style="margin-top:10px">${planned>cap?'Over capacity. Consider moving lower-priority work.':planned?`${cap-planned} minutes remain in an 8-hour capacity.`:'Schedule tasks with a planned day + estimate to use workload planning.'}</div>`;
}

function matrixCard(title,help,tasks,accent){
  return `<section class="matrix-q"><div style="height:3px;border-radius:99px;background:${accent};margin-bottom:12px"></div><h3>${title}</h3><div class="qhelp">${help}</div>${tasks.length?tasks.slice(0,14).map(t=>`<div class="matrix-task" onclick="editTask(S.tasks.find(x=>x.id==${t.id}))"><div style="font-size:12px;font-weight:650">${esc(t.title)}</div><div class="demo-note">${esc(projName(t.project_id)||t.task_type||'Task')}${t.deadline?' · '+fmtd(t.deadline):''}${t.estimate_min?' · ~'+fmtDur(t.estimate_min):''}</div></div>`).join(''):'<div class="empty" style="padding:24px 8px">Nothing here</div>'}</section>`;
}
function rMatrix(el){
  const tasks=(S.tasks||[]).filter(t=>t.status!=='Done'), urgent=t=>t.deadline&&daysTo(t.deadline)<=3, important=t=>t.priority==='High';
  const q1=tasks.filter(t=>urgent(t)&&important(t)),q2=tasks.filter(t=>!urgent(t)&&important(t)),q3=tasks.filter(t=>urgent(t)&&!important(t)),q4=tasks.filter(t=>!urgent(t)&&!important(t));
  el.innerHTML=`<div class="chart-head"><div><h2 style="font-size:19px">Priority Matrix</h2><div class="demo-note">Urgent = due within 3 days. Important = High priority. Click a task to edit it.</div></div><button class="btn pri" onclick="editTask()">+ New task</button></div><div class="matrix">${matrixCard('Do now','Urgent + important',q1,'var(--red)')}${matrixCard('Schedule','Important, not urgent',q2,'var(--acc)')}${matrixCard('Quick / delegate','Urgent, lower priority',q3,'var(--amber)')}${matrixCard('Backlog','Not urgent + lower priority',q4,'var(--dim)')}</div>`;
}

let FOCUS={timer:null,entryId:null,taskId:null,total:0,left:0,started:0,running:false};
function focusTaskOptions(){return (S.tasks||[]).filter(t=>t.status!=='Done').map(t=>`<option value="${t.id}">${esc(t.title)}</option>`).join('');}
function openFocusMode(){
  const ov=document.getElementById('focusovl'), p=document.getElementById('focuspanel');
  const opts=focusTaskOptions();
  p.innerHTML=`<div style="display:flex;justify-content:space-between;align-items:center"><div style="text-align:left"><div style="font-size:18px;font-weight:750">Focus / Zen</div><div class="demo-note">One task. One timer. No clutter.</div></div><button class="btn ghost" onclick="closeFocusMode()">Close</button></div>
    <div style="display:grid;grid-template-columns:1fr auto;gap:10px;margin:22px 0 10px"><select id="focusTaskSel">${opts||'<option value="">Create a task first</option>'}</select><select id="focusMinutes"><option value="25">25 min</option><option value="50">50 min</option><option value="90">90 min</option></select></div>
    <div class="focus-ring" id="focusRing" style="--focus-pct:0%"><div class="focus-time" id="focusTime">25:00</div></div>
    <div class="focus-task" id="focusTaskName">Ready to focus</div><div class="focus-sub" id="focusSub">Your session is logged as actual task time.</div>
    <div class="focus-actions"><button class="btn pri" id="focusStart" onclick="startFocusSession()">Start focus</button><button class="btn ghost" onclick="toggleZenShell()">Toggle clean screen</button><button class="btn ghost" id="focusStop" onclick="stopFocusSession(false)" style="display:none">Finish session</button></div>`;
  ov.classList.add('show');
  const mins=document.getElementById('focusMinutes'); mins.onchange=()=>{if(!FOCUS.running) document.getElementById('focusTime').textContent=String(mins.value).padStart(2,'0')+':00';};
}
function closeFocusMode(){ if(FOCUS.running){toast('Finish the focus session before closing');return;} document.getElementById('focusovl').classList.remove('show'); document.body.classList.remove('zen-shell'); }
function toggleZenShell(){ document.body.classList.toggle('zen-shell'); toast(document.body.classList.contains('zen-shell')?'Clean screen on · Esc to exit':'Clean screen off'); }
async function startFocusSession(){
  if(FOCUS.running)return; const sel=document.getElementById('focusTaskSel'),taskId=Number(sel.value),mins=Number(document.getElementById('focusMinutes').value||25); if(!taskId){toast('Choose a task first');return;}
  const old=(S.time_entries||[]).find(e=>!e.ended_at); if(old){const dur=Math.max(1,Math.round((Date.now()-new Date(old.started_at).getTime())/60000)); await api('PUT','/api/time_entries/'+old.id,{ended_at:new Date().toISOString(),duration_min:dur});}
  const started=new Date().toISOString(), r=await api('POST','/api/time_entries',{task_id:taskId,started_at:started,ended_at:'',duration_min:0});
  FOCUS={timer:null,entryId:r.id,taskId,total:mins*60,left:mins*60,started:Date.now(),running:true}; document.body.classList.add('zen-shell');
  document.getElementById('focusStart').style.display='none';document.getElementById('focusStop').style.display='inline-flex'; document.getElementById('focusTaskName').textContent=((S.tasks||[]).find(t=>t.id==taskId)||{}).title||'Focus session';
  FOCUS.timer=setInterval(updateFocusClock,250); updateFocusClock();
}
function updateFocusClock(){
  if(!FOCUS.running)return; const elapsed=Math.floor((Date.now()-FOCUS.started)/1000); FOCUS.left=Math.max(0,FOCUS.total-elapsed); const m=Math.floor(FOCUS.left/60),s=FOCUS.left%60; const t=document.getElementById('focusTime'),r=document.getElementById('focusRing'); if(t)t.textContent=String(m).padStart(2,'0')+':'+String(s).padStart(2,'0'); if(r)r.style.setProperty('--focus-pct',Math.min(100,elapsed/FOCUS.total*100)+'%'); if(FOCUS.left<=0) stopFocusSession(true);
}
async function stopFocusSession(completed){
  if(!FOCUS.running)return; clearInterval(FOCUS.timer); const dur=Math.max(1,Math.round((Date.now()-FOCUS.started)/60000)); await api('PUT','/api/time_entries/'+FOCUS.entryId,{ended_at:new Date().toISOString(),duration_min:dur}); FOCUS.running=false; document.body.classList.remove('zen-shell'); document.getElementById('focusStop').style.display='none';document.getElementById('focusStart').style.display='inline-flex'; document.getElementById('focusSub').textContent=completed?'Session complete — saved to your analytics.':'Session finished — time saved.'; toast('Focus time saved'); await load();
}

function closeRawModal(){document.getElementById('ovl').classList.remove('show');}
function commandGo(fn){closeRawModal();setTimeout(fn,0);}
function openCommandCenter(){
  const ov=document.getElementById('ovl'),m=document.getElementById('modal');
  m.innerHTML=`<div style="display:flex;justify-content:space-between;align-items:center"><h3>Command Center</h3><button class="btn ghost" onclick="closeRawModal()">Esc</button></div><div class="cmd-grid">
  <button class="cmd-action" onclick="commandGo(()=>editTask())"><b>New task</b><span>Create + estimate work</span></button>
  <button class="cmd-action" onclick="commandGo(()=>editNoteMeta())"><b>New note</b><span>Capture an idea</span></button>
  <button class="cmd-action" onclick="commandGo(()=>editMeeting(null,iso(new Date())))"><b>New meeting</b><span>Add an event</span></button>
  <button class="cmd-action" onclick="commandGo(()=>openFocusMode())"><b>Focus / Zen</b><span>Start a timed session</span></button>
  <button class="cmd-action" onclick="commandGo(()=>openDataHealth())"><b>Data health</b><span>Audit + safe cleanup</span></button>
  <button class="cmd-action" onclick="commandGo(()=>toggleTheme())"><b>Switch theme</b><span>Aurora · Automne · Cyber</span></button></div>`; ov.classList.add('show');
}

async function openDataHealth(){
  let h; try{h=await api('GET','/api/data/health');}catch(e){toast('Could not read data health');return;}
  const ov=document.getElementById('ovl'),m=document.getElementById('modal'); const blanks=Object.values(h.blank_titles||{}).reduce((a,b)=>a+b,0);
  m.innerHTML=`<h3>Data Health</h3><div class="demo-note">Safe cleanup creates a database backup first. Duplicate-looking tasks are reported, not auto-deleted.</div><div class="health-grid">
    <div class="health-cell"><b>${h.orphan_time_entries||0}</b><span>orphan timer rows</span></div><div class="health-cell"><b>${h.duplicate_task_groups||0}</b><span>possible duplicate task groups</span></div><div class="health-cell"><b>${(h.duplicate_google_groups||0)+(h.duplicate_caldav_groups||0)}</b><span>calendar duplicate groups</span></div><div class="health-cell"><b>${blanks}</b><span>blank titles</span></div><div class="health-cell"><b>${h.stale_timers||0}</b><span>timers open &gt;24h</span></div><div class="health-cell"><b>${Object.values(h.counts||{}).reduce((a,b)=>a+b,0)}</b><span>rows across app tables</span></div></div>
    <div class="acts"><button class="btn ghost" onclick="closeRawModal()">Close</button><span class="sp"></span><button class="btn pri" onclick="runDataCleanup()">Backup + Safe Clean</button></div>`; ov.classList.add('show');
}
async function runDataCleanup(){
  const r=await api('POST','/api/data/cleanup',{}); if(!r.ok){toast(r.error||'Cleanup failed');return;} closeRawModal(); toast(`Cleaned safely · backup created`); await load();
}


let TASKQUICK='all';
function setTaskQuick(v){ TASKQUICK=v; render(); }
function taskQuickMatch(t){
  if(TASKQUICK==='all') return true;
  if(TASKQUICK==='done') return t.status==='Done';
  if(!t.deadline) return false;
  const d=daysTo(t.deadline);
  if(TASKQUICK==='today') return d===0 && t.status!=='Done';
  if(TASKQUICK==='week') return d>=0&&d<=7 && t.status!=='Done';
  if(TASKQUICK==='overdue') return d<0 && t.status!=='Done';
  return true;
}
function rBoard(el){
  const T=(S.tasks||[]).filter(t=>match(t.title+' '+t.description+' '+(t.tags||'')) &&
    (!PROJFILTER||t.project_id==PROJFILTER) && taskQuickMatch(t));
  let filter='';
  if(PROJFILTER){
    filter='<div style="margin-bottom:12px"><span class="chip" style="background:var(--accbg);color:var(--acc2)">'+
      'Project: '+esc(projName(PROJFILTER))+' <button onclick="PROJFILTER=0;render()" style="color:inherit;font-weight:700">✕</button></span></div>';
  }
  const quickLabels={all:'All',today:'Today',week:'This week',overdue:'Overdue',done:'Done'};
  const quickBtns='<div style="display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap">'+
    Object.keys(quickLabels).map(k=>'<button class="btn ghost'+(TASKQUICK===k?' on':'')+
      '" style="padding:5px 12px;font-size:12px" onclick="setTaskQuick(\''+k+'\')">'+quickLabels[k]+'</button>').join('')+'</div>';
  let h=quickBtns+filter+'<div id="board">';
  for(const st of STATUSES){
    const list=T.filter(t=>t.status===st).sort((a,b)=>{
      const pr={High:0,Normal:1,Low:2};
      if(pr[a.priority]!==pr[b.priority]) return pr[a.priority]-pr[b.priority];
      return (a.deadline||'9999')<(b.deadline||'9999')?-1:1;
    });
    h+='<div class="col" data-st="'+st+'"><div class="colhead">'+
       '<span class="dot" style="background:'+STATCOL[st]+'"></span>'+st+
       '<span class="n">'+list.length+'</span>'+
       '<button class="add" onclick="editTask({status:\''+st+'\'})">+</button></div>'+
       '<div class="collist" data-st="'+st+'">';
    for(const t of list){
      const d=t.deadline?daysTo(t.deadline):null;
      const dchip=t.deadline?'<span class="chip" style="background:'+
        (d<0?'var(--redbg);color:var(--red)':d<=3?'var(--amberbg);color:var(--amber)':'var(--panel3);color:var(--mut)')+
        '">⏱ '+fmtd(t.deadline)+(d<0?' · '+Math.abs(d)+'d late':'')+'</span>':'';
      const entries=(S.time_entries||[]).filter(e=>e.task_id==t.id);
      const open=entries.find(e=>!e.ended_at);
      const totalMin=entries.reduce((s,e)=>s+(e.ended_at?(e.duration_min||0):0),0);
      const sp=subtaskProgress(t.subtasks);
      const tags=taskTags(t);
      h+='<div class="task" draggable="true" data-id="'+t.id+'">'+
        '<div class="tt"><span class="dot" style="background:'+PRICOL[t.priority]+'"></span><span>'+esc(t.title)+'</span></div>'+
        (t.description?'<div class="desc">'+esc(t.description)+'</div>':'')+
        '<div class="meta">'+
        (t.project_id?'<span class="chip" style="background:color-mix(in srgb,'+projColor(t.project_id)+' 14%,transparent);color:'+projColor(t.project_id)+'">'+esc(projName(t.project_id))+'</span>':'')+
        '<span class="chip" style="background:var(--panel3);color:var(--mut)">'+esc(t.task_type)+'</span>'+
        (t.estimate_min?'<span class="chip" style="background:var(--accbg);color:var(--acc2)">~ '+fmtDur(t.estimate_min)+'</span>':'')+
        dchip+
        tags.map(tg=>'<span class="chip" style="background:var(--accbg);color:var(--acc2)">#'+esc(tg)+'</span>').join('')+
        '</div>'+
        (sp?'<div style="display:flex;align-items:center;gap:6px;margin:4px 0 0"><div class="pbar" style="max-width:70px"><i style="width:'+
          Math.round(100*sp.done/sp.total)+'%"></i></div><span style="font-size:11px;color:var(--mut)">'+sp.done+'/'+sp.total+' subtasks</span></div>':'')+
        '<div class="tmeta">'+
        '<button class="tbtn'+(open?' on':'')+'" onclick="event.stopPropagation();toggleTimer('+t.id+')" title="'+(open?'Stop timer':'Start timer')+'">'+(open?'⏸':'▶')+'</button>'+
        '<span class="ttime">'+(totalMin?fmtDur(totalMin):'no time logged')+(open?' · running…':'')+'</span>'+
        '</div></div>';
    }
    h+='</div></div>';
  }
  h+='</div>';
  el.innerHTML=h;
  el.querySelectorAll('.task').forEach(c=>{
    c.addEventListener('dragstart',e=>{ c.classList.add('drag'); e.dataTransfer.setData('text/plain',c.dataset.id); });
    c.addEventListener('dragend',()=>c.classList.remove('drag'));
    c.addEventListener('click',()=>editTask(S.tasks.find(t=>t.id==c.dataset.id)));
  });
  el.querySelectorAll('.col').forEach(col=>{
    col.addEventListener('dragover',e=>{ e.preventDefault(); col.classList.add('over'); });
    col.addEventListener('dragleave',()=>col.classList.remove('over'));
    col.addEventListener('drop',async e=>{
      e.preventDefault(); col.classList.remove('over');
      const id=e.dataTransfer.getData('text/plain'), st=col.dataset.st;
      const t=S.tasks.find(t=>t.id==id);
      if(t&&t.status!==st){ t.status=st; render(); await mutate('PUT','tasks',id,{status:st}); load(); }
    });
  });
}

function rProjects(el){
  const P=(S.projects||[]).filter(p=>match(p.title+' '+p.domain));
  let h='<div class="projgrid">';
  for(const p of P){
    const pt=(S.tasks||[]).filter(t=>t.project_id==p.id), dn=pt.filter(t=>t.status==='Done').length;
    const pc=pt.length?Math.round(100*dn/pt.length):0;
    const d=p.deadline?daysTo(p.deadline):null;
    h+='<div class="card proj" onclick="editProject(S.projects.find(x=>x.id=='+p.id+'))">'+
      '<div style="display:flex;gap:9px;align-items:center"><span class="dot" style="background:'+projColor(p.id)+'"></span>'+
      '<h4 style="flex:1">'+esc(p.title)+'</h4>'+
      '<span class="chip" style="background:var(--panel3);color:var(--mut)">'+esc(p.status)+'</span></div>'+
      (p.domain?'<div class="dom" style="margin-top:4px">'+esc(p.domain)+'</div>':'')+
      (p.description?'<div class="desc" style="font-size:12px;color:var(--mut);margin-top:8px">'+esc(p.description)+'</div>':'')+
      '<div style="display:flex;align-items:center;gap:10px;margin-top:14px"><div class="pbar"><i style="width:'+pc+'%"></i></div><span style="font-size:12px;color:var(--mut)">'+pc+'%</span></div>'+
      '<div class="stats"><span>'+dn+'/'+pt.length+' tasks</span>'+
      (p.deadline?'<span style="color:'+(d<0?'var(--red)':d<=14?'var(--amber)':'var(--mut)')+'">⏱ '+fmtdy(p.deadline)+'</span>':'')+
      '<span style="flex:1"></span>'+
      '<button class="btn ghost" style="padding:4px 10px;font-size:11.5px" onclick="event.stopPropagation();PROJFILTER='+p.id+';setView(\'board\')">Board →</button></div></div>';
  }
  h+='</div>'+(P.length?'':'<div class="empty">No projects — create one with + New</div>');
  el.innerHTML=h;
}

function meetingOccurrences(m){
  const out=[];
  if(!m.meeting_date) return out;
  if(m.recur_freq==='weekly'&&m.recur_until){
    let d=new Date(m.meeting_date+'T00:00:00');
    const until=new Date(m.recur_until+'T00:00:00');
    let guard=0;
    while(d<=until&&guard<520){ out.push(iso(d)); d.setDate(d.getDate()+7); guard++; }
    if(!out.length) out.push(m.meeting_date);
  } else out.push(m.meeting_date);
  return out;
}
function agendaItems(){
  const items=[];
  (S.meetings||[]).forEach(m=>{ if(!m.meeting_date) return;
    meetingOccurrences(m).forEach(ds=>{
      items.push({date:ds,time:m.start_time||m.meeting_time||'',end:m.end_time||'',
        title:(ds!==m.meeting_date?'↻ ':'')+m.title,kind:'meeting',loc:m.location,src:m});
    });
  });
  (S.tasks||[]).forEach(t=>{ if(t.deadline&&t.status!=='Done') items.push({date:t.deadline,time:'',title:t.title,kind:'deadline',src:t}); });
  (S.milestones||[]).forEach(ms=>{ if(ms.milestone_date&&!ms.done) items.push({date:ms.milestone_date,time:'',title:ms.title,kind:'milestone',src:ms}); });
  (S.projects||[]).forEach(p=>{ if(p.deadline&&p.status!=='Done') items.push({date:p.deadline,time:'',title:p.title,kind:'project',src:p}); });
  return items.sort((a,b)=>a.date===b.date?(a.time<b.time?-1:1):(a.date<b.date?-1:1));
}
const KINDSTYLE={meeting:'background:var(--accbg);color:var(--acc2)',deadline:'background:var(--redbg);color:var(--red)',
  milestone:'background:var(--amberbg);color:var(--amber)',project:'background:var(--tealbg);color:var(--teal)'};
const KINDDOT={meeting:'var(--acc2)',deadline:'var(--red)',milestone:'var(--amber)',project:'var(--teal)'};
function openItem(it){ if(it.kind==='meeting') editMeeting(it.src); else if(it.kind==='deadline') editTask(it.src); else if(it.kind==='milestone') editMilestone(it.src); else editProject(it.src); }
let AGITEMS=[];
function rAgenda(el){
  AGITEMS=agendaItems();
  const byDate={}; AGITEMS.forEach((it,ix)=>{ (byDate[it.date]=byDate[it.date]||[]).push(ix); });
  const mn=AGDATE.toLocaleDateString('en-US',{month:'long',year:'numeric'});
  let h='<div id="aghead"><span id="agtitle">'+mn+'</span>'+
    '<button class="btn ghost" onclick="agNav(-1)">‹</button>'+
    '<button class="btn ghost" onclick="AGDATE=new Date();AGSEL=iso(new Date());render()">Today</button>'+
    '<button class="btn ghost" onclick="agNav(1)">›</button><span style="flex:1"></span>'+
    '<button class="fintab'+(AGMODE==='month'?' on':'')+'" onclick="agMode(\'month\')">Month</button>'+
    '<button class="fintab'+(AGMODE==='week'?' on':'')+'" onclick="agMode(\'week\')">Week</button>'+
    '<button class="btn ghost" onclick="editMilestone(null,AGSEL)">+ Milestone</button>'+
    '<button class="btn pri" onclick="editMeeting(null,AGSEL)">+ Event</button></div>';
  h+='<div style="display:flex;gap:14px;margin-bottom:12px;font-size:11.5px;color:var(--mut)">'+
    ['meeting','deadline','milestone','project'].map(k=>'<span class="chip" style="'+KINDSTYLE[k]+'">'+k+'</span>').join('')+'</div>';
  if(AGMODE==='month') h+=agMonth(byDate); else h+=agWeek(byDate);
  h+='<div style="margin-top:20px" class="panel"><h3 class="sec">'+fmtdy(AGSEL)+'</h3><div id="agday">'+agDayList(byDate[AGSEL]||[])+'</div></div>';
  el.innerHTML=h;
}
function agDayList(ixs){
  if(!ixs.length) return '<div class="empty" style="padding:16px">Nothing scheduled — click + Event to add</div>';
  return ixs.map(ix=>{ const it=AGITEMS[ix];
    return '<div class="row" onclick="openItem(AGITEMS['+ix+'])">'+
      '<span class="chip" style="'+KINDSTYLE[it.kind]+'">'+it.kind+'</span>'+
      '<span class="t">'+esc(it.title)+'</span>'+
      '<span class="d">'+esc(it.time?it.time+(it.end?'–'+it.end:''):'')+(it.loc?' · '+esc(it.loc):'')+'</span></div>';
  }).join('');
}
function agNav(dir){
  if(AGMODE==='month') AGDATE.setMonth(AGDATE.getMonth()+dir);
  else AGDATE.setDate(AGDATE.getDate()+7*dir);
  render();
}
function agMode(m){ AGMODE=m; localStorage.setItem('m2agmode',m); render(); }
function agMonth(byDate){
  const y=AGDATE.getFullYear(), m=AGDATE.getMonth(), today=iso(new Date());
  const first=new Date(y,m,1); let start=new Date(first); start.setDate(1-(first.getDay()+6)%7);
  let h='<div class="aggrid">'+['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map(d=>'<div class="agdow">'+d+'</div>').join('');
  const cur=new Date(start);
  for(let i=0;i<42;i++){
    const ds=iso(cur), ixs=byDate[ds]||[], out=cur.getMonth()!==m;
    h+='<div class="agcell'+(out?' out':'')+(ds===today?' today':'')+(ds===AGSEL?' sel':'')+'" onclick="AGSEL=\''+ds+'\';render()">'+
      '<div class="dn">'+cur.getDate()+'</div>'+
      ixs.slice(0,3).map(ix=>{ const it=AGITEMS[ix];
        return '<div class="agev" style="'+KINDSTYLE[it.kind]+'">'+(it.time?it.time+' ':'')+esc(it.title)+'</div>'; }).join('')+
      (ixs.length>3?'<div class="agmore">+'+(ixs.length-3)+' more</div>':'')+
      '<div class="agdots">'+ixs.slice(0,6).map(ix=>'<span class="dot" style="width:5px;height:5px;background:'+KINDDOT[AGITEMS[ix].kind]+'"></span>').join('')+'</div>'+
      '</div>';
    cur.setDate(cur.getDate()+1);
    if(i>=34 && cur.getMonth()!==m && cur.getDay()===1) break;
  }
  return h+'</div>';
}
function agWeek(byDate){
  const start=new Date(AGDATE); start.setDate(start.getDate()-(start.getDay()+6)%7);
  const today=iso(new Date());
  let h='<div class="agweek">';
  for(let i=0;i<7;i++){
    const d=new Date(start); d.setDate(d.getDate()+i); const ds=iso(d), ixs=byDate[ds]||[];
    h+='<div class="agwcol'+(ds===today?' today':'')+'" onclick="AGSEL=\''+ds+'\';render()">'+
      '<h5>'+d.toLocaleDateString('en-US',{weekday:'short',day:'numeric'})+'</h5>'+
      ixs.map(ix=>{ const it=AGITEMS[ix];
        return '<div class="agwev" style="'+KINDSTYLE[it.kind]+'" onclick="event.stopPropagation();openItem(AGITEMS['+ix+'])">'+
          (it.time?'<b>'+it.time+(it.end?'–'+it.end:'')+'</b>':'')+esc(it.title)+'</div>'; }).join('')+
      '</div>';
  }
  return h+'</div>';
}

function rDaily(el){
  const D=(S.daily_tasks||[]).filter(d=>d.task_date===DAILYDATE)
    .sort((a,b)=>(a.task_time||'99:99').localeCompare(b.task_time||'99:99'));
  const done=D.filter(d=>d.done).length;
  let h='<div class="dailywrap">'+
    '<div style="display:flex;align-items:center;gap:12px;margin-bottom:18px">'+
    '<input type="date" value="'+DAILYDATE+'" onchange="DAILYDATE=this.value;render()">'+
    '<div class="pbar"><i style="width:'+(D.length?Math.round(100*done/D.length):0)+'%"></i></div>'+
    '<span style="font-size:12.5px;color:var(--mut)">'+done+'/'+D.length+'</span>'+
    '<button class="btn pri" onclick="editDaily()">+ Add</button></div>';
  for(const cat of DAILY_CATS){
    const list=D.filter(d=>d.category===cat);
    if(!list.length) continue;
    h+='<div class="dcat"><h3 class="sec">'+cat+'</h3>'+list.map(d=>
      '<div class="drow'+(d.done?' done':'')+'">'+
      '<button class="chk'+(d.done?' on':'')+'" onclick="toggleDaily('+d.id+','+(d.done?0:1)+')">'+(d.done?'✓':'')+'</button>'+
      (d.task_time?'<span class="chip timerange">'+esc(d.task_time)+
        (d.task_time_end?'<i class="tarrow"></i>'+esc(d.task_time_end):'')+'</span>':'')+
      '<span class="t" style="flex:1;cursor:pointer" onclick="editDaily(S.daily_tasks.find(x=>x.id=='+d.id+'))">'+esc(d.title)+'</span>'+
      '<button style="color:var(--dim)" onclick="del(\'daily_tasks\','+d.id+')">✕</button></div>').join('')+'</div>';
  }
  if(!D.length) h+='<div class="empty">No items for this day — add your routine</div>';
  h+='</div>';
  el.innerHTML=h;
}
async function toggleDaily(id,v){ const d=(S.daily_tasks||[]).find(x=>x.id==id); if(d){d.done=v; render();} await mutate('PUT','daily_tasks',id,{done:v}); load(); }
function editDaily(d){
  d=d||{};
  modal(d.id?'Edit daily item':'New daily item',[
    {k:'title',label:'Title'},
    {k:'category',label:'Category',type:'select',options:DAILY_CATS,def:'Personal',half:true},
    {k:'task_date',label:'Date',type:'date',def:DAILYDATE,half:true},
    {k:'task_time',label:'Start time',type:'time',half:true},
    {k:'task_time_end',label:'End time',type:'time',half:true},
  ],d,o=>save('daily_tasks',o,d.id).then(()=>toast('Saved')),
  d.id?()=>del('daily_tasks',d.id).then(()=>toast('Deleted')):null);
}

function toggleNoteCat(cat){
  const i=NOTECATS_COLLAPSED.indexOf(cat);
  if(i>=0) NOTECATS_COLLAPSED.splice(i,1); else NOTECATS_COLLAPSED.push(cat);
  localStorage.setItem('m2_notecats_collapsed', JSON.stringify(NOTECATS_COLLAPSED));
  render();
}
async function quickAddToCategory(cat){
  NOTECATDEFAULT=cat; localStorage.setItem('m2_notecat_default',cat);
  const i=NOTECATS_COLLAPSED.indexOf(cat);
  if(i>=0){ NOTECATS_COLLAPSED.splice(i,1); localStorage.setItem('m2_notecats_collapsed', JSON.stringify(NOTECATS_COLLAPSED)); }
  const r=await mutate('POST','notes',null,{title:'Untitled',content:'',tags:'',project_id:'',category:cat});
  NOTESEL=r.id;
  await load();
}
async function moveNoteCategory(sel){
  const id=+sel.dataset.id, cat=sel.value;
  sel.value='';
  if(!cat) return;
  await mutate('PUT','notes',id,{category:cat});
  await load();
  toast('Moved to '+cat);
}
function extractWikiLinks(text){
  const re=/\[\[([^\]]+)\]\]/g; const out=[]; let m;
  while((m=re.exec(text||''))) out.push(m[1].trim());
  return [...new Set(out)].filter(Boolean);
}
function findNoteByTitle(title){
  return (S.notes||[]).find(n=>String(n.title||'').toLowerCase()===String(title||'').toLowerCase());
}
function noteBacklinks(id){
  const n=(S.notes||[]).find(x=>x.id==id); if(!n) return [];
  return (S.notes||[]).filter(o=>o.id!=id && extractWikiLinks(o.content).some(t=>t.toLowerCase()===String(n.title||'').toLowerCase()));
}
function renderNoteLinks(sel){
  const links=extractWikiLinks(sel.content), back=noteBacklinks(sel.id);
  if(!links.length && !back.length) return '';
  let h='<div style="display:flex;flex-wrap:wrap;gap:14px;padding:10px 2px;font-size:12px">';
  if(links.length){
    h+='<div><span style="color:var(--mut)">Links → </span>'+links.map(t=>{
      const target=findNoteByTitle(t);
      return target
        ? '<span class="chip" style="background:var(--accbg);color:var(--acc2);cursor:pointer" onclick="clearTimeout(_compileTimer);NOTESEL='+target.id+';render()">'+esc(t)+'</span>'
        : '<span class="chip" style="background:var(--panel3);color:var(--mut)" title="No note with this title yet">'+esc(t)+' ✧</span>';
    }).join(' ')+'</div>';
  }
  if(back.length){
    h+='<div><span style="color:var(--mut)">Linked from ← </span>'+back.map(n=>
      '<span class="chip" style="background:var(--panel3);color:var(--mut);cursor:pointer" onclick="clearTimeout(_compileTimer);NOTESEL='+n.id+';render()">'+esc(n.title)+'</span>'
    ).join(' ')+'</div>';
  }
  h+='</div>';
  return h;
}
function openNoteGraph(){
  const N=S.notes||[];
  const n=N.length;
  const cx=340,cy=300,r=Math.min(240,60+n*8);
  const pos=N.map((note,i)=>({note,x:cx+r*Math.cos(2*Math.PI*i/Math.max(1,n)),y:cy+r*Math.sin(2*Math.PI*i/Math.max(1,n))}));
  const byId={}; pos.forEach(p=>byId[p.note.id]=p);
  let edges='';
  N.forEach(note=>{
    extractWikiLinks(note.content).forEach(t=>{
      const target=findNoteByTitle(t);
      if(target && byId[note.id] && byId[target.id] && note.id!=target.id){
        const a=byId[note.id], b=byId[target.id];
        edges+='<line x1="'+a.x.toFixed(1)+'" y1="'+a.y.toFixed(1)+'" x2="'+b.x.toFixed(1)+'" y2="'+b.y.toFixed(1)+'" stroke="var(--line2)" stroke-width="1.4"/>';
      }
    });
  });
  const nodes=pos.map(p=>
    '<g class="gnode" style="cursor:pointer" onclick="closeNoteGraph();clearTimeout(_compileTimer);NOTESEL='+p.note.id+';render()">'+
      '<circle cx="'+p.x.toFixed(1)+'" cy="'+p.y.toFixed(1)+'" r="8" fill="var(--acc)"/>'+
      '<text x="'+p.x.toFixed(1)+'" y="'+(p.y-13).toFixed(1)+'" text-anchor="middle" font-size="11" fill="var(--txt)">'+esc(p.note.title)+'</text>'+
    '</g>').join('');
  const W=cx*2, H=cy*2;
  const svg='<svg viewBox="0 0 '+W+' '+H+'" width="100%" height="620" style="max-width:900px">'+edges+nodes+'</svg>';
  const el=document.getElementById('graphovl');
  el.innerHTML='<div class="card" style="max-width:940px;margin:0 auto;padding:20px">'+
    '<div style="display:flex;align-items:center;gap:10px;margin-bottom:8px"><h3 style="flex:1">Note graph</h3>'+
    '<button class="btn ghost" onclick="closeNoteGraph()">Close</button></div>'+
    (n?svg:'<div class="empty">No notes yet</div>')+'</div>';
  el.classList.add('show');
}
function closeNoteGraph(){ document.getElementById('graphovl').classList.remove('show'); }

function rNotes(el){
  const N=(S.notes||[]).filter(n=>match(n.title+' '+n.tags+' '+n.content))
    .sort((a,b)=>(b.updated_at||'')<(a.updated_at||'')?-1:1);
  if(NOTESEL && !N.find(n=>n.id==NOTESEL)) NOTESEL=0;
  const sel=N.find(n=>n.id==NOTESEL);
  if(sel) NOTECATDEFAULT=NOTE_CATS.includes(sel.category)?sel.category:NOTECATDEFAULT;

  const searching=!!Q;
  const byCat={}; NOTE_CATS.forEach(c=>byCat[c]=[]);
  N.forEach(n=>{ const c=NOTE_CATS.includes(n.category)?n.category:'New ideas'; byCat[c].push(n); });

  let listHtml=NOTE_CATS.map(cat=>{
    const notes=byCat[cat];
    const collapsed=!searching && NOTECATS_COLLAPSED.includes(cat);
    const others=NOTE_CATS.filter(c=>c!==cat);
    return '<div class="notecat'+(collapsed?' collapsed':'')+'">'+
      '<div class="notecathead" onclick="toggleNoteCat(\''+cat+'\')">'+
        '<span class="chev">▾</span><span class="cname">'+esc(cat)+'</span>'+
        '<span class="ccount">'+notes.length+'</span>'+
        '<span class="cadd" title="New note in '+esc(cat)+'" onclick="event.stopPropagation();quickAddToCategory(\''+cat+'\')">+</span>'+
      '</div>'+
      '<div class="notecat-notes">'+
        (notes.length?notes.map(n=>
          '<div class="noteitem'+(n.id==NOTESEL?' on':'')+'" onclick="clearTimeout(_compileTimer);NOTESEL='+n.id+';render()">'+
            '<span class="nt">'+esc(n.title)+'</span>'+
            '<select class="notemove" data-id="'+n.id+'" title="Move to…" onclick="event.stopPropagation()" onchange="moveNoteCategory(this)">'+
              '<option value="" selected>⋯</option>'+
              others.map(c=>'<option value="'+esc(c)+'">'+esc(c)+'</option>').join('')+
            '</select>'+
          '</div>').join('')
          :'<div class="notecat-empty">No notes</div>')+
      '</div></div>';
  }).join('');

  let h='<div id="noteswrap"><div class="notesidebar">'+
    '<div style="padding:4px 4px 8px"><button class="btn ghost" style="width:100%" onclick="openNoteGraph()">🕸 Graph</button></div>'+
    '<div id="notelist">'+listHtml+'</div></div>';
  if(sel){
    const noteMode=getNoteMode(sel.id);
    h+='<div id="noteedit" class="card" style="padding:16px">'+
      '<div style="display:flex;gap:10px;align-items:center">'+
      '<h4 style="flex:1;font-size:15px">'+esc(sel.title)+'</h4>'+
      (sel.tags?'<span class="chip" style="background:var(--accbg);color:var(--acc2)">'+esc(sel.tags)+'</span>':'')+
      '<span class="chip" style="background:var(--panel3);color:var(--mut)">'+esc(sel.category||'New ideas')+'</span>'+
      (sel.note_date?'<span class="chip" style="background:var(--panel3);color:var(--mut)">📅 '+fmtdy(sel.note_date)+'</span>':'')+
      (noteMode==='latex'?('<label style="font-size:11.5px;color:var(--mut);display:flex;align-items:center;gap:5px;cursor:pointer;white-space:nowrap">'+
      '<input type="checkbox" id="gcToggle" onchange="localStorage.setItem(\'m2_gc_enabled\',this.checked?\'1\':\'0\')" '+
      (localStorage.getItem('m2_gc_enabled')!=='0'?'checked':'')+'> Auto-correct</label>'):'')+
      '<button class="btn ghost notemodebtn" title="Switch between LaTeX source and a Word-style rich text editor" onclick="toggleNoteMode('+sel.id+')">'+
      (noteMode==='word'?'{ } LaTeX mode':'📝 Word mode')+'</button>'+
      '<button class="btn ghost" onclick="editNoteMeta(S.notes.find(n=>n.id=='+sel.id+'))">Rename / tags</button></div>'+
      '<div class="notetoolbar">'+NOTE_TOOLS.map((t,i)=>
        t.sep?'<i class="tbsep"></i>':
        '<button type="button" class="'+(t.cls||'')+'" title="'+esc(t.title)+'" onclick="noteToolbarClick('+sel.id+','+i+')">'+t.label+'</button>').join('')+
        '<span style="flex:1"></span>'+
        '</div>'+
      '<div class="notesplit" id="notesplit">'+
      (noteMode==='word'
        ? '<div id="notebody" contenteditable="true" dir="auto" class="notebody-word" oninput="onNoteWordInput('+sel.id+')">'+latexToHtml(sel.content||'')+'</div>'
        : '<textarea id="notebody" dir="auto" placeholder="Write in Markdown or LaTeX…" oninput="onNoteInput('+sel.id+')">'+esc(sel.content||'')+'</textarea>')+
      '<div class="splith" id="splith" title="Drag to resize" onmousedown="startSplitDrag(event)"></div>'+
      '<div id="pdfpane" class="pdfpane"><div class="empty">Compiling live as you type…</div></div>'+
      '</div>'+
      renderNoteLinks(sel)+
      '<div style="display:flex;gap:8px;align-items:center"><span id="noteupdated" style="font-size:11.5px;color:var(--dim)">Updated '+esc((sel.updated_at||'').slice(0,16).replace('T',' '))+'</span>'+
      '<span id="notestatus" style="font-size:11.5px;color:var(--dim)"></span>'+
      '<span style="flex:1"></span>'+
      '<button class="btn ghost" onclick="openHandwrite('+sel.id+')">🖋 Handwrite note</button>'+
      '<button class="btn ghost" onclick="downloadNotePdf(\''+esc(sel.title)+'\')">⤓ Download PDF</button>'+
      '<button class="btn ghost" onclick="compileNotePdf('+sel.id+',true)">📄 Compile now</button>'+
      '<button class="btn pri" onclick="saveNote('+sel.id+')">Save note</button></div></div>';
  } else h+='<div class="card empty" style="align-self:start;justify-self:stretch;padding:40px 10px">Select a note on the left, or create one with a category\'s + button (or + New above)</div>';
  h+='</div>';
  el.innerHTML=h;
  if(sel){
    compileNotePdf(sel.id,true);
    const ta=document.getElementById('notebody');
    const savedW=parseInt(localStorage.getItem('m2_split_w')||'0',10);
    if(ta && ta.tagName==='TEXTAREA' && savedW>100) ta.style.flex='0 0 '+savedW+'px';
  }
}

let _splitDragging=false;
function startSplitDrag(e){
  _splitDragging=true;
  document.body.style.userSelect='none';
  const h=document.getElementById('splith'); if(h) h.classList.add('active');
  e.preventDefault();
}
window.addEventListener('mousemove',e=>{
  if(!_splitDragging) return;
  const wrap=document.getElementById('notesplit'), ta=document.getElementById('notebody');
  if(!wrap||!ta||ta.tagName!=='TEXTAREA') return;
  const rect=wrap.getBoundingClientRect();
  let w=e.clientX-rect.left;
  w=Math.max(220,Math.min(w,rect.width-260));
  ta.style.flex='0 0 '+w+'px';
});
window.addEventListener('mouseup',()=>{
  if(!_splitDragging) return;
  _splitDragging=false;
  document.body.style.userSelect='';
  const h=document.getElementById('splith'); if(h) h.classList.remove('active');
  const ta=document.getElementById('notebody');
  if(ta && ta.tagName==='TEXTAREA' && ta.style.flex){
    const w=parseInt(ta.style.flex.replace('0 0 ',''),10);
    if(w) localStorage.setItem('m2_split_w', String(w));
  }
});

function autoCloseBegin(ta){
  const pos=ta.selectionStart;
  if(pos!==ta.selectionEnd) return;
  const before=ta.value.slice(0,pos);
  const m=before.match(/\\begin\{([a-zA-Z*]+)\}$/);
  if(!m) return;
  const env=m[1];
  const after=ta.value.slice(pos);
  if(/^\s*\n\s*\\end\{/.test(after)) return;
  const insertion='\n\n\\end{'+env+'}';
  ta.value=before+insertion+after;
  const newPos=before.length+1;
  ta.selectionStart=ta.selectionEnd=newPos;
}

async function saveNote(id){
  const v=getNoteBodyLatex(id);
  await mutate('PUT','notes',id,{content:v});
  toast('Note saved');
  await load();
}

const GC_TYPOS = {
  teh:'the', adn:'and', wich:'which', alot:'a lot', recieve:'receive', seperate:'separate',
  occured:'occurred', definately:'definitely', goverment:'government', untill:'until',
  begining:'beginning', neccessary:'necessary', accomodate:'accommodate', wether:'whether',
  becuase:'because', thier:'their', freind:'friend', arguement:'argument', enviroment:'environment',
  concious:'conscious', tommorow:'tomorrow', existance:'existence', independant:'independent',
  meme:'même', deja:'déjà', tres:'très', apres:'après'
};
function gcFixSegment(text){
  let t=text;
  t=t.replace(/[ \t]{2,}/g,' ');
  t=t.replace(/ +([,.])/g,'$1');
  t=t.replace(/([,.;:!?])(?=[A-Za-zÀ-ÿ])/g,'$1 ');
  t=t.replace(/([!?,;:])\1+/g,'$1');
  t=t.replace(/\.{4,}/g,'...');
  t=t.replace(/\b(\w+)([ \t]+\1)+\b/gi,'$1');
  t=t.replace(/\b[a-zA-Zà-ÿ]+\b/g, w=>{
    const fix=GC_TYPOS[w.toLowerCase()];
    if(!fix) return w;
    return (w[0]===w[0].toUpperCase()) ? fix[0].toUpperCase()+fix.slice(1) : fix;
  });
  return t;
}
function gcTokenize(text){
  const re=/\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\$[^$\n]+?\$|\\\([\s\S]+?\\\)/g;
  const out=[]; let last=0, m;
  while((m=re.exec(text))){
    if(m.index>last) out.push({type:'text',raw:text.slice(last,m.index)});
    out.push({type:'math',raw:m[0]});
    last=re.lastIndex;
  }
  if(last<text.length) out.push({type:'text',raw:text.slice(last)});
  return out;
}
function gcFixLine(line){
  const tokens=gcTokenize(line);
  let atStart=true;
  const parts=tokens.map(t=>{
    if(t.type==='math') return t.raw;
    const seg=gcFixSegment(t.raw);
    let result='', i=0;
    while(i<seg.length){
      if(atStart){
        let j=i;
        while(j<seg.length && /\s/.test(seg[j])) j++;
        result+=seg.slice(i,j);
        if(j<seg.length){
          const ch=seg[j];
          result += /[a-zà-ÿ]/.test(ch) ? ch.toUpperCase() : ch;
          i=j+1; atStart=false;
        } else i=j;
        continue;
      }
      const ch=seg[i];
      result+=ch;
      if('.!?'.includes(ch)) atStart=true;
      else if(!/\s/.test(ch)) atStart=false;
      i++;
    }
    return result;
  });
  return parts.join('').replace(/[ \t]+$/,'');
}
function gcFixText(full){
  return full.split('\n').map(line=>/^\s*\\/.test(line) ? line : gcFixLine(line)).join('\n');
}
function gcApply(ta){
  const before=ta.value, after=gcFixText(before);
  if(after===before) return false;
  const pos=ta.selectionStart;
  let prefix=0; const maxP=Math.min(before.length, after.length);
  while(prefix<maxP && before[prefix].toLowerCase()===after[prefix].toLowerCase()) prefix++;
  let suffix=0; const maxS=Math.min(before.length-prefix, after.length-prefix);
  while(suffix<maxS && before[before.length-1-suffix].toLowerCase()===after[after.length-1-suffix].toLowerCase()) suffix++;
  let newPos;
  if(pos<=prefix) newPos=pos;
  else if(before.length-pos<=suffix) newPos=after.length-(before.length-pos);
  else newPos=prefix;
  ta.value=after;
  ta.selectionStart=ta.selectionEnd=Math.max(0,Math.min(newPos, after.length));
  return true;
}
let _gcTimer=null;
function onNoteInput(id){
  const ta=document.getElementById('notebody');
  if(ta && ta.tagName==='TEXTAREA') autoCloseBegin(ta);
  const s=document.getElementById('notestatus');
  if(s) s.textContent='Unsaved changes…';
  clearTimeout(_compileTimer);
  _compileTimer=setTimeout(()=>compileNotePdf(id,false), 1500);
  if(localStorage.getItem('m2_gc_enabled')!=='0'){
    clearTimeout(_gcTimer);
    _gcTimer=setTimeout(()=>{
      const ta2=document.getElementById('notebody');
      if(ta2 && ta2.tagName==='TEXTAREA' && document.activeElement===ta2 && gcApply(ta2)){
        silentSaveNote(id);
        if(s) s.textContent='Auto-corrected · saved';
      }
    }, 2500);
  }
}
function onNoteWordInput(id){
  const s=document.getElementById('notestatus');
  if(s) s.textContent='Unsaved changes…';
  clearTimeout(_compileTimer);
  _compileTimer=setTimeout(()=>compileNotePdf(id,false), 1500);
}

async function silentSaveNote(id){
  const ta=document.getElementById('notebody');
  if(!ta) return null;
  const v=getNoteBodyLatex(id);
  await mutate('PUT','notes',id,{content:v});
  const n=(S.notes||[]).find(x=>x.id==id);
  if(n){ n.content=v; n.updated_at=new Date().toISOString(); }
  return v;
}

async function compileNotePdf(id, immediate){
  clearTimeout(_compileTimer);
  if(NOTESEL!=id) return;
  const myGen=++_compileGen;
  await silentSaveNote(id);
  if(myGen!==_compileGen || NOTESEL!=id) return;
  const pane=document.getElementById('pdfpane');
  const status=document.getElementById('notestatus');
  if(!pane) return;
  const hadPdf=!!pane.querySelector('iframe');
  if(!hadPdf) pane.innerHTML='<div class="empty">Compiling…</div>';
  try{
    const res=await fetch('/api/notes/'+id+'/pdf');
    if(myGen!==_compileGen || NOTESEL!=id) return;
    if(!res.ok){
      let msg='Compilation failed';
      try{ msg=(await res.json()).error||msg; }catch(e){}
      if(!hadPdf) pane.innerHTML='<pre class="pdferr">'+esc(msg)+'</pre>';
      if(status) status.textContent='Compile error';
      return;
    }
    const blob=await res.blob();
    if(myGen!==_compileGen || NOTESEL!=id){ return; }
    if(pane.dataset.blob) URL.revokeObjectURL(pane.dataset.blob);
    const url=URL.createObjectURL(blob);
    pane.dataset.blob=url;
    pane.innerHTML='<iframe src="'+url+'#view=FitH" title="PDF preview"></iframe>';
    if(status) status.textContent='Saved';
  }catch(e){
    if(myGen!==_compileGen || NOTESEL!=id) return;
    if(!hadPdf) pane.innerHTML='<div class="empty">Error: '+esc(e.message)+'</div>';
    if(status) status.textContent='';
  }
}

function downloadNotePdf(title){
  const pane=document.getElementById('pdfpane');
  if(!pane || !pane.dataset.blob){ toast('Wait for the compile to finish first'); return; }
  const a=document.createElement('a');
  a.href=pane.dataset.blob;
  a.download=(title||'note').replace(/[^a-z0-9-_]+/gi,'_')+'.pdf';
  document.body.appendChild(a); a.click(); a.remove();
}

const HW_FONTS = {
  delafield: {label:'Elegant antique',   family:"'Mrs Saint Delafield', cursive", google:'Mrs+Saint+Delafield',   size:1,   lh:2},
  petit:     {label:'Fine calligraphy',  family:"'Petit Formal Script', cursive", google:'Petit+Formal+Script',  size:1.15,lh:1.9},
  caveat:    {label:'Natural cursive',   family:"'Caveat', cursive",              google:'Caveat:wght@500;700',  size:0.95,lh:1.7},
  apple:     {label:'Casual handwriting',family:"'Homemade Apple', cursive",      google:'Homemade+Apple',       size:0.62,lh:2.1},
};
const HW_FONT_CSS_URL  = 'https://fonts.googleapis.com/css2?family='+
  Object.values(HW_FONTS).map(f=>f.google).join('&family=')+'&display=swap';
const HW_KATEX_BASE    = 'https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.16.9/';
const HW_KATEX_CSS_URL = HW_KATEX_BASE+'katex.min.css';
const HW_KATEX_JS_URL  = HW_KATEX_BASE+'katex.min.js';
let HW_DEPS_READY=null, HW_KATEX_CSS_TEXT='', HW_NOTE=null;
let HW_SETTINGS=Object.assign({paper:'grid',ink:'blue',irregular:40,seed:1,font:'delafield'},
  (()=>{ try{ return JSON.parse(localStorage.getItem('m2_hw_settings')||'{}'); }catch(e){ return {}; } })());
if(!HW_FONTS[HW_SETTINGS.font]) HW_SETTINGS.font='delafield';
function hwSaveSettings(){ localStorage.setItem('m2_hw_settings', JSON.stringify(HW_SETTINGS)); }

function hwLoadDeps(){
  if(HW_DEPS_READY) return HW_DEPS_READY;
  if(!document.getElementById('hwFontLink')){
    const l=document.createElement('link'); l.id='hwFontLink'; l.rel='stylesheet'; l.href=HW_FONT_CSS_URL;
    document.head.appendChild(l);
  }
  if(!document.getElementById('hwKatexCss')){
    const l=document.createElement('link'); l.id='hwKatexCss'; l.rel='stylesheet'; l.href=HW_KATEX_CSS_URL;
    document.head.appendChild(l);
  }
  const katexJsReady = window.katex ? Promise.resolve() : new Promise((resolve,reject)=>{
    const existing=document.getElementById('hwKatexJs');
    if(existing){ existing.addEventListener('load',resolve); existing.addEventListener('error',()=>reject(new Error('katex'))); return; }
    const s=document.createElement('script'); s.id='hwKatexJs'; s.src=HW_KATEX_JS_URL;
    s.onload=resolve; s.onerror=()=>reject(new Error('katex'));
    document.head.appendChild(s);
  });
  const katexCssTextReady = HW_KATEX_CSS_TEXT ? Promise.resolve() :
    fetch(HW_KATEX_CSS_URL).then(r=>r.text()).then(t=>{
      HW_KATEX_CSS_TEXT = t.replace(/url\((?!['"]?(?:https?:|data:))/g, 'url('+HW_KATEX_BASE);
    }).catch(()=>{});
  const fontReady = (document.fonts && document.fonts.load)
    ? Promise.all(Object.values(HW_FONTS).map(f=>document.fonts.load('40px '+f.family).catch(()=>{})))
    : Promise.resolve();
  HW_DEPS_READY = Promise.all([katexJsReady, katexCssTextReady, fontReady]);
  return HW_DEPS_READY;
}

function hwMulberry32(seed){
  return function(){
    seed|=0; seed=seed+0x6D2B79F5|0;
    let t=Math.imul(seed^seed>>>15,1|seed);
    t=t+Math.imul(t^t>>>7,61|t)^t;
    return ((t^t>>>14)>>>0)/4294967296;
  };
}
function hwParseBlocks(text){
  const lines=(text||'').replace(/\r\n/g,'\n').split('\n');
  const blocks=[]; let para=[];
  const flush=()=>{ if(para.length){ blocks.push({type:'p',text:para.join(' ')}); para=[]; } };
  for(const line of lines){
    if(!line.trim()){ flush(); continue; }
    const h=line.match(/^(#{1,3})\s+(.*)$/);
    if(h){ flush(); blocks.push({type:'h'+h[1].length,text:h[2]}); continue; }
    const li=line.match(/^\s*(?:[-*+]|\d+[.)])\s+(.*)$/);
    if(li){ flush(); blocks.push({type:'li',text:li[1]}); continue; }
    para.push(line.trim());
  }
  flush();
  return blocks;
}
function hwTokenizeMath(text){
  const re=/\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\$([^$\n]+?)\$|\\\(([\s\S]+?)\\\)/g;
  const out=[]; let last=0, m;
  while((m=re.exec(text))){
    if(m.index>last) out.push({type:'text',value:text.slice(last,m.index)});
    if(m[1]!==undefined) out.push({type:'math',value:m[1],display:true});
    else if(m[2]!==undefined) out.push({type:'math',value:m[2],display:true});
    else if(m[3]!==undefined) out.push({type:'math',value:m[3],display:false});
    else out.push({type:'math',value:m[4],display:false});
    last=re.lastIndex;
  }
  if(last<text.length) out.push({type:'text',value:text.slice(last)});
  return out;
}
function hwWordSpan(word, rng, level){
  const rot=(rng()-0.5)*2*(0.6+level*0.05);
  const dy=(rng()-0.5)*2*(0.5+level*0.06);
  const dx=(rng()-0.5)*1*(level*0.03);
  const sc=1+(rng()-0.5)*0.02*(1+level*0.03);
  return '<span class="hw-word" style="display:inline-block;transform:translate('+dx.toFixed(2)+'px,'+dy.toFixed(2)+'px) rotate('+rot.toFixed(2)+'deg) scale('+sc.toFixed(3)+')">'+esc(word)+'</span>';
}
function hwRenderTextTokenHtml(text, rng, level){
  return text.split(/(\s+)/).map(part=> !part.trim() ? part.replace(/ /g,'&nbsp;') : hwWordSpan(part, rng, level)).join('');
}
function hwRenderMathHtml(value, display){
  if(!window.katex) return '<span class="hw-math-fallback">'+esc((display?'$$':'$')+value+(display?'$$':'$'))+'</span>';
  try{ return katex.renderToString(value, {throwOnError:false, displayMode:!!display}); }
  catch(e){ return '<span class="hw-math-fallback">'+esc(value)+'</span>'; }
}
function hwRenderBlockHtml(block, rng, level){
  const tokens=hwTokenizeMath(block.text);
  const inner=tokens.map(t=> t.type==='math'
    ? '<span class="hw-math">'+hwRenderMathHtml(t.value,t.display)+'</span>'
    : hwRenderTextTokenHtml(t.value, rng, level)
  ).join('');
  if(block.type==='h1'||block.type==='h2'||block.type==='h3') return '<div class="hw-h hw-'+block.type+'">'+inner+'</div>';
  if(block.type==='li') return '<div class="hw-li"><span class="hw-bullet">—</span><span>'+inner+'</span></div>';
  return '<p class="hw-p">'+inner+'</p>';
}
function hwPaperBg(paper){
  const map={
    grid:  {bg:'#fbfaf5', img:'linear-gradient(#d9d3c0 1px,transparent 1px),linear-gradient(90deg,#d9d3c0 1px,transparent 1px)', size:'26px 26px,26px 26px'},
    lines: {bg:'#fbfaf5', img:'linear-gradient(#c9c2ab 1px,transparent 1px),linear-gradient(90deg,transparent 53px,rgba(190,90,90,.5) 53px,rgba(190,90,90,.5) 55px,transparent 55px)', size:'100% 34px,100% 100%'},
    dots:  {bg:'#fbfaf5', img:'radial-gradient(#bdb59a 1.1px,transparent 1.1px)', size:'22px 22px'},
    cream: {bg:'#f2e8d0', img:'radial-gradient(ellipse at 30% 15%,rgba(255,255,255,.3),transparent 60%)', size:'100% 100%'},
  };
  return map[paper]||map.grid;
}
function hwInkColor(ink){ return {blue:'#1e3f7a',black:'#20201d',sepia:'#6b4423'}[ink]||'#1e3f7a'; }

function hwRenderPage(){
  const page=document.getElementById('hwPage');
  if(!page || !HW_NOTE) return;
  const rng=hwMulberry32((HW_SETTINGS.seed||1)*1000003+(HW_NOTE.id||0));
  const level=+HW_SETTINGS.irregular||0;
  const blocks=hwParseBlocks(HW_NOTE.content||'');
  const titleHtml='<div class="hw-h hw-h1">'+hwRenderTextTokenHtml(HW_NOTE.title||'(untitled)', rng, level)+'</div>';
  const body=blocks.length? blocks.map(b=>hwRenderBlockHtml(b,rng,level)).join('') : '<p class="hw-p" style="opacity:.6">(empty note)</p>';
  const bg=hwPaperBg(HW_SETTINGS.paper), ink=hwInkColor(HW_SETTINGS.ink);
  const font=HW_FONTS[HW_SETTINGS.font]||HW_FONTS.delafield;
  page.style.backgroundColor=bg.bg;
  page.style.backgroundImage=bg.img;
  page.style.backgroundSize=bg.size;
  page.style.color=ink;
  page.style.fontFamily=font.family;
  page.style.fontSize=(22*font.size).toFixed(1)+'px';
  page.style.lineHeight=String(font.lh);
  page.innerHTML=titleHtml+body;
}
function hwUpdateSettings(){
  HW_SETTINGS.font=document.getElementById('hwFontSel').value;
  HW_SETTINGS.paper=document.getElementById('hwPaper').value;
  HW_SETTINGS.ink=document.getElementById('hwInk').value;
  HW_SETTINGS.irregular=+document.getElementById('hwIrreg').value;
  document.getElementById('hwIrregVal').textContent=HW_SETTINGS.irregular+'%';
  hwSaveSettings();
  hwRenderPage();
}
function hwReshuffle(){ HW_SETTINGS.seed=(HW_SETTINGS.seed||1)+1; hwSaveSettings(); hwRenderPage(); }

async function openHandwrite(id){
  const n=(S.notes||[]).find(x=>x.id==id);
  if(!n){ toast('Note not found'); return; }
  HW_NOTE=n;
  document.getElementById('hwovl').classList.add('show');
  const fsel=document.getElementById('hwFontSel');
  if(!fsel.options.length){
    fsel.innerHTML=Object.entries(HW_FONTS).map(([k,f])=>'<option value="'+k+'">'+esc(f.label)+'</option>').join('');
  }
  fsel.value=HW_SETTINGS.font;
  document.getElementById('hwPaper').value=HW_SETTINGS.paper;
  document.getElementById('hwInk').value=HW_SETTINGS.ink;
  document.getElementById('hwIrreg').value=HW_SETTINGS.irregular;
  document.getElementById('hwIrregVal').textContent=HW_SETTINGS.irregular+'%';
  const status=document.getElementById('hwStatus');
  status.textContent='Loading font and math renderer…';
  hwRenderPage();
  try{ await hwLoadDeps(); hwRenderPage(); status.textContent=''; }
  catch(e){ status.textContent='Font / math renderer unavailable offline — simplified preview.'; }
}
function closeHandwrite(){ document.getElementById('hwovl').classList.remove('show'); }

function hwDrawPaperBgCanvas(ctx,w,h,paper){
  const bgColors={grid:'#fbfaf5',lines:'#fbfaf5',dots:'#fbfaf5',cream:'#f2e8d0'};
  ctx.fillStyle=bgColors[paper]||bgColors.grid;
  ctx.fillRect(0,0,w,h);
  if(paper==='grid'){
    ctx.strokeStyle='#d9d3c0'; ctx.lineWidth=1;
    for(let x=0;x<=w;x+=26){ ctx.beginPath();ctx.moveTo(x+0.5,0);ctx.lineTo(x+0.5,h);ctx.stroke(); }
    for(let y=0;y<=h;y+=26){ ctx.beginPath();ctx.moveTo(0,y+0.5);ctx.lineTo(w,y+0.5);ctx.stroke(); }
  } else if(paper==='lines'){
    ctx.strokeStyle='#c9c2ab'; ctx.lineWidth=1;
    for(let y=34;y<=h;y+=34){ ctx.beginPath();ctx.moveTo(0,y+0.5);ctx.lineTo(w,y+0.5);ctx.stroke(); }
    ctx.strokeStyle='rgba(190,90,90,.5)'; ctx.lineWidth=2;
    ctx.beginPath();ctx.moveTo(54,0);ctx.lineTo(54,h);ctx.stroke();
  } else if(paper==='dots'){
    ctx.fillStyle='#bdb59a';
    for(let x=11;x<w;x+=22) for(let y=11;y<h;y+=22){ ctx.beginPath();ctx.arc(x,y,1.1,0,Math.PI*2);ctx.fill(); }
  } else if(paper==='cream'){
    const g=ctx.createRadialGradient(w*0.3,h*0.15,10,w*0.3,h*0.15,Math.max(w,h)*0.6);
    g.addColorStop(0,'rgba(255,255,255,.3)'); g.addColorStop(1,'rgba(255,255,255,0)');
    ctx.fillStyle=g; ctx.fillRect(0,0,w,h);
  }
}
function hwFlattenBlockWords(block){
  const tokens=hwTokenizeMath(block.text);
  const words=[];
  tokens.forEach(t=>{
    if(t.type==='math') words.push({math:true,value:t.value});
    else t.value.split(/\s+/).filter(Boolean).forEach(w=>words.push({math:false,value:w}));
  });
  return words;
}
function hwCanvasWordJitter(ctx, word, x, y, rng, level, draw){
  const rot=(rng()-0.5)*2*(0.6+level*0.05)*Math.PI/180;
  const dy=(rng()-0.5)*2*(0.5+level*0.06);
  const dx=(rng()-0.5)*1*(level*0.03);
  const sc=1+(rng()-0.5)*0.02*(1+level*0.03);
  const w=ctx.measureText(word).width;
  if(draw){
    ctx.save();
    ctx.translate(x+dx,y+dy);
    ctx.rotate(rot);
    ctx.scale(sc,sc);
    ctx.fillText(word,0,0);
    ctx.restore();
  }
  return w*sc;
}
function hwRunLayout(ctx, note, settings, font, baseSize, pageWidth, margin, marginTop, draw){
  const contentWidth=pageWidth-margin*2;
  const startX=margin;
  let y=marginTop+baseSize*1.2;
  const level=+settings.irregular||0;
  const rng=hwMulberry32((settings.seed||1)*1000003+(note.id||0));

  function layoutWords(words, size, indent, extraGapAfter){
    const lh=size*font.lh;
    ctx.font=size.toFixed(1)+'px '+font.family;
    const spaceW=ctx.measureText(' ').width||size*0.28;
    let x=startX+indent;
    words.forEach(w=>{
      if(w.math){
        ctx.save();
        ctx.font='italic '+Math.round(size*0.92)+'px Georgia, serif';
        const mw=ctx.measureText(w.value).width;
        if(x>startX+indent && x+mw>startX+contentWidth){ x=startX+indent; y+=lh; }
        if(draw) ctx.fillText(w.value, x, y);
        ctx.restore();
        x+=mw+spaceW;
      } else {
        ctx.font=size.toFixed(1)+'px '+font.family;
        const plainW=ctx.measureText(w.value).width;
        if(x>startX+indent && x+plainW>startX+contentWidth){ x=startX+indent; y+=lh; }
        const usedW=hwCanvasWordJitter(ctx, w.value, x, y, rng, level, draw);
        x+=Math.max(usedW,plainW)+spaceW;
      }
    });
    y+=lh+(extraGapAfter||0);
  }

  layoutWords(hwFlattenBlockWords({text:note.title||'(untitled)'}), baseSize*1.7, 0, baseSize*0.5);
  const blocks=hwParseBlocks(note.content||'');
  if(!blocks.length) layoutWords([{math:false,value:'(empty note)'}], baseSize, 0, 0);
  blocks.forEach(b=>{
    const words=hwFlattenBlockWords(b);
    if(b.type==='h1') layoutWords(words, baseSize*1.7, 0, baseSize*0.3);
    else if(b.type==='h2') layoutWords(words, baseSize*1.35, 0, baseSize*0.25);
    else if(b.type==='h3') layoutWords(words, baseSize*1.15, 0, baseSize*0.2);
    else if(b.type==='li'){
      if(draw){ ctx.font=baseSize.toFixed(1)+'px '+font.family; ctx.fillText('—', startX, y); }
      layoutWords(words, baseSize, 22, baseSize*0.3);
    }
    else layoutWords(words, baseSize, 0, baseSize*0.5);
  });
  return y;
}
async function hwExportImage(){
  const status=document.getElementById('hwStatus');
  status.textContent='Generating image…';
  try{
    const note=HW_NOTE;
    if(!note) throw new Error('no note');
    const settings=HW_SETTINGS;
    const font=HW_FONTS[settings.font]||HW_FONTS.delafield;
    const baseSize=22*font.size;
    const pageWidthCss=640, marginCss=48, marginTopCss=56;

    const measureCanvas=document.createElement('canvas');
    measureCanvas.width=pageWidthCss; measureCanvas.height=4000;
    const mctx=measureCanvas.getContext('2d');
    const totalHeight=hwRunLayout(mctx, note, settings, font, baseSize, pageWidthCss, marginCss, marginTopCss, false);

    const scale=3;
    const finalH=Math.ceil(totalHeight)+40;
    const canvas=document.createElement('canvas');
    canvas.width=pageWidthCss*scale; canvas.height=finalH*scale;
    const ctx=canvas.getContext('2d');
    ctx.scale(scale,scale);
    hwDrawPaperBgCanvas(ctx, pageWidthCss, finalH, settings.paper);
    ctx.fillStyle=hwInkColor(settings.ink);
    ctx.textBaseline='alphabetic';
    hwRunLayout(ctx, note, settings, font, baseSize, pageWidthCss, marginCss, marginTopCss, true);

    canvas.toBlob(blob=>{
      if(!blob){ status.textContent='Image export failed.'; return; }
      const a=document.createElement('a');
      a.href=URL.createObjectURL(blob);
      a.download=(note.title||'note').replace(/[^a-z0-9-_]+/gi,'_')+'_handwritten.png';
      document.body.appendChild(a); a.click(); a.remove();
      status.textContent='Image exported ✓';
    },'image/png');
  }catch(e){
    status.textContent='Image export unavailable — try "Export PDF" instead.';
  }
}
function hwExportPdf(){ window.print(); }

function rWins(el){
  const W=(S.achievements||[]).filter(w=>match(w.title)).sort((a,b)=>(b.win_date||'')<(a.win_date||'')?-1:1);
  el.innerHTML=(W.length?W.map(w=>
    '<div class="card winrow" style="cursor:pointer" onclick="editWin(S.achievements.find(x=>x.id=='+w.id+'))">'+
    '<span class="ic">'+(WIN_ICONS[w.win_type]||'✦')+'</span>'+
    '<div style="flex:1"><h5>'+esc(w.title)+'</h5>'+
    (w.description?'<p>'+esc(w.description)+'</p>':'')+
    '<p style="margin-top:3px">'+esc(w.win_type)+(w.project_id?' · '+esc(projName(w.project_id)):'')+'</p></div>'+
    '<span class="d" style="font-size:12px;color:var(--mut);white-space:nowrap">'+fmtdy(w.win_date)+'</span></div>').join('')
    :'<div class="empty">Every proof counts — log your wins 🏆</div>');
}







async function syncGcal(){
  const t=document.getElementById('synctxt'); t.textContent='Syncing…';
  const r=await api('POST','/api/gcal/sync');
  t.textContent='Sync Google Calendar';
  if(r.ok){ toast('Google Calendar: '+r.imported+' new, '+r.updated+' updated'); load(); }
  else alert(r.error);
}

async function backupDrive(){
  const t=document.getElementById('drivetxt'); t.textContent='Backing up…';
  const r=await api('POST','/api/drive/backup');
  t.textContent='Backup to Drive';
  if(r.ok) toast('Backed up to Drive at '+r.time);
  else alert(r.error);
}

let ICLOUD_STATUS={connected:false,email:''};
async function loadIcloudStatus(){
  try{ ICLOUD_STATUS=await api('GET','/api/icloud/status'); }catch(e){}
  updateIcloudButton();
}
function updateIcloudButton(){
  const t=document.getElementById('icloudtxt');
  if(t) t.textContent=ICLOUD_STATUS.connected?'Sync iCloud Calendar':'Connect iCloud Calendar';
}
async function syncOrConnectIcloud(){
  if(!ICLOUD_STATUS.connected){ openIcloudSettings(); return; }
  const t=document.getElementById('icloudtxt'); t.textContent='Syncing…';
  const r=await api('POST','/api/icloud/sync');
  updateIcloudButton();
  if(r.ok){ toast('iCloud Calendar: '+r.imported+' new, '+r.updated+' updated'); load(); }
  else alert(r.error);
}
function openIcloudSettings(){
  modal(ICLOUD_STATUS.connected?'iCloud Calendar (connected)':'Connect iCloud Calendar',[
    {k:'email',label:'Apple ID (email)',def:ICLOUD_STATUS.email||''},
    {k:'app_password',label:'App-specific password — from appleid.apple.com, not your real Apple ID password',type:'password'},
  ],{},async o=>{
    const r=await api('POST','/api/icloud/save_creds',o);
    if(!r.ok){ alert(r.error||'Could not save iCloud credentials'); return; }
    await loadIcloudStatus();
    toast('iCloud connected — syncing…');
    syncOrConnectIcloud();
  },
  ICLOUD_STATUS.connected?async()=>{
    await api('POST','/api/icloud/disconnect');
    await loadIcloudStatus();
    toast('iCloud Calendar disconnected');
  }:null);
}
loadIcloudStatus();


const THEMES=['terracotta','ember','aurora','autumn','cyber','ivory','midnight','ocean','sakura','nord','forest','printemps','ete','automne','hiver'];
const THEME_NEXT_LABEL={aurora:'Automne mode',autumn:'Cyber mode',cyber:'Aurora mode'};
function applyTheme(t){
  if(t==='minimal') t='autumn';
  if(!THEMES.includes(t)) t='aurora';
  document.documentElement.dataset.theme=t;
  localStorage.setItem('m2theme',t);
  const tc=document.querySelector('meta[name=theme-color]'); if(tc) tc.content=({autumn:'#1F4E37',cyber:'#00f0ff',ivory:'#8C6A2F',midnight:'#0A0A0D',ocean:'#06111D',sakura:'#B03A66',nord:'#3B5BA9',forest:'#0B1410',printemps:'#a02c5a',ete:'#8a4b00',automne:'#8f3410',hiver:'#0e1a2c',terracotta:'#D97757',ember:'#262624'})[t]||'#8a6dff';
  const b=document.getElementById('themetxt');
  if(b){ const n=THEMES[(THEMES.indexOf(t)+1)%THEMES.length]; b.textContent=(THEME_NEXT_LABEL[n]&&THEME_NEXT_LABEL[t])||((typeof DEMO_THEMES!=='undefined'&&DEMO_THEMES[n]?DEMO_THEMES[n].label:n)+' mode'); }
}
function toggleTheme(){
  let cur=localStorage.getItem('m2theme')||'aurora';
  if(cur==='minimal') cur='autumn';
  const next=THEMES[(THEMES.indexOf(cur)+1)%THEMES.length];
  themeSwitch(next);
}
try{ if(!localStorage.getItem('m2_tc1')){ localStorage.setItem('m2_tc1','1'); localStorage.setItem('m2theme','terracotta'); localStorage.removeItem('m2accent'); const _r=document.documentElement.style; _r.removeProperty('--acc'); _r.removeProperty('--acc2'); } }catch(e){}
applyTheme(localStorage.getItem('m2theme')||'terracotta');
(function(){
  const tc=()=>{ const t=document.documentElement.dataset.theme; return t==='terracotta'||t==='ember'; };
  const still=matchMedia('(prefers-reduced-motion: reduce)');
  let card=null, px=0, py=0, raf=0;
  document.addEventListener('pointermove',e=>{ if(!tc()||still.matches) return; px=e.clientX; py=e.clientY; const t=e.target.closest&&e.target.closest('.card,.kpi,.panel');
    if(card&&card!==t){ card.style.removeProperty('--mx'); card.style.removeProperty('--my'); } card=t;
    if(card&&!raf) raf=requestAnimationFrame(()=>{ raf=0; if(!card) return; const r=card.getBoundingClientRect(); card.style.setProperty('--mx',(px-r.left)+'px'); card.style.setProperty('--my',(py-r.top)+'px'); }); },{passive:true});
  document.addEventListener('pointerdown',e=>{ const d=document.documentElement.style; d.setProperty('--vtx',e.clientX+'px'); d.setProperty('--vty',e.clientY+'px');
    if(!tc()||still.matches) return; const b=e.target.closest&&e.target.closest('.btn'); if(!b) return; const r=b.getBoundingClientRect(), s=document.createElement('span');
    s.className='tc-ripple'; s.style.left=(e.clientX-r.left)+'px'; s.style.top=(e.clientY-r.top)+'px'; b.appendChild(s); setTimeout(()=>s.remove(),650); },{passive:true});
})();
if('requestIdleCallback' in window) requestIdleCallback(()=>{ try{ if(typeof rdKatex==='function') rdKatex(); }catch(e){} },{timeout:8000});


const V6_TITLES={inbox:'Inbox',planner:'Day Planner',timeline:'Timeline',};
Object.assign(TITLES,V6_TITLES);
function pad2(n){ return String(n).padStart(2,'0'); }
function hm2min(s){ const m=String(s||'').match(/^(\d{1,2}):(\d{2})/); return m?(+m[1])*60+(+m[2]):null; }
function min2hm(m){ m=Math.max(0,Math.round(m)); return pad2(Math.floor(m/60)%24)+':'+pad2(m%60); }
function addDays(ds,n){ const d=new Date(ds+'T00:00:00'); d.setDate(d.getDate()+n); return iso(d); }
function byId(t,id){ return (S[t]||[]).find(x=>x.id==id); }
async function v6put(t,id,body){ const r=byId(t,id); if(r) Object.assign(r,body); return mutate('PUT',t,id,body); }

const V6_DAYS={sunday:0,sun:0,dimanche:0,dim:0,monday:1,mon:1,lundi:1,lun:1,tuesday:2,tue:2,mardi:2,mar:2,wednesday:3,wed:3,mercredi:3,mer:3,thursday:4,thu:4,jeudi:4,jeu:4,friday:5,fri:5,vendredi:5,ven:5,saturday:6,sat:6,samedi:6,sam:6};
function v6DayWord(w){
  w=w.toLowerCase(); const t=new Date(); t.setHours(0,0,0,0);
  if(['today','aujourd\'hui','auj','tdy'].includes(w)) return iso(t);
  if(['tomorrow','demain','tmr'].includes(w)){ t.setDate(t.getDate()+1); return iso(t); }
  if(w in V6_DAYS){ const k=V6_DAYS[w]; t.setDate(t.getDate()+(((k-t.getDay())+7)%7||7)); return iso(t); }
  if(/^\d{4}-\d{2}-\d{2}$/.test(w)) return w;
  return null;
}
function parseCapture(raw){
  let s=' '+String(raw||'')+' ';
  const o={tags:[],priority:'Normal',estimate_min:0,planned_date:'',planned_time:'',deadline:'',project_id:''};
  s=s.replace(/\s#([\p{L}\w\-]+)/gu,(m,t)=>{o.tags.push(t);return ' ';});
  s=s.replace(/\s!(high|urgent|important|haute|low|basse|normal)\b/gi,(m,p)=>{p=p.toLowerCase();o.priority=['low','basse'].includes(p)?'Low':p==='normal'?'Normal':'High';return ' ';});
  s=s.replace(/\s@([\p{L}\w\-]+)/gu,(m,p)=>{const pl=p.toLowerCase();const P=(S.projects||[]).find(x=>String(x.title).toLowerCase().split(/[\s—\-:]+/).some(w=>w.startsWith(pl)))||(S.projects||[]).find(x=>String(x.title).toLowerCase().includes(pl));if(P){o.project_id=P.id;return ' ';}return m;});
  s=s.replace(/\s(?:due|deadline|avant|pour|before)\s+([\p{L}'\d\-]+)/giu,(m,w)=>{const d=v6DayWord(w);if(d){o.deadline=d;return ' ';}return m;});
  s=s.replace(/\s(?:at|à|a)\s+(\d{1,2})(?:[:h](\d{2})?)?(?=\s)/gi,(m,h,mm)=>{if(+h<24){o.planned_time=pad2(h)+':'+(mm||'00');return ' ';}return m;});
  s=s.replace(/\s(\d{1,2}):(\d{2})(?=\s)/g,(m,h,mm)=>{o.planned_time=pad2(h)+':'+mm;return ' ';});
  s=s.replace(/\s(\d+(?:[.,]\d+)?)\s?(h|hr|hrs|heures?|hours?)(\d{2})?(?=\s)/gi,(m,n,u,mm)=>{o.estimate_min=Math.round(parseFloat(n.replace(',','.'))*60)+(mm?+mm:0);return ' ';});
  s=s.replace(/\s(\d+)\s?(min|mins|minutes?|m)(?=\s)/gi,(m,n)=>{o.estimate_min=+n;return ' ';});
  s=s.replace(/\s(today|tomorrow|aujourd'hui|auj|demain|monday|tuesday|wednesday|thursday|friday|saturday|sunday|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|\d{4}-\d{2}-\d{2})(?=\s)/gi,(m,w)=>{const d=v6DayWord(w);if(d&&!o.planned_date){o.planned_date=d;return ' ';}return m;});
  o.title=s.replace(/\s+/g,' ').trim();
  if(o.planned_time&&!o.planned_date) o.planned_date=iso(new Date());
  return o;
}
function captureChips(o){
  const c=(txt,st)=>'<span class="chip" style="'+(st||'background:var(--panel3);color:var(--mut)')+'">'+txt+'</span>';
  return c('📝 '+esc(o.title||'…'),'background:var(--accbg);color:var(--acc2)')+
    (o.planned_date?c('📅 '+fmtd(o.planned_date)+(o.planned_time?' '+o.planned_time:''),'background:var(--tealbg);color:var(--teal)'):'')+
    (o.deadline?c('⏱ due '+fmtd(o.deadline),'background:var(--redbg);color:var(--red)'):'')+
    (o.estimate_min?c('~'+fmtDur(o.estimate_min)):'')+
    (o.priority!=='Normal'?c(o.priority,'background:'+(o.priority==='High'?'var(--redbg);color:var(--red)':'var(--greenbg);color:var(--green)')):'')+
    (o.project_id?c('📁 '+esc(projName(o.project_id))):'')+o.tags.map(t=>c('#'+esc(t))).join('');
}
function captureToTask(o){
  return {title:o.title||'Untitled',status:'To Do',priority:o.priority,task_type:/^(read|lire)\b/i.test(o.title)?'Reading':/^(write|rédiger|ecrire|écrire)\b/i.test(o.title)?'Writing':'Other',
    tags:o.tags.join(','),estimate_min:o.estimate_min||0,planned_date:o.planned_date,planned_time:o.planned_time,deadline:o.deadline,project_id:o.project_id||null};
}

let PAL={sel:0,items:[]};
function v6Commands(){
  const go=v=>()=>setView(v);
  return [
    ['Go to Dashboard',go('dash'),'g d'],['Go to Tasks',go('board'),'g t'],['Go to Day Planner',go('planner'),'g p'],
    ['Go to Timeline',go('timeline'),'g y'],['Go to Meetings',go('agenda'),'g m'],['Go to Notes',go('notes'),'g n'],
    ['Go to Projects',go('projects'),''],['Go to Inbox',go('inbox'),'g i'],['Go to Productivity Analytics',go('analytics'),'6'],['Go to Priority Matrix',go('matrix'),'7'],['Go to Achievements',go('wins'),''],['Go to Daily Tasks',go('daily'),''],
    ['New task',()=>editTask(),'n'],['New note',()=>editNoteMeta(),''],['New meeting',()=>editMeeting(null,iso(new Date())),''],
    ['New project',()=>editProject(),''],
    ['Start Focus / Zen session',()=>openFocusMode(),''],['Auto-plan today',()=>{setView('planner');autoPlanDay();},''],
    ['Switch theme (Aurora · Automne · Cyber)',()=>toggleTheme(),'t'],['Data health',()=>openDataHealth(),''],['Sync Google Calendar',()=>syncGcal(),''],
    ['Backup to Drive',()=>backupDrive(),''],['Keyboard shortcuts',()=>v6Shortcuts(),'?'],['Quotes — manage / collect',()=>qManage(),''],
  ];
}
function fuzzyScore(q,s){
  q=q.toLowerCase(); s=String(s||'').toLowerCase(); if(!q) return 1;
  const idx=s.indexOf(q); if(idx>=0) return 100-Math.min(idx,40)+(idx===0||s[idx-1]===' '?20:0);
  let i=0,sc=0,last=-2; for(let j=0;j<s.length&&i<q.length;j++){ if(s[j]===q[i]){ sc+=(j===last+1)?3:1; last=j; i++; } }
  return i===q.length?sc:-1;
}
function fuzzyMark(q,s){
  s=String(s||''); if(!q) return esc(s);
  const idx=s.toLowerCase().indexOf(q.toLowerCase());
  if(idx>=0) return esc(s.slice(0,idx))+'<mark>'+esc(s.slice(idx,idx+q.length))+'</mark>'+esc(s.slice(idx+q.length));
  let i=0,o=''; const ql=q.toLowerCase(); for(const ch of s){ if(i<ql.length&&ch.toLowerCase()===ql[i]){o+='<mark>'+esc(ch)+'</mark>';i++;} else o+=esc(ch); } return o;
}
function v6SearchPool(){
  const P=[];
  (S.tasks||[]).forEach(t=>P.push(['task',t.title,(projName(t.project_id)||t.task_type||'')+(t.status==='Done'?' · done':'')+(t.tags?' · #'+t.tags.split(',').join(' #'):''),()=>editTask(t),(t.description||'')]));
  (S.projects||[]).forEach(p=>P.push(['project',p.title,p.domain||p.status,()=>{PROJFILTER=p.id;setView('board');},p.description||'']));
  (S.notes||[]).forEach(n=>P.push(['note',n.title,(n.category||'')+(n.tags?' · #'+n.tags.split(',').join(' #'):''),()=>{NOTESEL=n.id;setView('notes');},String(n.content||'').slice(0,400)]));
  (S.meetings||[]).forEach(m=>P.push(['meeting',m.title,fmtdy(m.meeting_date)+' '+(m.start_time||m.meeting_time||''),()=>editMeeting(m),m.attendees||'']));
  (S.daily_tasks||[]).filter(d=>d.task_date>=addDays(iso(new Date()),-7)).forEach(d=>P.push(['daily',d.title,fmtd(d.task_date)+' · '+d.category,()=>{DAILYDATE=d.task_date;setView('daily');},'']));
  return P;
}
function ensurePalette(){
  if(document.getElementById('palovl')) return;
  const d=document.createElement('div'); d.id='palovl';
  d.innerHTML='<div class="pal-box"><input id="palin" autocomplete="off" spellcheck="false" placeholder="Search everything · > commands · + new task · Shift+Enter → Inbox"><div id="palres"></div>'+
    '<div class="pal-foot"><span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>↵</kbd> open</span><span><kbd>+</kbd> task</span><span><kbd>⇧↵</kbd> to inbox</span><span><kbd>&gt;</kbd> commands</span><span><kbd>Esc</kbd></span></div></div>';
  document.body.appendChild(d);
  d.addEventListener('mousedown',e=>{ if(e.target===d) closePalette(); });
  const inp=d.querySelector('#palin');
  inp.addEventListener('input',()=>{PAL.sel=0;palRender();});
  inp.addEventListener('keydown',e=>{
    if(e.key==='ArrowDown'){ PAL.sel=Math.min(PAL.items.length-1,PAL.sel+1); palMark(true); e.preventDefault(); }
    else if(e.key==='ArrowUp'){ PAL.sel=Math.max(0,PAL.sel-1); palMark(true); e.preventDefault(); }
    else if(e.key==='Enter'){ e.preventDefault(); const v=inp.value.trim();
      if(e.shiftKey&&v){ const t=v.replace(/^\+\s*/,''); closePalette(); mutate('POST','inbox',null,{title:t,source:'Quick capture'}).then(load).then(()=>toast('Added to Inbox')); return; }
      const f=PAL.items[PAL.sel]; if(f){ closePalette(); setTimeout(f,0); } }
    else if(e.key==='Escape'){ e.preventDefault(); e.stopPropagation(); closePalette(); }
  });
}
function openPalette(prefill){
  ensurePalette(); const d=document.getElementById('palovl'), inp=document.getElementById('palin');
  d.classList.add('show'); inp.value=prefill||''; PAL.sel=0; palRender(); inp.focus();
}
function closePalette(){ const d=document.getElementById('palovl'); if(d) d.classList.remove('show'); const i=document.getElementById('palin'); if(i) i.blur(); }
function palRender(){
  const q=document.getElementById('palin').value, R=document.getElementById('palres'); PAL.items=[];
  if(q.startsWith('+')){
    const o=parseCapture(q.slice(1));
    R.innerHTML='<div class="pal-head">New task</div><div class="pal-capture">'+captureChips(o)+'<div class="demo-note" style="margin-top:8px">↵ create task · ⇧↵ send to Inbox · tokens: <b>friday</b> <b>at 14:00</b> <b>2h</b> <b>#tag</b> <b>!high</b> <b>@project</b> <b>due mon</b></div></div>';
    PAL.items=[async()=>{ await mutate('POST','tasks',null,captureToTask(o)); await load(); toast('Task created: '+o.title); }]; return;
  }
  if(q.startsWith('>')){
    const qq=q.slice(1).trim();
    const C=v6Commands().map(c=>[fuzzyScore(qq,c[0]),c]).filter(x=>x[0]>=0).sort((a,b)=>b[0]-a[0]);
    R.innerHTML='<div class="pal-head">Commands</div>'+C.map((x,i)=>'<div class="pal-row" data-i="'+i+'"><span class="pal-ty">cmd</span><span class="pal-main">'+fuzzyMark(qq,x[1][0])+'</span>'+(x[1][2]?'<kbd>'+x[1][2]+'</kbd>':'')+'</div>').join('');
    PAL.items=C.map(x=>x[1][1]); palMark(); return;
  }
  const t0=performance.now();
  let res;
  if(q.trim()){
    res=v6SearchPool().map(p=>{ const a=fuzzyScore(q,p[1]), b=fuzzyScore(q,p[2]), c=String(p[4]||'').toLowerCase().includes(q.toLowerCase())?25:-1; return [Math.max(a,b>=0?b*.7:-1,c),p]; })
      .filter(x=>x[0]>=0).sort((a,b)=>b[0]-a[0]).slice(0,14);
    const cm=v6Commands().map(c=>[fuzzyScore(q,c[0]),c]).filter(x=>x[0]>=60).sort((a,b)=>b[0]-a[0]).slice(0,3);
    const ms=(performance.now()-t0).toFixed(1);
    R.innerHTML='<div class="pal-head">'+res.length+' result'+(res.length===1?'':'s')+' · '+ms+' ms</div>'+
      res.map((x,i)=>'<div class="pal-row" data-i="'+i+'"><span class="pal-ty">'+x[1][0]+'</span><span class="pal-main">'+fuzzyMark(q,x[1][1])+'<small>'+esc(x[1][2])+'</small></span></div>').join('')+
      (cm.length?'<div class="pal-head">Commands</div>'+cm.map((x,i)=>'<div class="pal-row" data-i="'+(res.length+i)+'"><span class="pal-ty">cmd</span><span class="pal-main">'+fuzzyMark(q,x[1][0])+'</span></div>').join(''):'')+
      (!res.length&&!cm.length?'<div class="empty" style="padding:22px">Nothing found — type <b>+ '+esc(q)+'</b> to create it as a task</div>':'');
    PAL.items=res.map(x=>x[1][3]).concat(cm.map(x=>x[1][1]));
  } else {
    const recent=(S.tasks||[]).filter(t=>t.status!=='Done').sort((a,b)=>(a.deadline||'9999').localeCompare(b.deadline||'9999')).slice(0,5).map(t=>['task',t.title,projName(t.project_id)||'',()=>editTask(t)]);
    const cmds=[['Start Focus / Zen session',()=>openFocusMode()],['Auto-plan today',()=>{setView('planner');autoPlanDay();}]];
    R.innerHTML='<div class="pal-head">Next up</div>'+recent.map((x,i)=>'<div class="pal-row" data-i="'+i+'"><span class="pal-ty">task</span><span class="pal-main">'+esc(x[1])+'<small>'+esc(x[2])+'</small></span></div>').join('')+
      '<div class="pal-head">Quick actions</div>'+cmds.map((c,i)=>'<div class="pal-row" data-i="'+(recent.length+i)+'"><span class="pal-ty">cmd</span><span class="pal-main">'+c[0]+'</span></div>').join('')+
      '<div class="pal-head">Tips</div><div class="pal-tip"><b>+ Read paper friday 2h #reading !high</b> creates a scheduled task · <b>&gt;</b> lists every command · <b>g</b> then a letter jumps to a view (<b>?</b> for all shortcuts)</div>';
    PAL.items=recent.map(x=>x[3]).concat(cmds.map(c=>c[1]));
  }
  palMark();
}
function palMark(scroll){
  document.querySelectorAll('#palres .pal-row').forEach(e=>{ const on=+e.dataset.i===PAL.sel; e.classList.toggle('sel',on); if(on&&scroll) e.scrollIntoView({block:'nearest'});
    e.onmouseenter=()=>{PAL.sel=+e.dataset.i;palMark();}; e.onclick=()=>{ const f=PAL.items[+e.dataset.i]; closePalette(); if(f) setTimeout(f,0); }; });
}
openCommandCenter=function(){ openPalette(''); };
function v6Shortcuts(){
  const ov=document.getElementById('ovl'),m=document.getElementById('modal');
  const rows=[['⌘K / Ctrl K','Universal search & commands'],['/','Filter current view'],['n','New item in current view'],['t','Switch theme'],['1 – 8','v5 views'],
    ['g d','Dashboard'],['g t','Tasks'],['g p','Day Planner'],['g y','Timeline'],['g m','Meetings'],['g n','Notes'],['g i','Inbox'],['c','Quick capture to Inbox'],['?','This help']];
  m.innerHTML='<div style="display:flex;justify-content:space-between;align-items:center"><h3>Keyboard shortcuts</h3><button class="btn ghost" onclick="closeRawModal()">Esc</button></div><div class="v6-keys">'+rows.map(r=>'<div><kbd>'+r[0]+'</kbd><span>'+r[1]+'</span></div>').join('')+'</div>';
  ov.classList.add('show'); ov.onclick=e=>{ if(e.target===ov) closeRawModal(); };
}
let V6_G=0;
window.addEventListener('keydown',e=>{
  if((e.metaKey||e.ctrlKey)&&!e.shiftKey&&!e.altKey&&e.key.toLowerCase()==='k'){ e.preventDefault(); e.stopImmediatePropagation(); const d=document.getElementById('palovl'); if(d&&d.classList.contains('show')) closePalette(); else openPalette(''); return; }
  const ae=document.activeElement, typing=ae&&(['INPUT','TEXTAREA','SELECT'].includes(ae.tagName)||ae.isContentEditable);
  if(typing||e.metaKey||e.ctrlKey||e.altKey) return;
  if(document.getElementById('ovl').classList.contains('show')) return;
  if(V6_G&&Date.now()-V6_G<1200){
    const m={d:'dash',t:'board',p:'planner',y:'timeline',m:'agenda',n:'notes',j:'projects',i:'inbox'}[e.key];
    V6_G=0; if(m){ e.preventDefault(); e.stopImmediatePropagation(); setView(m); } return;
  }
  if(e.key==='g'){ V6_G=Date.now(); e.preventDefault(); e.stopImmediatePropagation(); return; }
  if(e.key==='?'){ e.preventDefault(); e.stopImmediatePropagation(); v6Shortcuts(); return; }
  if(e.key==='c'){ e.preventDefault(); e.stopImmediatePropagation(); openPalette('+ '); return; }
},true);

function rInbox(el){
  const I=(S.inbox||[]).filter(x=>match(x.title+' '+x.source)).sort((a,b)=>(b.created_at||'').localeCompare(a.created_at||''));
  el.innerHTML=`<div class="chart-head"><div><h2 style="font-size:19px">Inbox</h2><div class="demo-note">Capture everything in one line, triage later. Also: <kbd>c</kbd> anywhere, or ⌘K then ⇧↵.</div></div><span class="chip" style="background:var(--accbg);color:var(--acc2)">${I.length} to triage</span></div>
  <div class="panel" style="margin-bottom:14px"><input id="inboxIn" style="width:100%;font-size:14px;padding:12px 14px" placeholder="Capture… e.g. Read paper friday 2h #reading !high @thesis   (Enter → Inbox · ⌘Enter → task directly)"><div id="inboxPrev" style="margin-top:10px;min-height:24px"></div></div>
  <div class="panel">${I.length?I.map(x=>{ const o=parseCapture(x.title);
    return `<div class="v6-irow"><div style="flex:1;min-width:0"><div style="font-weight:600;font-size:13px">${esc(x.title)}</div><div class="demo-note">${esc(x.source||'Capture')} · ${fmtd((x.created_at||'').slice(0,10))}</div><div style="margin-top:5px">${captureChips(o)}</div></div>
    <div class="v6-acts"><button class="btn ghost" onclick="inboxTo(${x.id},'task')">→ Task</button><button class="btn ghost" onclick="inboxTo(${x.id},'note')">→ Note</button><button class="btn ghost" title="Delete" onclick="inboxTo(${x.id},'drop')">✕</button></div></div>`;}).join('')
    :'<div class="empty">Inbox zero ✦ — nothing waiting.</div>'}</div>`;
  const inp=document.getElementById('inboxIn'), prev=document.getElementById('inboxPrev');
  inp.oninput=()=>{ prev.innerHTML=inp.value.trim()?captureChips(parseCapture(inp.value)):''; };
  inp.onkeydown=async e=>{ if(e.key!=='Enter'||!inp.value.trim()) return; const v=inp.value.trim(); inp.value=''; prev.innerHTML='';
    if(e.metaKey||e.ctrlKey){ await mutate('POST','tasks',null,captureToTask(parseCapture(v))); toast('Task created'); }
    else await mutate('POST','inbox',null,{title:v,source:'Capture'});
    await load(); const n=document.getElementById('inboxIn'); if(n) n.focus(); };
  inp.focus();
}
async function inboxTo(id,what){
  const x=byId('inbox',id); if(!x) return;
  if(what==='task'){ await mutate('POST','tasks',null,captureToTask(parseCapture(x.title))); await mutate('DELETE','inbox',id); toast('Task created'); }
  else if(what==='note'){ await mutate('POST','notes',null,{title:x.title,content:x.note||'',category:NOTECATDEFAULT,note_date:iso(new Date())}); await mutate('DELETE','inbox',id); toast('Note created'); }
  else if(what==='drop'){ await mutate('DELETE','inbox',id); toast('Removed'); }
  await load();
}

let PLANDATE=iso(new Date());
const PLAN_START=7*60, PLAN_END=22*60, PLAN_PX=1.1;
function planBlocks(day){
  const B=[];
  agendaItems().filter(x=>x.kind==='meeting'&&x.date===day).forEach(m=>{ const s=hm2min(m.time); if(s==null) return; const e=hm2min(m.end)||s+60; B.push({kind:'meeting',start:s,end:Math.max(e,s+15),title:m.title,src:m.src}); });
  (S.daily_tasks||[]).filter(d=>d.task_date===day&&d.task_time).forEach(d=>{ const s=hm2min(d.task_time); const e=hm2min(d.task_time_end)||s+30; B.push({kind:'daily',start:s,end:Math.max(e,s+15),title:d.title,src:d,done:d.done}); });
  (S.tasks||[]).filter(t=>t.planned_date===day&&t.planned_time).forEach(t=>{ const s=hm2min(t.planned_time); B.push({kind:'task',start:s,end:s+Math.max(15,+t.estimate_min||60),title:t.title,src:t,done:t.status==='Done'}); });
  return B.sort((a,b)=>a.start-b.start);
}
function rPlanner(el){
  const day=PLANDATE, B=planBlocks(day);
  const pool=(S.tasks||[]).filter(t=>t.status!=='Done'&&!(t.planned_date===day&&t.planned_time)).filter(t=>match(t.title+' '+(t.tags||'')))
    .sort((a,b)=>{ const pr={High:0,Normal:1,Low:2}; const ta=(a.planned_date===day?0:1), tb=(b.planned_date===day?0:1); return ta-tb||pr[a.priority]-pr[b.priority]||(a.deadline||'9999').localeCompare(b.deadline||'9999'); });
  const busyMin=B.filter(b=>b.kind!=='daily').reduce((s,b)=>s+(b.end-b.start),0), cap=8*60;
  const hours=[]; for(let h=PLAN_START/60;h<=PLAN_END/60;h++) hours.push(h);
  const H=(PLAN_END-PLAN_START)*PLAN_PX;
  const now=new Date(), nowMin=now.getHours()*60+now.getMinutes();
  const lanes=layoutLanes(B);
  el.innerHTML=`<div class="chart-head"><div><h2 style="font-size:19px">Day Planner</h2><div class="demo-note">Drag tasks into the day. Meetings (Google / iCloud) and timed routines are placed automatically. Click a block to edit, drag it to move.</div></div>
   <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><button class="btn ghost" onclick="PLANDATE=addDays(PLANDATE,-1);render()">‹</button><input type="date" value="${day}" onchange="PLANDATE=this.value;render()" style="width:150px"><button class="btn ghost" onclick="PLANDATE=iso(new Date());render()">Today</button><button class="btn ghost" onclick="PLANDATE=addDays(PLANDATE,1);render()">›</button><button class="btn pri" onclick="autoPlanDay()">⚡ Auto-plan</button></div></div>
  <div class="v6-plan">
   <div class="panel v6-pool"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px"><b style="font-size:13px">To schedule</b><span class="demo-note">${pool.length}</span></div>
    <div class="demo-note" style="margin-bottom:6px">Capacity ${fmtDur(busyMin)} / 8h</div><div class="planner-bar" style="margin-bottom:12px"><i style="width:${Math.min(100,busyMin/cap*100)}%;${busyMin>cap?'background:var(--red)':''}"></i></div>
    <div id="planPool">${pool.slice(0,40).map(t=>`<div class="v6-chipcard" draggable="true" data-task="${t.id}" ondblclick="editTask(byId('tasks',${t.id}))"><div style="font-size:12.5px;font-weight:600">${esc(t.title)}</div><div class="demo-note">${t.estimate_min?'~'+fmtDur(t.estimate_min):'no estimate · 1h'}${t.deadline?' · due '+fmtd(t.deadline):''}${t.planned_date===day?' · planned today':''}</div><span class="v6-pri" style="background:${PRICOL[t.priority]}"></span></div>`).join('')||'<div class="empty" style="padding:18px">All set ✦</div>'}</div>
    <div class="v6-unsched" id="planUnsched">Drop here to unschedule</div></div>
   <div class="panel" style="padding:12px 12px 12px 0;overflow:hidden"><div style="padding-left:14px;margin-bottom:8px;font-weight:650;font-size:13px">${new Date(day+'T00:00:00').toLocaleDateString('en-US',{weekday:'long',month:'long',day:'numeric'})}</div>
    <div class="v6-grid" style="height:${H}px"><div class="v6-hours">${hours.map(h=>`<div style="top:${(h*60-PLAN_START)*PLAN_PX}px">${pad2(h)}:00</div>`).join('')}</div>
     <div class="v6-lane" id="planLane">${hours.map(h=>`<div class="v6-hline" style="top:${(h*60-PLAN_START)*PLAN_PX}px"></div>`).join('')}
      ${day===iso(now)&&nowMin>PLAN_START&&nowMin<PLAN_END?`<div class="v6-now" style="top:${(nowMin-PLAN_START)*PLAN_PX}px"></div>`:''}
      ${B.map((b,i)=>{ const L=lanes[i]; const top=(Math.max(b.start,PLAN_START)-PLAN_START)*PLAN_PX, h=Math.max(18,(Math.min(b.end,PLAN_END)-Math.max(b.start,PLAN_START))*PLAN_PX-2);
        const st=b.kind==='meeting'?'background:var(--tealbg);color:var(--teal);border-color:color-mix(in srgb,var(--teal) 45%,transparent)':b.kind==='daily'?'background:var(--amberbg);color:var(--amber);border-color:color-mix(in srgb,var(--amber) 40%,transparent)':'background:var(--accbg);color:var(--txt);border-color:color-mix(in srgb,var(--acc) 50%,transparent)';
        const click=b.kind==='meeting'?`editMeeting(byId('meetings',${b.src.id}))`:b.kind==='daily'?`editDaily(byId('daily_tasks',${b.src.id}))`:`editTask(byId('tasks',${b.src.id}))`;
        return `<div class="v6-blk${b.done?' done':''}" ${b.kind==='task'?`draggable="true" data-task="${b.src.id}"`:''} style="top:${top}px;height:${h}px;left:calc(${L.col/L.cols*100}% + 6px);width:calc(${100/L.cols}% - 10px);${st}" onclick="${click}"><b>${min2hm(b.start)}–${min2hm(b.end)}</b> ${esc(b.title)}${b.kind==='task'?`<span class="v6-blk-acts"><button title="Focus" onclick="event.stopPropagation();focusOnTask(${b.src.id})">◎</button><button title="Unschedule" onclick="event.stopPropagation();unschedule(${b.src.id})">×</button></span>`:''}</div>`; }).join('')}
     </div></div></div>
  </div>`;
  plannerDnD();
}
function layoutLanes(B){
  const out=B.map(()=>({col:0,cols:1})); let group=[], gEnd=-1;
  const flush=()=>{ const cols=[]; group.forEach(i=>{ let c=0; while(cols[c]!=null&&cols[c]>B[i].start) c++; cols[c]=B[i].end; out[i].col=c; }); group.forEach(i=>out[i].cols=Math.max(1,cols.length)); group=[]; };
  B.forEach((b,i)=>{ if(b.start>=gEnd&&group.length) flush(); group.push(i); gEnd=Math.max(gEnd,b.end); });
  if(group.length) flush(); return out;
}
function plannerDnD(){
  document.querySelectorAll('[data-task][draggable]').forEach(d=>{ d.ondragstart=e=>{ e.dataTransfer.setData('text/plain',d.dataset.task); const r=d.getBoundingClientRect(); e.dataTransfer.setData('offset',String(d.classList.contains('v6-blk')?e.clientY-r.top:0)); d.classList.add('dragging'); }; d.ondragend=()=>d.classList.remove('dragging'); });
  const lane=document.getElementById('planLane'), un=document.getElementById('planUnsched'); if(!lane) return;
  lane.ondragover=e=>{ e.preventDefault(); lane.classList.add('drop'); }; lane.ondragleave=()=>lane.classList.remove('drop');
  lane.ondrop=async e=>{ e.preventDefault(); lane.classList.remove('drop'); const id=+e.dataTransfer.getData('text/plain'); const off=+(e.dataTransfer.getData('offset')||0);
    const r=lane.getBoundingClientRect(); let m=PLAN_START+(e.clientY-r.top-off)/PLAN_PX; m=Math.round(m/15)*15; m=Math.max(PLAN_START,Math.min(PLAN_END-15,m));
    const t=byId('tasks',id); if(!t) return; const body={planned_date:PLANDATE,planned_time:min2hm(m)}; if(!+t.estimate_min) body.estimate_min=60;
    await v6put('tasks',id,body); render(); load(); };
  un.ondragover=e=>{ e.preventDefault(); un.classList.add('drop'); }; un.ondragleave=()=>un.classList.remove('drop');
  un.ondrop=async e=>{ e.preventDefault(); un.classList.remove('drop'); unschedule(+e.dataTransfer.getData('text/plain')); };
}
async function unschedule(id){ await v6put('tasks',id,{planned_time:''}); render(); load(); }
function focusOnTask(id){ openFocusMode(); const s=document.getElementById('focusTaskSel'); if(s) s.value=String(id); const n=document.getElementById('focusTaskName'); const t=byId('tasks',id); if(n&&t) n.textContent=t.title; }
async function autoPlanDay(){
  const day=PLANDATE, B=planBlocks(day), busy=B.filter(b=>b.kind!=='daily').map(b=>[b.start,b.end]);
  const free=(s,e)=>busy.every(([a,b])=>e<=a||s>=b);
  const nowMin=day===iso(new Date())?Math.ceil((new Date().getHours()*60+new Date().getMinutes())/15)*15:0;
  const startDay=Math.max(9*60,nowMin), endDay=19*60;
  const pr={High:0,Normal:1,Low:2}, en={High:0,Medium:1,Low:2};
  const cand=(S.tasks||[]).filter(t=>t.status!=='Done'&&!(t.planned_date===day&&t.planned_time)&&(t.planned_date===day||!t.planned_date||t.planned_date<day||(t.deadline&&t.deadline<=addDays(day,3))))
    .sort((a,b)=>(a.planned_date===day?0:1)-(b.planned_date===day?0:1)||pr[a.priority]-pr[b.priority]||(a.deadline||'9999').localeCompare(b.deadline||'9999')||en[a.energy||'Medium']-en[b.energy||'Medium']);
  let used=busy.reduce((s,[a,b])=>s+(b-a),0), placed=0;
  for(const t of cand){
    const dur=Math.max(15,+t.estimate_min||60); if(used+dur>8*60) break;
    for(let s=startDay;s+dur<=endDay;s+=15){ if(free(s,s+dur+10)){ busy.push([s,s+dur+10]); used+=dur; placed++; await v6put('tasks',t.id,{planned_date:day,planned_time:min2hm(s),estimate_min:dur}); break; } }
  }
  toast(placed?`Planned ${placed} task${placed>1?'s':''} around your meetings`:'Nothing to place — the day is full or empty'); await load();
}

let TLDAYS=+(localStorage.getItem('m2_tldays')||120);
function rTimeline(el){
  const today=iso(new Date()), start=addDays(today,-30), end=addDays(today,TLDAYS-30), span=TLDAYS;
  const x=ds=>Math.max(0,Math.min(100,(new Date(ds+'T00:00:00')-new Date(start+'T00:00:00'))/864e5/span*100));
  const P=(S.projects||[]).filter(p=>match(p.title+' '+p.domain)).filter(p=>p.status!=='Done'||(p.deadline&&p.deadline>=start));
  const months=[]; { const d=new Date(start+'T00:00:00'); d.setDate(1); d.setMonth(d.getMonth()+1); while(iso(d)<end){ months.push(iso(d)); d.setMonth(d.getMonth()+1); } }
  const row=(p,i)=>{
    const T=(S.tasks||[]).filter(t=>t.project_id==p.id), done=T.filter(t=>t.status==='Done').length, pct=T.length?Math.round(done/T.length*100):0;
    const s=(p.created_at||today).slice(0,10), e=p.deadline||addDays(today,30);
    const col=projColor(p.id), l=x(s<start?start:s), w=Math.max(1.5,x(e)-l);
    const ms=(S.milestones||[]).filter(m=>m.project_id==p.id&&m.milestone_date&&m.milestone_date>=start&&m.milestone_date<=end);
    const dl=T.filter(t=>t.deadline&&t.status!=='Done'&&t.deadline>=start&&t.deadline<=end);
    return `<div class="v6-tlrow"><div class="v6-tlname" onclick="editProject(byId('projects',${p.id}))"><span class="dot" style="background:${col}"></span><div><div style="font-weight:600;font-size:12.5px">${esc(p.title)}</div><div class="demo-note">${pct}% · ${done}/${T.length} tasks${p.deadline?' · due '+fmtd(p.deadline):''}</div></div></div>
     <div class="v6-tltrack"><div class="v6-tlbar" style="left:${l}%;width:${w}%;border-color:${col};background:color-mix(in srgb,${col} 18%,transparent);${p.deadline?'':'border-style:dashed'}" onclick="editProject(byId('projects',${p.id}))"><i style="width:${pct}%;background:color-mix(in srgb,${col} 45%,transparent)"></i></div>
      ${dl.map(t=>`<span class="v6-tldot" title="${esc(t.title)} · ${fmtd(t.deadline)}" style="left:${x(t.deadline)}%;background:${t.deadline<today?'var(--red)':col}" onclick="editTask(byId('tasks',${t.id}))"></span>`).join('')}
      ${ms.map(m=>`<span class="v6-tlms${m.done?' done':''}" title="◆ ${esc(m.title)} · ${fmtd(m.milestone_date)}" style="left:${x(m.milestone_date)}%;background:${col}" onclick="editMilestone(byId('milestones',${m.id}))"></span><span class="v6-tlmslab" style="left:${x(m.milestone_date)}%">${esc(m.title)}</span>`).join('')}</div></div>`; };
  const loose=(S.milestones||[]).filter(m=>!m.project_id&&m.milestone_date&&m.milestone_date>=start&&m.milestone_date<=end);
  el.innerHTML=`<div class="chart-head"><div><h2 style="font-size:19px">Timeline</h2><div class="demo-note">Projects as bars (start → deadline, filled by % done) · ◆ milestones · ● task deadlines. Click anything to edit.</div></div>
   <div style="display:flex;gap:6px">${[90,120,180,365].map(d=>`<button class="btn ghost${TLDAYS===d?' on':''}" onclick="TLDAYS=${d};localStorage.setItem('m2_tldays',${d});render()">${d===365?'1 year':d+' days'}</button>`).join('')}<button class="btn pri" onclick="editMilestone(null,iso(new Date()))">+ Milestone</button></div></div>
   <div class="panel v6-tl"><div class="v6-tlrow v6-tlhead"><div class="v6-tlname"></div><div class="v6-tltrack">${months.filter(m=>Math.abs(x(m)-x(today))>4).map(m=>`<span class="v6-tlmonth" style="left:${x(m)}%">${new Date(m+'T00:00:00').toLocaleDateString('en-US',{month:'short'})}</span>`).join('')}<span class="v6-tltoday" style="left:${x(today)}%"><b>Today</b></span></div></div>
   ${P.length?P.map(row).join(''):'<div class="empty">No active projects — create one in Projects.</div>'}
   ${loose.length?`<div class="v6-tlrow"><div class="v6-tlname"><span class="dot" style="background:var(--dim)"></span><b style="font-size:12.5px">Other milestones</b></div><div class="v6-tltrack">${loose.map(m=>`<span class="v6-tlms" style="left:${x(m.milestone_date)}%;background:var(--amber)" title="${esc(m.title)}" onclick="editMilestone(byId('milestones',${m.id}))"></span><span class="v6-tlmslab" style="left:${x(m.milestone_date)}%">${esc(m.title)}</span>`).join('')}</div></div>`:''}
   <div class="v6-tlgrid">${months.map(m=>`<i style="left:${x(m)}%"></i>`).join('')}<i class="today" style="left:${x(today)}%"></i></div></div>`;
}





function v6DashStrip(){
  const today=iso(new Date());
  const inbox=(S.inbox||[]).length;
  const blocks=planBlocks(today).filter(b=>b.kind==='task'), nowMin=new Date().getHours()*60+new Date().getMinutes();
  const pr={High:0,Normal:1,Low:2};
  const next=blocks.find(b=>b.end>nowMin&&!b.done)?.src || (S.tasks||[]).filter(t=>t.status!=='Done').sort((a,b)=>(a.deadline||'9999').localeCompare(b.deadline||'9999')||pr[a.priority]-pr[b.priority])[0];
  const tile=(ic,n,l,sub,go)=>`<button class="v6-tile" onclick="${go}"><span class="v6-ic">${ic}</span><span><b>${n}</b><small>${l}</small>${sub?`<em>${sub}</em>`:''}</span></button>`;
  return `<div class="v6-strip">
    <div class="v6-next"><div class="demo-note">Next focus${blocks.length?` · ${blocks.length} block${blocks.length>1?'s':''} planned today`:''}</div><div class="v6-next-t">${next?esc(next.title):'Nothing planned'}</div>
     <div style="display:flex;gap:6px;margin-top:8px">${next?`<button class="btn pri" style="padding:6px 12px;font-size:12px" onclick="focusOnTask(${next.id})">◎ Focus</button>`:''}<button class="btn ghost" style="padding:6px 12px;font-size:12px" onclick="PLANDATE=iso(new Date());setView('planner')">Plan day</button></div></div>
  </div>`;
}

let PLC=null;
async function plReplan(){ await api('GET','/api/planner/replan'); toast('Today is planned'); await load(); }
async function plSettings(){ PLC=await api('GET','/api/planner/config');
  const D=['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'];
  modal('Planner settings',[
    {k:'wake',label:'Wake up',type:'time',half:true},{k:'leave',label:'Leave home',type:'time',half:true},
    {k:'am_start',label:'Morning work starts',type:'time',half:true},{k:'am_end',label:'Morning work ends',type:'time',half:true},
    {k:'pm_start',label:'Afternoon work starts',type:'time',half:true},{k:'pm_end',label:'Afternoon work ends',type:'time',half:true},
    {k:'meet_title',label:'Weekly meeting'},
    {k:'meet_day',label:'Meeting day',type:'select',options:D.map((d,i)=>[String(i),d]),half:true},
    {k:'meet_start',label:'Meeting starts',type:'time',half:true},{k:'meet_end',label:'Meeting ends',type:'time',half:true},
  ],{...PLC,meet_day:String(PLC.meet_day)},async o=>{ await api('GET','/api/planner/save?'+Object.entries(o).map(([k,v])=>k+'='+encodeURIComponent(v)).join('&')); toast('Planner saved — click Re-plan to apply today'); await load(); });
}
function plCard(){ return '<div class="panel" style="padding:12px 14px;margin-bottom:12px;display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap"><div><b style="font-size:14px">Day Planner</b><div class="demo-note">Fill today from your routine, your open tasks and your weekly meeting. Set your hours in Settings.</div></div><div style="display:flex;gap:6px"><button class="btn ghost" onclick="plSettings()">Settings</button><button class="btn" onclick="plReplan()">Re-plan today</button></div></div>'; }

const VA_FR={
"% actual focus vs planned estimates.":"% de concentration r\u00e9elle par rapport aux estimations.",
"(empty note)":"(note vide)",
"+ Add":"+ Ajouter",
"+ Add quote":"+ Ajouter une citation",
"+ Event":"+ \u00c9v\u00e9nement",
"+ Milestone":"+ Jalon",
"+ New":"+ Nouveau",
"+ New task":"+ Nouvelle t\u00e2che",
"1 hour":"1 heure",
"1 year":"1 an",
"Achievements":"R\u00e9ussites",
"Activate Focus / Zen Mode":"Activer le mode Focus / Zen",
"Active":"Actif",
"Active Projects":"Projets actifs",
"Add an event":"Ajouter un \u00e9v\u00e9nement",
"Add estimated minutes to tasks to compare plan vs reality.":"Ajoutez des minutes estim\u00e9es aux t\u00e2ches pour comparer le pr\u00e9vu et le r\u00e9el.",
"Add quote":"Ajouter une citation",
"Added":"Ajout\u00e9",
"Added to Inbox":"Ajout\u00e9 \u00e0 la bo\u00eete de r\u00e9ception",
"Added to favourites \u2014 it will appear more often":"Ajout\u00e9e aux favoris \u2014 elle appara\u00eetra plus souvent",
"Adjacent":"Voisin",
"Admin":"Administration",
"Administrative":"Administratif",
"Advisory Meeting":"R\u00e9union de direction",
"Afternoon work ends":"Fin du travail de l'apr\u00e8s-midi",
"Afternoon work starts":"D\u00e9but du travail de l'apr\u00e8s-midi",
"Aged cream paper":"Papier cr\u00e8me vieilli",
"Algebra":"Alg\u00e8bre",
"Align":"Aligner",
"Aligned equations":"\u00c9quations align\u00e9es",
"All":"Tous",
"All categories":"Toutes les cat\u00e9gories",
"All quotes":"Toutes les citations",
"All set \u2726":"Tout est pr\u00eat \u2726",
"Another quote":"Une autre citation",
"App-specific password \u2014 from appleid.apple.com, not your real Apple ID password":"Mot de passe pour app \u2014 sur appleid.apple.com, pas votre vrai mot de passe Apple",
"Archive":"Archiver",
"Attendees":"Participants",
"Audit + safe cleanup":"Audit + nettoyage s\u00fbr",
"Aurora mode":"Mode Aurora",
"Author":"Auteur",
"Auto-corrected \u00b7 saved":"Corrig\u00e9 automatiquement \u00b7 enregistr\u00e9",
"Auto-plan today":"Planifier aujourd'hui automatiquement",
"Automne mode":"Mode Automne",
"Autumn":"Automne",
"Award":"Prix",
"Back online":"De nouveau en ligne",
"Backed up to Drive at":"Sauvegard\u00e9 sur Drive \u00e0",
"Backing up\u2026":"Sauvegarde\u2026",
"Backlog":"En attente",
"Backup + Safe Clean":"Sauvegarde + nettoyage s\u00fbr",
"Backup to Drive":"Sauvegarder sur Drive",
"Best activity day":"Meilleur jour d'activit\u00e9",
"Black":"Noir",
"Bold":"Gras",
"Bullet list":"Liste \u00e0 puces",
"Cancel":"Annuler",
"Capacity":"Capacit\u00e9",
"Capture":"Saisir",
"Capture an idea":"Noter une id\u00e9e",
"Capture everything in one line, triage later. Also:":"Tout noter en une ligne, trier plus tard. Aussi :",
"Casual handwriting":"\u00c9criture d\u00e9contract\u00e9e",
"Category":"Cat\u00e9gorie",
"Center align":"Centrer",
"Centered text":"Texte centr\u00e9",
"Chapter":"Chapitre",
"Choose a task first":"Choisissez d'abord une t\u00e2che",
"Class":"Classe",
"Clean screen off":"\u00c9cran \u00e9pur\u00e9 d\u00e9sactiv\u00e9",
"Clean screen on \u00b7 Esc to exit":"\u00c9cran \u00e9pur\u00e9 activ\u00e9 \u00b7 \u00c9chap pour quitter",
"Cleaned safely \u00b7 backup created":"Nettoy\u00e9 en s\u00e9curit\u00e9 \u00b7 sauvegarde cr\u00e9\u00e9e",
"Cleanup failed":"\u00c9chec du nettoyage",
"Clear":"Effacer",
"Close":"Fermer",
"Code block":"Bloc de code",
"Collect online now":"Collecter en ligne maintenant",
"Collecting quotes online (Wikiquote + ZenQuotes)\u2026":"Collecte de citations en ligne (Wikiquote + ZenQuotes)\u2026",
"Command Center":"Centre de commandes",
"Commands":"Commandes",
"Compilation failed":"\u00c9chec de la compilation",
"Compile error":"Erreur de compilation",
"Compiling live as you type\u2026":"Compilation en direct pendant la saisie\u2026",
"Compiling\u2026":"Compilation\u2026",
"Completed tasks":"T\u00e2ches termin\u00e9es",
"Computation":"Calcul",
"Conference":"Conf\u00e9rence",
"Connected":"Connect\u00e9",
"Consistency turns small steps into real progress.":"La r\u00e9gularit\u00e9 transforme les petits pas en vrais progr\u00e8s.",
"Context":"Contexte",
"Could not read data health":"Impossible de lire l'\u00e9tat des donn\u00e9es",
"Create + estimate work":"Cr\u00e9er + estimer le travail",
"Create a task first":"Cr\u00e9ez d'abord une t\u00e2che",
"Customizable Colors":"Couleurs personnalisables",
"Cyber mode":"Mode Cyber",
"Daily Streak":"S\u00e9rie quotidienne",
"Daily Tasks":"T\u00e2ches quotidiennes",
"Daily activity":"Activit\u00e9 quotidienne",
"Daily focus average":"Concentration moyenne par jour",
"Daily summary time":"Heure du r\u00e9sum\u00e9 quotidien",
"Daily task/meeting summary":"R\u00e9sum\u00e9 quotidien des t\u00e2ches et r\u00e9unions",
"Dashboard":"Tableau de bord",
"Data Health":"\u00c9tat des donn\u00e9es",
"Data health":"\u00c9tat des donn\u00e9es",
"Day":"Jour",
"Day Planner":"Planificateur",
"Deadline":"\u00c9ch\u00e9ance",
"Delete":"Supprimer",
"Deleted":"Supprim\u00e9",
"Discipline today, freedom tomorrow.":"Discipline aujourd'hui, libert\u00e9 demain.",
"Do now":"\u00c0 faire maintenant",
"Does not repeat":"Ne se r\u00e9p\u00e8te pas",
"Done":"Termin\u00e9",
"Dotted paper":"Papier pointill\u00e9",
"Drag to resize":"Glisser pour redimensionner",
"Drop here to unschedule":"D\u00e9poser ici pour d\u00e9planifier",
"Edit":"Modifier",
"Edit daily item":"Modifier l'\u00e9l\u00e9ment quotidien",
"Edit event":"Modifier l'\u00e9v\u00e9nement",
"Edit milestone":"Modifier le jalon",
"Edit project":"Modifier le projet",
"Edit quote":"Modifier la citation",
"Edit task":"Modifier la t\u00e2che",
"Edit win":"Modifier la r\u00e9ussite",
"Elegant antique":"Ancien \u00e9l\u00e9gant",
"End":"Fin",
"End time":"Heure de fin",
"Energy":"\u00c9nergie",
"Equation":"\u00c9quation",
"Error":"Erreur",
"Error:":"Erreur :",
"Estimate variance":"\u00c9cart d'estimation",
"Estimated":"Estim\u00e9",
"Estimated / planned work":"Travail estim\u00e9 / pr\u00e9vu",
"Estimated time (minutes)":"Temps estim\u00e9 (minutes)",
"Event":"\u00c9v\u00e9nement",
"Event deleted":"\u00c9v\u00e9nement supprim\u00e9",
"Every proof counts \u2014 log your wins \ud83c\udfc6":"Chaque preuve compte \u2014 notez vos r\u00e9ussites \ud83c\udfc6",
"Everything":"Tout",
"Favourite":"Favori",
"Filter current view":"Filtrer la vue actuelle",
"Fine calligraphy":"Calligraphie fine",
"Finish session":"Terminer la session",
"Finish the focus session before closing":"Terminez la session de concentration avant de fermer",
"Fluid Animations":"Animations fluides",
"Focus":"Concentration",
"Focus Session":"Session de concentration",
"Focus session":"Session de concentration",
"Focus time saved":"Temps de concentration enregistr\u00e9",
"Focused work tracked":"Travail concentr\u00e9 suivi",
"Font / math renderer unavailable offline \u2014 simplified preview.":"Police / rendu math\u00e9matique indisponible hors ligne \u2014 aper\u00e7u simplifi\u00e9.",
"Footnote":"Note de bas de page",
"Footnote text:":"Texte de la note :",
"Fountain pen blue":"Bleu stylo plume",
"Fri":"Ven",
"Friday":"Vendredi",
"Full":"Complet",
"General":"G\u00e9n\u00e9ral",
"Generating image\u2026":"G\u00e9n\u00e9ration de l'image\u2026",
"Go to Daily Tasks":"Aller aux t\u00e2ches quotidiennes",
"Go to Dashboard":"Aller au tableau de bord",
"Go to Day Planner":"Aller au planificateur",
"Go to Meetings":"Aller aux r\u00e9unions",
"Go to Notes":"Aller aux notes",
"Go to Projects":"Aller aux projets",
"Go to Tasks":"Aller aux t\u00e2ches",
"Go to Timeline":"Aller \u00e0 la chronologie",
"Good":"Bien",
"Grid paper":"Papier quadrill\u00e9",
"Handwrite note":"Note manuscrite",
"Header 1":"Titre 1",
"Header 2":"Titre 2",
"Heading":"Titre",
"Health":"Sant\u00e9",
"Hidden":"Masqu\u00e9",
"Hide":"Masquer",
"Hide distractions and stay focused.":"Masquez les distractions et restez concentr\u00e9.",
"High":"Haute",
"High-tech \u00b7 Futuristic \u00b7 Focused":"High-tech \u00b7 Futuriste \u00b7 Concentr\u00e9",
"Highlight":"Surligner",
"Horizontal rule":"Ligne horizontale",
"Idle":"Inactif",
"Image export failed.":"\u00c9chec de l'export de l'image.",
"Image export unavailable \u2014 try \"Export PDF\" instead.":"Export d'image indisponible \u2014 essayez plut\u00f4t \u00ab Export PDF \u00bb.",
"Image exported \u2713":"Image export\u00e9e \u2713",
"Import":"Importer",
"Important, not urgent":"Important, pas urgent",
"In Progress":"En cours",
"In Review":"En relecture",
"Inbox":"Bo\u00eete de r\u00e9ception",
"Inbox zero \u2726 \u2014 nothing waiting.":"Bo\u00eete vide \u2726 \u2014 rien en attente.",
"Ink":"Encre",
"Irregularity":"Irr\u00e9gularit\u00e9",
"Italic":"Italique",
"Items":"\u00c9l\u00e9ments",
"Key":"Cl\u00e9",
"Keyboard shortcuts":"Raccourcis clavier",
"Last":"Dernier",
"Leave home":"D\u00e9part de la maison",
"Library":"Biblioth\u00e8que",
"Lined paper":"Papier lign\u00e9",
"Link":"Lien",
"Link URL:":"URL du lien :",
"Linked from \u2190":"Li\u00e9 depuis \u2190",
"Links \u2192":"Liens \u2192",
"Loading font and math renderer\u2026":"Chargement de la police et du rendu math\u00e9matique\u2026",
"Location":"Lieu",
"Low":"Basse",
"Mathematics":"Math\u00e9matiques",
"Media":"M\u00e9dias",
"Medium":"Moyenne",
"Meeting day":"Jour de r\u00e9union",
"Meeting ends":"Fin de la r\u00e9union",
"Meeting reminders":"Rappels de r\u00e9union",
"Meeting starts":"D\u00e9but de la r\u00e9union",
"Meeting time":"Heure de la r\u00e9union",
"Meetings":"R\u00e9unions",
"Milestone":"Jalon",
"Milestone deleted":"Jalon supprim\u00e9",
"Mine":"Les miens",
"Modern \u00b7 Elegant \u00b7 Inspiring":"Moderne \u00b7 \u00c9l\u00e9gant \u00b7 Inspirant",
"Mon":"Lun",
"Monday":"Lundi",
"Month insights":"Analyse du mois",
"Monthly Productivity":"Productivit\u00e9 mensuelle",
"Monthly productivity chart":"Graphique de productivit\u00e9 mensuelle",
"Morning work ends":"Fin du travail du matin",
"Morning work starts":"D\u00e9but du travail du matin",
"Move to\u2026":"D\u00e9placer vers\u2026",
"Moved to":"D\u00e9plac\u00e9 vers",
"Natural cursive":"Cursive naturelle",
"New":"Nouveau",
"New daily item":"Nouvel \u00e9l\u00e9ment quotidien",
"New event":"Nouvel \u00e9v\u00e9nement",
"New ideas":"Nouvelles id\u00e9es",
"New item in current view":"Nouvel \u00e9l\u00e9ment dans la vue actuelle",
"New meeting":"Nouvelle r\u00e9union",
"New milestone":"Nouveau jalon",
"New note":"Nouvelle note",
"New project":"Nouveau projet",
"New task":"Nouvelle t\u00e2che",
"New win":"Nouvelle r\u00e9ussite",
"Next focus":"Prochaine concentration",
"Next up":"\u00c0 suivre",
"Night mode":"Mode nuit",
"No":"Non",
"No active projects \u2014 create one in Projects.":"Aucun projet actif \u2014 cr\u00e9ez-en un dans Projets.",
"No items for this day \u2014 add your routine":"Aucun \u00e9l\u00e9ment pour ce jour \u2014 ajoutez votre routine",
"No new quotes:":"Pas de nouvelles citations :",
"No note with this title yet":"Aucune note avec ce titre",
"No notes":"Aucune note",
"No notes yet":"Aucune note pour l'instant",
"No projects \u2014 create one with + New":"Aucun projet \u2014 cr\u00e9ez-en un avec + Nouveau",
"No quote here.":"Aucune citation ici.",
"No task yet.":"Aucune t\u00e2che pour l'instant.",
"No tasks yet":"Aucune t\u00e2che pour l'instant",
"No upcoming meetings":"Aucune r\u00e9union \u00e0 venir",
"Normal":"Normale",
"Not enough tracked activity yet.":"Pas encore assez d'activit\u00e9 suivie.",
"Not urgent + lower priority":"Pas urgent + priorit\u00e9 basse",
"Note created":"Note cr\u00e9\u00e9e",
"Note details":"D\u00e9tails de la note",
"Note graph":"Graphe des notes",
"Note not found":"Note introuvable",
"Note saved":"Note enregistr\u00e9e",
"Nothing found \u2014 type":"Rien trouv\u00e9 \u2014 tapez",
"Nothing here":"Rien ici",
"Nothing planned":"Rien de pr\u00e9vu",
"Nothing scheduled \u2014 click + Event to add":"Rien de pr\u00e9vu \u2014 cliquez sur + \u00c9v\u00e9nement pour ajouter",
"Nothing to place \u2014 the day is full or empty":"Rien \u00e0 placer \u2014 la journ\u00e9e est pleine ou vide",
"Numbered list":"Liste num\u00e9rot\u00e9e",
"Off":"D\u00e9sactiv\u00e9",
"Office Hours":"Heures de bureau",
"On":"Activ\u00e9",
"On Hold":"En pause",
"One task. One timer. No clutter.":"Une t\u00e2che. Un minuteur. Rien d'autre.",
"Open":"Ouvrir",
"Open Tasks":"T\u00e2ches ouvertes",
"Other":"Autre",
"Other milestones":"Autres jalons",
"Over capacity. Consider moving lower-priority work.":"Capacit\u00e9 d\u00e9pass\u00e9e. Pensez \u00e0 d\u00e9placer le travail moins prioritaire.",
"Overdue":"En retard",
"Overview":"Vue d'ensemble",
"PDF preview":"Aper\u00e7u PDF",
"Page break":"Saut de page",
"Paper":"Article",
"Personal":"Personnel",
"Philosophy":"Philosophie",
"Plan day":"Planifier la journ\u00e9e",
"Planned":"Pr\u00e9vu",
"Planned time, actual focus, meetings, completions and routines. Completion history is recorded precisely from v5 onward.":"Temps pr\u00e9vu, concentration r\u00e9elle, r\u00e9unions, t\u00e2ches termin\u00e9es et routines. L'historique est enregistr\u00e9 pr\u00e9cis\u00e9ment depuis la v5.",
"Planned work day":"Journ\u00e9e de travail pr\u00e9vue",
"Planner saved \u2014 click Re-plan to apply today":"Planner enregistr\u00e9 \u2014 cliquez sur Re-planifier pour l'appliquer aujourd'hui",
"Planner settings":"R\u00e9glages du Planner",
"Primary color adapts automatically to the active theme.":"La couleur principale s'adapte automatiquement au th\u00e8me actif.",
"Priority":"Priorit\u00e9",
"Priority Matrix":"Matrice des priorit\u00e9s",
"Productivity Analytics":"Analyse de productivit\u00e9",
"Progress Overview":"Vue d'ensemble des progr\u00e8s",
"Project":"Projet",
"Project Progress":"Avancement des projets",
"Project deleted":"Projet supprim\u00e9",
"Project:":"Projet :",
"Projects":"Projets",
"Projects as bars (start \u2192 deadline, filled by % done) \u00b7 \u25c6 milestones \u00b7 \u25cf task deadlines. Click anything to edit.":"Projets en barres (d\u00e9but \u2192 \u00e9ch\u00e9ance, remplies selon le % termin\u00e9) \u00b7 \u25c6 jalons \u00b7 \u25cf \u00e9ch\u00e9ances des t\u00e2ches. Cliquez sur un \u00e9l\u00e9ment pour le modifier.",
"Proof":"Preuve",
"Quick / delegate":"Rapide / d\u00e9l\u00e9guer",
"Quick Notes":"Notes rapides",
"Quick Themes":"Th\u00e8mes rapides",
"Quick actions":"Actions rapides",
"Quick capture":"Saisie rapide",
"Quick capture to Inbox":"Saisie rapide vers la bo\u00eete de r\u00e9ception",
"Quote":"Citation",
"Quote deleted":"Citation supprim\u00e9e",
"Quote hidden \u2014 it will not be shown again":"Citation masqu\u00e9e \u2014 elle ne sera plus affich\u00e9e",
"Quote saved":"Citation enregistr\u00e9e",
"Quote shown again":"Citation affich\u00e9e de nouveau",
"Quoted text":"Texte cit\u00e9",
"Quotes":"Citations",
"Quotes \u2014 manage / collect":"Citations \u2014 g\u00e9rer / collecter",
"Re-plan today":"Re-planifier aujourd'hui",
"Read":"Lu",
"Reading":"Lecture",
"Ready to focus":"Pr\u00eat \u00e0 se concentrer",
"Recent Wins":"R\u00e9ussites r\u00e9centes",
"Reference":"R\u00e9f\u00e9rence",
"References":"R\u00e9f\u00e9rences",
"Remind before meetings":"Rappel avant les r\u00e9unions",
"Removed":"Retir\u00e9",
"Removed from favourites":"Retir\u00e9e des favoris",
"Repeat until":"R\u00e9p\u00e9ter jusqu'au",
"Repeats":"R\u00e9p\u00e9tition",
"Research":"Recherche",
"Result":"R\u00e9sultat",
"Results":"R\u00e9sultats",
"Review":"Relecture",
"Routine completions":"Routines accomplies",
"Routine done today:":"Routine faite aujourd'hui :",
"Safe cleanup creates a database backup first. Duplicate-looking tasks are reported, not auto-deleted.":"Le nettoyage s\u00fbr cr\u00e9e d'abord une sauvegarde de la base. Les t\u00e2ches qui semblent en double sont signal\u00e9es, pas supprim\u00e9es.",
"Sat":"Sam",
"Saturday":"Samedi",
"Save":"Enregistrer",
"Saved":"Enregistr\u00e9",
"Saved \u2014 repeats weekly":"Enregistr\u00e9 \u2014 se r\u00e9p\u00e8te chaque semaine",
"Schedule":"Planifier",
"Schedule tasks with a planned day + estimate to use workload planning.":"Planifiez les t\u00e2ches avec un jour pr\u00e9vu + une estimation pour utiliser la planification de charge.",
"Search":"Rechercher",
"Search a quote or an author\u2026":"Rechercher une citation ou un auteur\u2026",
"Search anything...":"Rechercher\u2026",
"Section heading":"Titre de section",
"Select a note on the left, or create one with a category's + button (or + New above)":"Choisissez une note \u00e0 gauche, ou cr\u00e9ez-en une avec le bouton + d'une cat\u00e9gorie (ou + Nouveau en haut)",
"Seminar":"S\u00e9minaire",
"Seminar Talk":"Expos\u00e9 de s\u00e9minaire",
"Sepia":"S\u00e9pia",
"Session complete \u2014 saved to your analytics.":"Session termin\u00e9e \u2014 enregistr\u00e9e dans vos analyses.",
"Session finished \u2014 time saved.":"Session termin\u00e9e \u2014 temps enregistr\u00e9.",
"Settings":"R\u00e9glages",
"Shopping":"Achats",
"Shortcuts & Productivity":"Raccourcis et productivit\u00e9",
"Shown on the dashboard, changing at each visit (\u21bb to change now). \u2605 favourites appear more often. New quotes are collected online every week from Wikiquote (mathematicians, scientists, philosophers) and ZenQuotes.":"Affich\u00e9es sur le tableau de bord, elles changent \u00e0 chaque visite (\u21bb pour changer maintenant). Les \u2605 favorites apparaissent plus souvent. De nouvelles citations sont collect\u00e9es chaque semaine sur Wikiquote (math\u00e9maticiens, scientifiques, philosophes) et ZenQuotes.",
"Smooth transitions \u00b7 hover effects \u00b7 micro-animations":"Transitions douces \u00b7 effets de survol \u00b7 micro-animations",
"Start":"D\u00e9but",
"Start Focus / Zen session":"D\u00e9marrer une session Focus / Zen",
"Start a timed session":"D\u00e9marrer une session chronom\u00e9tr\u00e9e",
"Start focus":"D\u00e9marrer la concentration",
"Start time":"Heure de d\u00e9but",
"Start timer":"D\u00e9marrer le minuteur",
"Starting":"D\u00e9marrage",
"Starting\u2026":"D\u00e9marrage\u2026",
"Status":"Statut",
"Still offline \u2014 changes are saved on this device":"Toujours hors ligne \u2014 les modifications sont enregistr\u00e9es sur cet appareil",
"Stop timer":"Arr\u00eater le minuteur",
"Strikethrough":"Barr\u00e9",
"Subheading":"Sous-titre",
"Subscript":"Indice",
"Subsection heading":"Titre de sous-section",
"Subsubsection heading":"Titre de sous-sous-section",
"Subtasks \u2014 one per line, \"[x] done\" / \"[ ] todo\"":"Sous-t\u00e2ches \u2014 une par ligne, \u00ab [x] fait \u00bb / \u00ab [ ] \u00e0 faire \u00bb",
"Sun":"Dim",
"Sunday":"Dimanche",
"Superscript":"Exposant",
"Switch between LaTeX source and a Word-style rich text editor":"Basculer entre la source LaTeX et un \u00e9diteur de texte enrichi de type Word",
"Switch theme":"Changer de th\u00e8me",
"Switch theme (Aurora \u00b7 Automne \u00b7 Cyber)":"Changer de th\u00e8me (Aurora \u00b7 Automne \u00b7 Cyber)",
"Sync Google Calendar":"Synchroniser Google Agenda",
"Synced":"Synchronis\u00e9",
"Syncing\u2026":"Synchronisation\u2026",
"Table":"Tableau",
"Tags (comma separated)":"\u00c9tiquettes (s\u00e9par\u00e9es par des virgules)",
"Tags (comma-separated)":"\u00c9tiquettes (s\u00e9par\u00e9es par des virgules)",
"Tap to retry sync":"Touchez pour relancer la synchronisation",
"Task":"T\u00e2che",
"Task created":"T\u00e2che cr\u00e9\u00e9e",
"Task created:":"T\u00e2che cr\u00e9\u00e9e :",
"Task deleted":"T\u00e2che supprim\u00e9e",
"Task updated":"T\u00e2che mise \u00e0 jour",
"Tasks":"T\u00e2ches",
"Tasks Completed":"T\u00e2ches termin\u00e9es",
"Tasks Today":"T\u00e2ches du jour",
"Tasks completed this month":"T\u00e2ches termin\u00e9es ce mois-ci",
"Teaching":"Enseignement",
"Team Meeting":"R\u00e9union d'\u00e9quipe",
"Test notification sent":"Notification de test envoy\u00e9e",
"Text color":"Couleur du texte",
"The quote is empty":"La citation est vide",
"Theme":"Th\u00e8me",
"Thesis Defense":"Soutenance de th\u00e8se",
"This help":"Cette aide",
"This week":"Cette semaine",
"Thu":"Jeu",
"Thursday":"Jeudi",
"Time: plan vs reality":"Temps : pr\u00e9vu et r\u00e9el",
"Timeline":"Chronologie",
"Tips":"Astuces",
"Title":"Titre",
"Title is required":"Le titre est obligatoire",
"To Do":"\u00c0 faire",
"To schedule":"\u00c0 planifier",
"Today":"Aujourd'hui",
"Today planned":"Pr\u00e9vu aujourd'hui",
"Today's Tasks":"T\u00e2ches du jour",
"Toggle clean screen":"Basculer l'\u00e9cran \u00e9pur\u00e9",
"Tracked workload":"Charge suivie",
"Tue":"Mar",
"Tuesday":"Mardi",
"Turn ideas into reality.":"Transformez les id\u00e9es en r\u00e9alit\u00e9.",
"Underline":"Souligner",
"Universal search & commands":"Recherche universelle et commandes",
"Unknown":"Inconnu",
"Unsaved changes\u2026":"Modifications non enregistr\u00e9es\u2026",
"Unschedule":"D\u00e9planifier",
"Untitled":"Sans titre",
"Upcoming":"\u00c0 venir",
"Upcoming Meetings":"R\u00e9unions \u00e0 venir",
"Updated":"Mis \u00e0 jour",
"Urgent, lower priority":"Urgent, priorit\u00e9 plus basse",
"VanoAtlas server unreachable":"Serveur VanoAtlas injoignable",
"View all":"Tout voir",
"Wait for the compile to finish first":"Attendez d'abord la fin de la compilation",
"Waiting":"En attente",
"Wake up":"R\u00e9veil",
"Wallpaper follows the selected theme.":"Le fond d'\u00e9cran suit le th\u00e8me choisi.",
"Warm \u00b7 Natural \u00b7 Focused":"Chaleureux \u00b7 Naturel \u00b7 Concentr\u00e9",
"Wed":"Mer",
"Wednesday":"Mercredi",
"Week":"Semaine",
"Weekly (e.g. a course)":"Hebdomadaire (par ex. un cours)",
"Weekly meeting":"R\u00e9union hebdomadaire",
"Workload planner":"Planificateur de charge",
"Workshop":"Atelier",
"Write in Markdown or LaTeX\u2026":"\u00c9crivez en Markdown ou en LaTeX\u2026",
"Writing":"R\u00e9daction",
"Writing style":"Style d'\u00e9criture",
"Year":"Ann\u00e9e",
"Yes":"Oui",
"Your session is logged as actual task time.":"Votre session est enregistr\u00e9e comme temps r\u00e9el pass\u00e9 sur la t\u00e2che.",
"Zen Mode":"Mode Zen",
"anywhere, or \u2318K then \u21e7\u21b5.":"n'importe o\u00f9, ou \u2318K puis \u21e7\u21b5.",
"around your meetings":"autour de vos r\u00e9unions",
"completed tasks":"t\u00e2ches termin\u00e9es",
"full readings":"lectures compl\u00e8tes",
"no note":"aucune note",
"no time logged":"aucun temps enregistr\u00e9",
"open task":"t\u00e2che ouverte",
"planned today":"pr\u00e9vu aujourd'hui",
"to create it as a task":"pour en faire une t\u00e2che",
"\u2014 none \u2014":"\u2014 aucun \u2014",
"\u25cf offline":"\u25cf hors ligne",
"\u2605 Favourites":"\u2605 Favoris",
"\u26a1 Auto-plan":"\u26a1 Planification auto",
"\u2913 Export PDF":"\u2913 Exporter en PDF",
"\ud83d\udcdd Word mode":"\ud83d\udcdd Mode Word",
"\ud83d\udd00 Shuffle variation":"\ud83d\udd00 Varier",
"\ud83d\udd78 Graph":"\ud83d\udd78 Graphe",
"\ud83d\uddbc Export image":"\ud83d\uddbc Exporter l'image",
"Good morning":"Bonjour",
"Good afternoon":"Bon apr\u00e8s-midi",
"Good evening":"Bonsoir",
"Remove":"Retirer",
"remove":"retirer",
"Re-plan":"Re-planifier",
"Accept":"Accepter",
"Back":"Retour",
"Next":"Suivant",
"Add":"Ajouter",
"Meeting":"R\u00e9union",
"Wake up \u00b7 water, stretch":"R\u00e9veil \u00b7 eau, \u00e9tirements",
"Breakfast & get ready":"Petit-d\u00e9jeuner et pr\u00e9paration",
"Break \u00b7 walk, water":"Pause \u00b7 marche, eau",
"Lunch break":"Pause du midi",
"Wrap-up: mark what is done, plan tomorrow":"Bilan : cocher ce qui est fait, pr\u00e9parer demain",
"Prepare the meeting: progress since last week, open questions, next steps":"Pr\u00e9parer la r\u00e9union : progr\u00e8s depuis la semaine derni\u00e8re, questions ouvertes, prochaines \u00e9tapes",
"Write the meeting notes and the action items":"R\u00e9diger le compte rendu et les actions \u00e0 faire",
"Run":"Lancer",
"Following":"Abonnements",
"Manage":"G\u00e9rer",
"Themes":"Th\u00e8mes",
"Ivory":"Ivoire",
"Midnight":"Minuit",
"Ocean":"Oc\u00e9an",
"Forest":"For\u00eat",
"Calm \u00b7 Editorial \u00b7 Clear":"Calme \u00b7 \u00c9ditorial \u00b7 Clair",
"Dark \u00b7 Refined \u00b7 Quiet":"Sombre \u00b7 Raffin\u00e9 \u00b7 Silencieux",
"Deep \u00b7 Fluid \u00b7 Serene":"Profond \u00b7 Fluide \u00b7 Serein",
"Soft \u00b7 Light \u00b7 Gentle":"Doux \u00b7 Lumineux \u00b7 D\u00e9licat",
"Cool \u00b7 Clean \u00b7 Precise":"Frais \u00b7 Net \u00b7 Pr\u00e9cis",
"Grounded \u00b7 Natural \u00b7 Calm":"Ancr\u00e9 \u00b7 Naturel \u00b7 Calme",
"\u2192 Task":"\u2192 T\u00e2che",
"waiting":"en attente",
"Reconnect":"Reconnecter",
"Test":"Tester",
"this month":"ce mois-ci",
"Deep":"Approfondi",
"Stop":"Arr\u00eater",
"Daily":"Chaque jour"
};
const VA_FRAG=[
["Shown on the dashboard, changing at each visit (\u21bb to change now). \u2605 favourites appear more often. New quotes are collected online every week from Wikiquote (mathematicians, scientists, philosophers) and ZenQuotes.","Affich\u00e9es sur le tableau de bord, elles changent \u00e0 chaque visite (\u21bb pour changer maintenant). Les \u2605 favorites apparaissent plus souvent. De nouvelles citations sont collect\u00e9es chaque semaine sur Wikiquote (math\u00e9maticiens, scientifiques, philosophes) et ZenQuotes."],
["Planned time, actual focus, meetings, completions and routines. Completion history is recorded precisely from v5 onward.","Temps pr\u00e9vu, concentration r\u00e9elle, r\u00e9unions, t\u00e2ches termin\u00e9es et routines. L'historique est enregistr\u00e9 pr\u00e9cis\u00e9ment depuis la v5."],
["Projects as bars (start \u2192 deadline, filled by % done) \u00b7 \u25c6 milestones \u00b7 \u25cf task deadlines. Click anything to edit.","Projets en barres (d\u00e9but \u2192 \u00e9ch\u00e9ance, remplies selon le % termin\u00e9) \u00b7 \u25c6 jalons \u00b7 \u25cf \u00e9ch\u00e9ances des t\u00e2ches. Cliquez sur un \u00e9l\u00e9ment pour le modifier."],
["Safe cleanup creates a database backup first. Duplicate-looking tasks are reported, not auto-deleted.","Le nettoyage s\u00fbr cr\u00e9e d'abord une sauvegarde de la base. Les t\u00e2ches qui semblent en double sont signal\u00e9es, pas supprim\u00e9es."],
["Select a note on the left, or create one with a category's + button (or + New above)","Choisissez une note \u00e0 gauche, ou cr\u00e9ez-en une avec le bouton + d'une cat\u00e9gorie (ou + Nouveau en haut)"],
["App-specific password \u2014 from appleid.apple.com, not your real Apple ID password","Mot de passe pour app \u2014 sur appleid.apple.com, pas votre vrai mot de passe Apple"],
["Prepare the meeting: progress since last week, open questions, next steps","Pr\u00e9parer la r\u00e9union : progr\u00e8s depuis la semaine derni\u00e8re, questions ouvertes, prochaines \u00e9tapes"],
["Schedule tasks with a planned day + estimate to use workload planning.","Planifiez les t\u00e2ches avec un jour pr\u00e9vu + une estimation pour utiliser la planification de charge."],
["Font / math renderer unavailable offline \u2014 simplified preview.","Police / rendu math\u00e9matique indisponible hors ligne \u2014 aper\u00e7u simplifi\u00e9."],
["Switch between LaTeX source and a Word-style rich text editor","Basculer entre la source LaTeX et un \u00e9diteur de texte enrichi de type Word"],
["Add estimated minutes to tasks to compare plan vs reality.","Ajoutez des minutes estim\u00e9es aux t\u00e2ches pour comparer le pr\u00e9vu et le r\u00e9el."],
["Primary color adapts automatically to the active theme.","La couleur principale s'adapte automatiquement au th\u00e8me actif."],
["Smooth transitions \u00b7 hover effects \u00b7 micro-animations","Transitions douces \u00b7 effets de survol \u00b7 micro-animations"],
["Image export unavailable \u2014 try \"Export PDF\" instead.","Export d'image indisponible \u2014 essayez plut\u00f4t \u00ab Export PDF \u00bb."],
["Capture everything in one line, triage later. Also:","Tout noter en une ligne, trier plus tard. Aussi :"],
["Over capacity. Consider moving lower-priority work.","Capacit\u00e9 d\u00e9pass\u00e9e. Pensez \u00e0 d\u00e9placer le travail moins prioritaire."],
["Collecting quotes online (Wikiquote + ZenQuotes)\u2026","Collecte de citations en ligne (Wikiquote + ZenQuotes)\u2026"],
["Consistency turns small steps into real progress.","La r\u00e9gularit\u00e9 transforme les petits pas en vrais progr\u00e8s."],
["Still offline \u2014 changes are saved on this device","Toujours hors ligne \u2014 les modifications sont enregistr\u00e9es sur cet appareil"],
["Subtasks \u2014 one per line, \"[x] done\" / \"[ ] todo\"","Sous-t\u00e2ches \u2014 une par ligne, \u00ab [x] fait \u00bb / \u00ab [ ] \u00e0 faire \u00bb"],
["Added to favourites \u2014 it will appear more often","Ajout\u00e9e aux favoris \u2014 elle appara\u00eetra plus souvent"],
["No active projects \u2014 create one in Projects.","Aucun projet actif \u2014 cr\u00e9ez-en un dans Projets."],
["Planner saved \u2014 click Re-plan to apply today","Planner enregistr\u00e9 \u2014 cliquez sur Re-planifier pour l'appliquer aujourd'hui"],
["Write the meeting notes and the action items","R\u00e9diger le compte rendu et les actions \u00e0 faire"],
["Nothing to place \u2014 the day is full or empty","Rien \u00e0 placer \u2014 la journ\u00e9e est pleine ou vide"],
["Session complete \u2014 saved to your analytics.","Session termin\u00e9e \u2014 enregistr\u00e9e dans vos analyses."],
["Your session is logged as actual task time.","Votre session est enregistr\u00e9e comme temps r\u00e9el pass\u00e9 sur la t\u00e2che."],
["Quote hidden \u2014 it will not be shown again","Citation masqu\u00e9e \u2014 elle ne sera plus affich\u00e9e"],
["Wrap-up: mark what is done, plan tomorrow","Bilan : cocher ce qui est fait, pr\u00e9parer demain"],
["No items for this day \u2014 add your routine","Aucun \u00e9l\u00e9ment pour ce jour \u2014 ajoutez votre routine"],
["Nothing scheduled \u2014 click + Event to add","Rien de pr\u00e9vu \u2014 cliquez sur + \u00c9v\u00e9nement pour ajouter"],
["minutes/day across this calendar month.","minutes par jour sur ce mois."],
["Finish the focus session before closing","Terminez la session de concentration avant de fermer"],
["Switch theme (Aurora \u00b7 Automne \u00b7 Cyber)","Changer de th\u00e8me (Aurora \u00b7 Automne \u00b7 Cyber)"],
["minutes remain in an 8-hour capacity.","minutes restent sur une capacit\u00e9 de 8 heures."],
["Wallpaper follows the selected theme.","Le fond d'\u00e9cran suit le th\u00e8me choisi."],
["% actual focus vs planned estimates.","% de concentration r\u00e9elle par rapport aux estimations."],
["Every proof counts \u2014 log your wins \ud83c\udfc6","Chaque preuve compte \u2014 notez vos r\u00e9ussites \ud83c\udfc6"],
["Wait for the compile to finish first","Attendez d'abord la fin de la compilation"],
["Discipline today, freedom tomorrow.","Discipline aujourd'hui, libert\u00e9 demain."],
["Hide distractions and stay focused.","Masquez les distractions et restez concentr\u00e9."],
["No projects \u2014 create one with + New","Aucun projet \u2014 cr\u00e9ez-en un avec + Nouveau"],
["High-tech \u00b7 Futuristic \u00b7 Focused","High-tech \u00b7 Futuriste \u00b7 Concentr\u00e9"],
["Not enough tracked activity yet.","Pas encore assez d'activit\u00e9 suivie."],
["One task. One timer. No clutter.","Une t\u00e2che. Un minuteur. Rien d'autre."],
["across focused work + meetings.","en travail concentr\u00e9 + r\u00e9unions."],
["Cleaned safely \u00b7 backup created","Nettoy\u00e9 en s\u00e9curit\u00e9 \u00b7 sauvegarde cr\u00e9\u00e9e"],
["Inbox zero \u2726 \u2014 nothing waiting.","Bo\u00eete vide \u2726 \u2014 rien en attente."],
["Loading font and math renderer\u2026","Chargement de la police et du rendu math\u00e9matique\u2026"],
["completed daily-routine items.","\u00e9l\u00e9ments de routine quotidienne termin\u00e9s."],
["Session finished \u2014 time saved.","Session termin\u00e9e \u2014 temps enregistr\u00e9."],
["Clean screen on \u00b7 Esc to exit","\u00c9cran \u00e9pur\u00e9 activ\u00e9 \u00b7 \u00c9chap pour quitter"],
["Modern \u00b7 Elegant \u00b7 Inspiring","Moderne \u00b7 \u00c9l\u00e9gant \u00b7 Inspirant"],
["Search a quote or an author\u2026","Rechercher une citation ou un auteur\u2026"],
["VanoAtlas server unreachable","Serveur VanoAtlas injoignable"],
["Compiling live as you type\u2026","Compilation en direct pendant la saisie\u2026"],
["No note with this title yet","Aucune note avec ce titre"],
["Not urgent + lower priority","Pas urgent + priorit\u00e9 basse"],
["Universal search & commands","Recherche universelle et commandes"],
["Write in Markdown or LaTeX\u2026","\u00c9crivez en Markdown ou en LaTeX\u2026"],
["Could not read data health","Impossible de lire l'\u00e9tat des donn\u00e9es"],
["Daily task/meeting summary","R\u00e9sum\u00e9 quotidien des t\u00e2ches et r\u00e9unions"],
["Monthly productivity chart","Graphique de productivit\u00e9 mensuelle"],
["Tasks completed this month","T\u00e2ches termin\u00e9es ce mois-ci"],
["Activate Focus / Zen Mode","Activer le mode Focus / Zen"],
["Quotes \u2014 manage / collect","Citations \u2014 g\u00e9rer / collecter"],
["Start Focus / Zen session","D\u00e9marrer une session Focus / Zen"],
["Grounded \u00b7 Natural \u00b7 Calm","Ancr\u00e9 \u00b7 Naturel \u00b7 Calme"],
["Estimated / planned work","Travail estim\u00e9 / pr\u00e9vu"],
["Estimated time (minutes)","Temps estim\u00e9 (minutes)"],
["New item in current view","Nouvel \u00e9l\u00e9ment dans la vue actuelle"],
["Shortcuts & Productivity","Raccourcis et productivit\u00e9"],
["Turn ideas into reality.","Transformez les id\u00e9es en r\u00e9alit\u00e9."],
["Warm \u00b7 Natural \u00b7 Focused","Chaleureux \u00b7 Naturel \u00b7 Concentr\u00e9"],
["anywhere, or \u2318K then \u21e7\u21b5.","n'importe o\u00f9, ou \u2318K puis \u21e7\u21b5."],
["Wake up \u00b7 water, stretch","R\u00e9veil \u00b7 eau, \u00e9tirements"],
["Calm \u00b7 Editorial \u00b7 Clear","Calme \u00b7 \u00c9ditorial \u00b7 Clair"],
["Drop here to unschedule","D\u00e9poser ici pour d\u00e9planifier"],
["Removed from favourites","Retir\u00e9e des favoris"],
["Auto-corrected \u00b7 saved","Corrig\u00e9 automatiquement \u00b7 enregistr\u00e9"],
["Create + estimate work","Cr\u00e9er + estimer le travail"],
["Productivity Analytics","Analyse de productivit\u00e9"],
["Quick capture to Inbox","Saisie rapide vers la bo\u00eete de r\u00e9ception"],
["Remind before meetings","Rappel avant les r\u00e9unions"],
["Saved \u2014 repeats weekly","Enregistr\u00e9 \u2014 se r\u00e9p\u00e8te chaque semaine"],
["Tags (comma separated)","\u00c9tiquettes (s\u00e9par\u00e9es par des virgules)"],
["Tags (comma-separated)","\u00c9tiquettes (s\u00e9par\u00e9es par des virgules)"],
["Test notification sent","Notification de test envoy\u00e9e"],
["Urgent, lower priority","Urgent, priorit\u00e9 plus basse"],
["Weekly (e.g. a course)","Hebdomadaire (par ex. un cours)"],
["to create it as a task","pour en faire une t\u00e2che"],
["Dark \u00b7 Refined \u00b7 Quiet","Sombre \u00b7 Raffin\u00e9 \u00b7 Silencieux"],
["Cool \u00b7 Clean \u00b7 Precise","Frais \u00b7 Net \u00b7 Pr\u00e9cis"],
["Afternoon work starts","D\u00e9but du travail de l'apr\u00e8s-midi"],
["Backed up to Drive at","Sauvegard\u00e9 sur Drive \u00e0"],
["Important, not urgent","Important, pas urgent"],
["Start a timed session","D\u00e9marrer une session chronom\u00e9tr\u00e9e"],
["Subsubsection heading","Titre de sous-sous-section"],
["Time: plan vs reality","Temps : pr\u00e9vu et r\u00e9el"],
["Breakfast & get ready","Petit-d\u00e9jeuner et pr\u00e9paration"],
["Deep \u00b7 Fluid \u00b7 Serene","Profond \u00b7 Fluide \u00b7 Serein"],
["Soft \u00b7 Light \u00b7 Gentle","Doux \u00b7 Lumineux \u00b7 D\u00e9licat"],
["Audit + safe cleanup","Audit + nettoyage s\u00fbr"],
["Focused work tracked","Travail concentr\u00e9 suivi"],
["Image export failed.","\u00c9chec de l'export de l'image."],
["Monthly Productivity","Productivit\u00e9 mensuelle"],
["No upcoming meetings","Aucune r\u00e9union \u00e0 venir"],
["Nothing found \u2014 type","Rien trouv\u00e9 \u2014 tapez"],
["Sync Google Calendar","Synchroniser Google Agenda"],
["around your meetings","autour de vos r\u00e9unions"],
["Afternoon work ends","Fin du travail de l'apr\u00e8s-midi"],
["Backup + Safe Clean","Sauvegarde + nettoyage s\u00fbr"],
["Choose a task first","Choisissez d'abord une t\u00e2che"],
["Create a task first","Cr\u00e9ez d'abord une t\u00e2che"],
["Customizable Colors","Couleurs personnalisables"],
["Daily focus average","Concentration moyenne par jour"],
["Filter current view","Filtrer la vue actuelle"],
["Morning work starts","D\u00e9but du travail du matin"],
["Routine completions","Routines accomplies"],
["Routine done today:","Routine faite aujourd'hui :"],
["Toggle clean screen","Basculer l'\u00e9cran \u00e9pur\u00e9"],
["\ud83d\udd00 Shuffle variation","\ud83d\udd00 Varier"],
["Break \u00b7 walk, water","Pause \u00b7 marche, eau"],
["Casual handwriting","\u00c9criture d\u00e9contract\u00e9e"],
["Collect online now","Collecter en ligne maintenant"],
["Compilation failed","\u00c9chec de la compilation"],
["Daily summary time","Heure du r\u00e9sum\u00e9 quotidien"],
["Keyboard shortcuts","Raccourcis clavier"],
["Search anything...","Rechercher\u2026"],
["Subsection heading","Titre de sous-section"],
["The quote is empty","La citation est vide"],
["Aligned equations","\u00c9quations align\u00e9es"],
["Best activity day","Meilleur jour d'activit\u00e9"],
["Estimate variance","\u00c9cart d'estimation"],
["Fountain pen blue","Bleu stylo plume"],
["Generating image\u2026","G\u00e9n\u00e9ration de l'image\u2026"],
["Go to Daily Tasks","Aller aux t\u00e2ches quotidiennes"],
["Go to Day Planner","Aller au planificateur"],
["Meeting reminders","Rappels de r\u00e9union"],
["Milestone deleted","Jalon supprim\u00e9"],
["Morning work ends","Fin du travail du matin"],
["Progress Overview","Vue d'ensemble des progr\u00e8s"],
["Quote shown again","Citation affich\u00e9e de nouveau"],
["Tap to retry sync","Touchez pour relancer la synchronisation"],
["Title is required","Le titre est obligatoire"],
["Upcoming Meetings","R\u00e9unions \u00e0 venir"],
["Advisory Meeting","R\u00e9union de direction"],
["Aged cream paper","Papier cr\u00e8me vieilli"],
["Clean screen off","\u00c9cran \u00e9pur\u00e9 d\u00e9sactiv\u00e9"],
["Fine calligraphy","Calligraphie fine"],
["Fluid Animations","Animations fluides"],
["Focus time saved","Temps de concentration enregistr\u00e9"],
["Image exported \u2713","Image export\u00e9e \u2713"],
["Other milestones","Autres jalons"],
["Planned work day","Journ\u00e9e de travail pr\u00e9vue"],
["Planner settings","R\u00e9glages du Planner"],
["Project Progress","Avancement des projets"],
["Quick / delegate","Rapide / d\u00e9l\u00e9guer"],
["Tracked workload","Charge suivie"],
["Unsaved changes\u2026","Modifications non enregistr\u00e9es\u2026"],
["Workload planner","Planificateur de charge"],
["Active Projects","Projets actifs"],
["Auto-plan today","Planifier aujourd'hui automatiquement"],
["Backup to Drive","Sauvegarder sur Drive"],
["Capture an idea","Noter une id\u00e9e"],
["Completed tasks","T\u00e2ches termin\u00e9es"],
["Does not repeat","Ne se r\u00e9p\u00e8te pas"],
["Edit daily item","Modifier l'\u00e9l\u00e9ment quotidien"],
["Elegant antique","Ancien \u00e9l\u00e9gant"],
["Go to Dashboard","Aller au tableau de bord"],
["Horizontal rule","Ligne horizontale"],
["Natural cursive","Cursive naturelle"],
["Nothing planned","Rien de pr\u00e9vu"],
["Priority Matrix","Matrice des priorit\u00e9s"],
["Project deleted","Projet supprim\u00e9"],
["Section heading","Titre de section"],
["Tasks Completed","T\u00e2ches termin\u00e9es"],
["completed tasks","t\u00e2ches termin\u00e9es"],
["Added to Inbox","Ajout\u00e9 \u00e0 la bo\u00eete de r\u00e9ception"],
["All categories","Toutes les cat\u00e9gories"],
["Cleanup failed","\u00c9chec du nettoyage"],
["Command Center","Centre de commandes"],
["Daily activity","Activit\u00e9 quotidienne"],
["Drag to resize","Glisser pour redimensionner"],
["Edit milestone","Modifier le jalon"],
["Finish session","Terminer la session"],
["Footnote text:","Texte de la note :"],
["Go to Meetings","Aller aux r\u00e9unions"],
["Go to Projects","Aller aux projets"],
["Go to Timeline","Aller \u00e0 la chronologie"],
["Handwrite note","Note manuscrite"],
["Meeting starts","D\u00e9but de la r\u00e9union"],
["Month insights","Analyse du mois"],
["New daily item","Nouvel \u00e9l\u00e9ment quotidien"],
["No new quotes:","Pas de nouvelles citations :"],
["No quote here.","Aucune citation ici."],
["Note not found","Note introuvable"],
["Ready to focus","Pr\u00eat \u00e0 se concentrer"],
["Thesis Defense","Soutenance de th\u00e8se"],
["Weekly meeting","R\u00e9union hebdomadaire"],
["no time logged","aucun temps enregistr\u00e9"],
["\ud83d\uddbc Export image","\ud83d\uddbc Exporter l'image"],
["Good afternoon","Bon apr\u00e8s-midi"],
["full readings","lectures compl\u00e8tes"],
["Another quote","Une autre citation"],
["Centered text","Texte centr\u00e9"],
["Compile error","Erreur de compilation"],
["Event deleted","\u00c9v\u00e9nement supprim\u00e9"],
["Focus Session","Session de concentration"],
["Focus session","Session de concentration"],
["Linked from \u2190","Li\u00e9 depuis \u2190"],
["New milestone","Nouveau jalon"],
["Numbered list","Liste num\u00e9rot\u00e9e"],
["Quick actions","Actions rapides"],
["Quick capture","Saisie rapide"],
["Quote deleted","Citation supprim\u00e9e"],
["Re-plan today","Re-planifier aujourd'hui"],
["Task created:","T\u00e2che cr\u00e9\u00e9e :"],
["Today planned","Pr\u00e9vu aujourd'hui"],
["Today's Tasks","T\u00e2ches du jour"],
["Writing style","Style d'\u00e9criture"],
["planned today","pr\u00e9vu aujourd'hui"],
["(empty note)","(note vide)"],
["Add an event","Ajouter un \u00e9v\u00e9nement"],
["Automne mode","Mode Automne"],
["Center align","Centrer"],
["Daily Streak","S\u00e9rie quotidienne"],
["Dotted paper","Papier pointill\u00e9"],
["Edit project","Modifier le projet"],
["Meeting ends","Fin de la r\u00e9union"],
["Meeting time","Heure de la r\u00e9union"],
["No notes yet","Aucune note pour l'instant"],
["No task yet.","Aucune t\u00e2che pour l'instant."],
["No tasks yet","Aucune t\u00e2che pour l'instant"],
["Note created","Note cr\u00e9\u00e9e"],
["Note details","D\u00e9tails de la note"],
["Nothing here","Rien ici"],
["Office Hours","Heures de bureau"],
["Quick Themes","Th\u00e8mes rapides"],
["Repeat until","R\u00e9p\u00e9ter jusqu'au"],
["Seminar Talk","Expos\u00e9 de s\u00e9minaire"],
["Switch theme","Changer de th\u00e8me"],
["Task created","T\u00e2che cr\u00e9\u00e9e"],
["Task deleted","T\u00e2che supprim\u00e9e"],
["Task updated","T\u00e2che mise \u00e0 jour"],
["Team Meeting","R\u00e9union d'\u00e9quipe"],
["\u2605 Favourites","\u2605 Favoris"],
["\u2913 Export PDF","\u2913 Exporter en PDF"],
["Good morning","Bonjour"],
["Good evening","Bonsoir"],
["tasks done.","t\u00e2ches faites."],
["+ Add quote","+ Ajouter une citation"],
["+ Milestone","+ Jalon"],
["Aurora mode","Mode Aurora"],
["Back online","De nouveau en ligne"],
["Backing up\u2026","Sauvegarde\u2026"],
["Bullet list","Liste \u00e0 puces"],
["Daily Tasks","T\u00e2ches quotidiennes"],
["Data Health","\u00c9tat des donn\u00e9es"],
["Data health","\u00c9tat des donn\u00e9es"],
["Day Planner","Planificateur"],
["Go to Notes","Aller aux notes"],
["Go to Tasks","Aller aux t\u00e2ches"],
["In Progress","En cours"],
["Lined paper","Papier lign\u00e9"],
["Meeting day","Jour de r\u00e9union"],
["New meeting","Nouvelle r\u00e9union"],
["New project","Nouveau projet"],
["PDF preview","Aper\u00e7u PDF"],
["Quick Notes","Notes rapides"],
["Quote saved","Citation enregistr\u00e9e"],
["Quoted text","Texte cit\u00e9"],
["Recent Wins","R\u00e9ussites r\u00e9centes"],
["Start focus","D\u00e9marrer la concentration"],
["Start timer","D\u00e9marrer le minuteur"],
["Tasks Today","T\u00e2ches du jour"],
["To schedule","\u00c0 planifier"],
["\u26a1 Auto-plan","\u26a1 Planification auto"],
["\ud83d\udcdd Word mode","\ud83d\udcdd Mode Word"],
["Lunch break","Pause du midi"],
["+ New task","+ Nouvelle t\u00e2che"],
["All quotes","Toutes les citations"],
["Code block","Bloc de code"],
["Cyber mode","Mode Cyber"],
["Edit event","Modifier l'\u00e9v\u00e9nement"],
["Edit quote","Modifier la citation"],
["Grid paper","Papier quadrill\u00e9"],
["Leave home","D\u00e9part de la maison"],
["Next focus","Prochaine concentration"],
["Night mode","Mode nuit"],
["Note graph","Graphe des notes"],
["Note saved","Note enregistr\u00e9e"],
["Open Tasks","T\u00e2ches ouvertes"],
["Page break","Saut de page"],
["Start time","Heure de d\u00e9but"],
["Stop timer","Arr\u00eater le minuteur"],
["Text color","Couleur du texte"],
[" \u00b7 due "," \u00b7 \u00e9ch\u00e9ance "]
];
let VA_LANG=(()=>{ try{ return localStorage.getItem('va_lang')||'en'; }catch(e){ return 'en'; } })();
const VA_MONTHS={January:'janvier',February:'février',March:'mars',April:'avril',May:'mai',June:'juin',July:'juillet',August:'août',September:'septembre',October:'octobre',November:'novembre',December:'décembre'};
const VA_PAT=[
  [/^Good morning, (.*)$/,'Bonjour, $1'],[/^Good afternoon, (.*)$/,'Bon après-midi, $1'],[/^Good evening, (.*)$/,'Bonsoir, $1'],
  [/^(\d+) d$/,'$1 j'],[/^(\d+) days?$/,'$1 jours'],[/^(\d+) min$/,'$1 min'],
  [/^(January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2}), (\d{4})$/,(m,a,b,c)=>b+' '+VA_MONTHS[a]+' '+c],
  [/^Updated (.*)$/,'Mis à jour $1'],[/^· updated (.+) ago$/,'· mis à jour il y a $1'],[/^(\d+) done$/,'$1 terminé(s)'],[/^(\d+) pending$/,'$1 en attente'],[/^(\d+)\/(\d+) tasks$/,'$1/$2 tâches'],[/^(\d+) tasks?$/,'$1 tâche(s)'],
];
const VA_SUB=[[/\b(\d+)d late\b/g,'$1 j de retard'],[/\b(\d+) days\b/g,'$1 jours'],[/\bCapacity\b/g,'Capacité']];
const VA_SKIP_TAGS=new Set(['SCRIPT','STYLE','TEXTAREA','CODE','PRE','CANVAS','svg','SVG','text','tspan','MATH']);
const VA_SKIP_SEL='.katex,.no-tr,[contenteditable="true"]';
function vaTrText(s){
  const m=String(s).match(/^(\s*)([\s\S]*?)(\s*)$/); const core=m[2].replace(/\s+/g,' ');
  if(!core||!/[A-Za-z]/.test(core)) return s;
  let t=VA_FR[core];
  if(t===undefined){ for(const [re,rep] of VA_PAT){ if(re.test(core)){ t=core.replace(re,rep); break; } } }
  if(t!==undefined) return m[1]+t+m[3];
  let x=m[2]; if(x.length>6){ for(const [en,fr] of VA_FRAG){ if(x.indexOf(en)>=0) x=x.split(en).join(fr); } for(const [re,rep] of VA_SUB) x=x.replace(re,rep); }
  return x===m[2]?s:m[1]+x+m[3];
}
function vaSkip(el){ for(let e=el;e&&e!==document.body;e=e.parentElement){ if(VA_SKIP_TAGS.has(e.tagName)) return true; } return !!(el&&el.closest&&el.closest(VA_SKIP_SEL)); }
function vaTrNode(n){
  if(n.nodeType===3){ const p=n.parentElement; if(!p||vaSkip(p)) return; const v=n.nodeValue, t=vaTrText(v); if(t!==v) n.nodeValue=t; return; }
  if(n.nodeType!==1||vaSkip(n)) return;
  for(const a of ['placeholder','title','aria-label']){ const v=n.getAttribute&&n.getAttribute(a); if(v){ const t=vaTrText(v); if(t!==v) n.setAttribute(a,t); } }
  const w=document.createTreeWalker(n,NodeFilter.SHOW_ELEMENT|NodeFilter.SHOW_TEXT);
  let c; while((c=w.nextNode())){
    if(c.nodeType===3){ const p=c.parentElement; if(!p||vaSkip(p)) continue; const v=c.nodeValue, t=vaTrText(v); if(t!==v) c.nodeValue=t; }
    else for(const a of ['placeholder','title','aria-label']){ const v=c.getAttribute(a); if(v){ const t=vaTrText(v); if(t!==v) c.setAttribute(a,t); } }
  }
}
function vaLangToggle(){ try{ localStorage.setItem('va_lang',VA_LANG==='fr'?'en':'fr'); }catch(e){} location.reload(); }
(function(){
  const go=()=>{
    const b=document.getElementById('langbtn'); if(b){ b.textContent=VA_LANG==='fr'?'EN':'FR'; b.title=VA_LANG==='fr'?'Switch to English':'Passer en français'; }
    if(VA_LANG!=='fr') return;
    document.documentElement.lang='fr';
    const _tld=Date.prototype.toLocaleDateString; Date.prototype.toLocaleDateString=function(loc,opt){ return _tld.call(this,'fr-CA',opt); };
    vaTrNode(document.body); document.title=vaTrText(document.title);
    new MutationObserver(ms=>{ for(const m of ms){
      if(m.type==='characterData') vaTrNode(m.target);
      else if(m.type==='attributes') { const v=m.target.getAttribute(m.attributeName); if(v){ const t=vaTrText(v); if(t!==v) m.target.setAttribute(m.attributeName,t); } }
      else m.addedNodes.forEach(vaTrNode);
    } }).observe(document.body,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['placeholder','title','aria-label']});
  };
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',go); else go();
})();

function rdKatex(){ if(window.katex) return Promise.resolve(); if(window._rdKx) return window._rdKx;
  window._rdKx=new Promise(res=>{ const base='https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.16.9/';
    if(!document.querySelector('link[href*="katex.min.css"]')){ const l=document.createElement('link'); l.rel='stylesheet'; l.href=base+'katex.min.css'; document.head.appendChild(l); }
    const s=document.createElement('script'); s.src=base+'katex.min.js'; s.onload=res; s.onerror=res; document.head.appendChild(s); });
  return window._rdKx; }
const MX_MACROS={'\\Mon':'\\operatorname{Mon}','\\tot':'\\operatorname{tot}','\\NN':'\\mathcal{N}','\\Aff':'\\operatorname{Aff}^{+}(\\R)',
 '\\HH':'H','\\FFF':'\\mathcal{F}','\\Bl':'\\operatorname{Bl}','\\Pair':'\\operatorname{Pair}','\\aff':'\\mathfrak{aff}(\\R)','\\A':'\\mathcal{A}',
 '\\g':'\\mathfrak{g}','\\m':'\\mathfrak{m}','\\a':'\\mathfrak{a}','\\K':'\\mathcal{K}','\\L':'\\mathcal{L}','\\P':'P_\\infty','\\N':'\\mathbb{N}',
 '\\Z':'\\mathbb{Z}','\\b':'\\mathfrak{b}','\\Q':'\\mathbb{Q}','\\R':'\\mathbb{R}','\\G':'\\mathcal{G}','\\C':'\\mathcal{C}','\\calM':'\\mathcal{M}',
 '\\tto':'\\rightrightarrows','\\spn':'\\operatorname{span}','\\sss':'\\mathsf{s}','\\ccc':'\\mathsf{c}','\\ttt':'\\mathsf{t}','\\mtoo':'\\longmapsto',
 '\\mmm':'\\mathrm{m}','\\MC':'MC','\\HHH':'\\mathcal{H}','\\ad':'\\operatorname{ad}','\\E':'\\mathcal{E}','\\D':'\\mathcal{D}','\\T':'\\mathcal{T}',
 '\\h':'\\mathfrak{h}','\\Der':'\\operatorname{Der}','\\ppp':'\\operatorname{pr}','\\im':'\\operatorname{im}','\\defn':'\\textbf{#1}',
 '\\courant':'\\left\\llbracket #1 \\right\\rrbracket','\\Ad':'\\mathrm{Ad}','\\Alt':'\\operatorname{Alt}','\\wt':'\\operatorname{wt}',
 '\\Hom':'\\operatorname{Hom}','\\Ker':'\\operatorname{Ker}','\\Imm':'\\operatorname{Im}','\\id':'\\operatorname{id}','\\rank':'\\operatorname{rank}',
 '\\Pois':'\\operatorname{Pois}','\\sll':'/\\!\\!/_{#1}','\\sslash':'/\\!\\!/'};
const MX_SKIP_TAGS=new Set(['SCRIPT','STYLE','TEXTAREA','INPUT','SELECT','OPTION','CODE','PRE','KBD','SAMP','svg','SVG','MATH','TITLE','NOSCRIPT','IFRAME']);
const MX_SKIP_SEL='.katex,.katex-display,.mx,.no-math,[contenteditable="true"],[contenteditable=""],[contenteditable="plaintext-only"]';
let MX_Q=[], MX_T=0;
function mxPatch(){ if(!window.katex||katex._vaPatched) return; const o=katex.renderToString, r=katex.render;
  const opt=x=>Object.assign({throwOnError:false,strict:'ignore',trust:false},x||{},{macros:Object.assign({},MX_MACROS,(x&&x.macros)||{})});
  katex.renderToString=(s,x)=>o.call(katex,s,opt(x)); katex.render=(s,el,x)=>r.call(katex,s,el,opt(x)); katex._vaPatched=true; }
function mxSkip(el){ for(let e=el;e&&e!==document.body;e=e.parentElement){ if(MX_SKIP_TAGS.has(e.tagName)) return true; if(e.matches&&e.matches(MX_SKIP_SEL)) return true; } return false; }
function mxSplit(t){
  const out=[]; let i=0, last=0; const n=t.length;
  const push=(a,b,m,d)=>{ if(a>last) out.push(t.slice(last,a)); out.push({m:m,d:d,s:t.slice(a,b)}); i=b; last=b; };
  while(i<n){ const c=t[i];
    if(c==='\\'){ const nx=t[i+1];
      if(nx==='('||nx==='['){ const cl=nx==='('?'\\)':'\\]'; const j=t.indexOf(cl,i+2); if(j>i+2&&j-i<4000){ push(i,j+2,t.slice(i+2,j),nx==='['); continue; } }
      i+=2; continue; }
    if(c==='$'){
      if(t[i+1]==='$'){ const j=t.indexOf('$$',i+2); if(j>i+2&&j-i<4000){ push(i,j+2,t.slice(i+2,j),true); continue; } i+=2; continue; }
      const nx=t[i+1];
      if(nx&&!/\s/.test(nx)){ let j=i+1, found=-1;
        while(j<n&&j-i<600){ const cj=t[j];
          if(cj==='\\'){ j+=2; continue; }
          if(cj==='\n'&&t[j+1]==='\n') break;
          if(cj==='$'){ if(!/\s/.test(t[j-1])&&!/\d/.test(t[j+1]||'')&&t[j+1]!=='$'){ found=j; break; } if(/\s/.test(t[j-1])) break; }
          j++; }
        if(found>i+1){ push(i,found+1,t.slice(i+1,found),false); continue; } }
    }
    i++; }
  if(last<n) out.push(t.slice(last)); return out; }
function mxNode(tn){ const t=tn.nodeValue; if(!t) return; const parts=mxSplit(t); if(!parts.some(p=>typeof p!=='string')) return;
  const f=document.createDocumentFragment(); let ok=false;
  for(const p of parts){ if(typeof p==='string'){ f.appendChild(document.createTextNode(p)); continue; }
    const sp=document.createElement('span'); sp.className='mx'+(p.d?' mx-d':''); sp.setAttribute('data-tex',p.s);
    try{ katex.render(p.m,sp,{displayMode:p.d,throwOnError:true}); ok=true; }catch(e){ sp.textContent=p.s; sp.className='mx mx-err'; }
    f.appendChild(sp); }
  if(ok&&tn.parentNode) tn.parentNode.replaceChild(f,tn); }
function mxScan(root){ if(!window.katex||!root) return;
  if(root.nodeType===3){ if(root.parentElement&&!mxSkip(root.parentElement)&&/\$|\\[(\[]/.test(root.nodeValue||'')) mxNode(root); return; }
  if(root.nodeType!==1||mxSkip(root)) return;
  const w=document.createTreeWalker(root,NodeFilter.SHOW_TEXT,{acceptNode:x=>/\$|\\[(\[]/.test(x.nodeValue||'')?NodeFilter.FILTER_ACCEPT:NodeFilter.FILTER_REJECT});
  const list=[]; let x; while((x=w.nextNode())) list.push(x);
  for(const tn of list){ if(tn.isConnected&&tn.parentElement&&!mxSkip(tn.parentElement)) mxNode(tn); } }
const MX_OBS=new MutationObserver(ms=>{ for(const m of ms){ if(m.type==='childList') m.addedNodes.forEach(n=>MX_Q.push(n)); else if(m.type==='characterData') MX_Q.push(m.target); }
  if(!MX_T) MX_T=setTimeout(()=>{ MX_T=0; const q=MX_Q; MX_Q=[]; for(const n of q){ if(n.isConnected) mxScan(n); } },30); });
(function(){ const st=document.createElement('style'); st.textContent=
 '.mx .katex{font-size:1.04em}.mx-d{display:block;overflow-x:auto;overflow-y:hidden;max-width:100%}.mx-err{color:inherit}'+
 '.mx .katex span:not(.hide-tail){overflow:visible!important;text-overflow:clip!important}.mx:not(.mx-d){display:inline;white-space:nowrap}';
 document.head.appendChild(st);
 const go=()=>{ mxPatch(); if(!window.katex) return; mxScan(document.body); MX_OBS.observe(document.body,{childList:true,subtree:true,characterData:true}); };
 const start=()=>{ if(typeof rdKatex==='function') rdKatex().then(go); };
 if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',start); else start(); })();

let PJ_ID=null, PJ_NOTE=null;
const _rProjectsPj=rProjects;
rProjects=function(el){ _rProjectsPj(el);
  el.querySelectorAll('.card.proj').forEach(c=>{
    c.querySelectorAll('.desc,.dom').forEach(x=>x.remove());
    c.querySelectorAll('.chip').forEach(x=>{ if(x.closest('.stats')) return; x.remove(); });
    const m=(c.getAttribute('onclick')||'').match(/x\.id==(\d+)/); if(m){ c.setAttribute('onclick','pjOpen('+m[1]+')'); c.dataset.pid=m[1]; }
  }); };
function pjLinkify(s){
  return String(s||'')
    .replace(/(^|[^\w\/\[\-.])(arxiv:\s?)(\d{4}\.\d{4,5}(?:v\d+)?)/gi,(m,a,b,id)=>a+'['+b+id+'](https://arxiv.org/abs/'+id+')')
    .replace(/(^|[\s(,;])((?:0[7-9]|[12]\d|30)(?:0[1-9]|1[0-2])\.\d{4,5}(?:v\d+)?)(?=$|[\s),;.:])/g,(m,a,id)=>a+'['+id+'](https://arxiv.org/abs/'+id+')')
    .replace(/(^|[^\w\/\[\-.])(doi:\s?)?(10\.\d{4,9}\/[^\s)\]>,;]+[^\s)\]>,;.])/gi,(m,a,b,d)=>a+'['+(b||'')+d+'](https://doi.org/'+d+')'); }
function pjClean(d){ const m=String(d||'').match(/\n\s*---\s*\n?\s*(Created by Architect[\s\S]*)$/); return {body:m?String(d).slice(0,m.index):String(d||''), foot:m?m[1].trim():''}; }
function pjRefs(html){ const box=document.createElement('div'); box.innerHTML=html; const seen=new Set(), out=[];
  box.querySelectorAll('a[href^="http"]').forEach(a=>{ const u=a.getAttribute('href'); if(seen.has(u)) return; seen.add(u); out.push({u, t:a.textContent.trim()||u}); }); return out; }
function pjOpen(id){ PJ_ID=+id; PJ_NOTE=null; pjPaint(); }
function pjClose(){ PJ_ID=null; PJ_NOTE=null; const w=document.getElementById('pjw'); if(w) w.remove(); document.removeEventListener('keydown',pjKey); }
function pjKey(e){ if(e.key==='Escape'&&!document.getElementById('ovl').classList.contains('show')&&getComputedStyle(document.getElementById('ovl')).display==='none') pjClose(); }
function pjNote(id){ PJ_NOTE=id; pjPaint(); }
function pjPaint(){
  const p=(S.projects||[]).find(x=>x.id==PJ_ID); if(!p){ pjClose(); return; }
  const pt=(S.tasks||[]).filter(t=>t.project_id==p.id), dn=pt.filter(t=>t.status==='Done').length, pc=pt.length?Math.round(100*dn/pt.length):0;
  const notes=(S.notes||[]).filter(n=>n.project_id==p.id);
  const d=p.deadline?daysTo(p.deadline):null;
  const {body,foot}=pjClean(p.description);
  let main, back='';
  if(PJ_NOTE){ const n=notes.find(x=>x.id==PJ_NOTE); back='<button class="btn ghost pj-back" onclick="pjNote(null)">← Project</button>';
    main=n?'<h2 class="pj-h2">'+esc(n.title)+'</h2><div class="pj-md">'+skMd(pjLinkify(n.content||''))+'</div>':'<div class="empty">Note not found</div>'; }
  else main=body.trim()?'<div class="pj-md">'+skMd(pjLinkify(body))+'</div>'+(foot?'<div class="pj-foot">'+esc(foot)+'</div>':''):'<div class="empty">No description yet — click “Edit” to write the motivation.</div>';
  const refs=pjRefs(main);
  const order=['In Progress','To Do','In Review','Done'];
  const tasks=pt.slice().sort((a,b)=>order.indexOf(a.status)-order.indexOf(b.status)||String(a.planned_date||'').localeCompare(String(b.planned_date||'')));
  const stc={'Done':'var(--teal)','In Progress':'var(--acc)','In Review':'var(--amber)','To Do':'var(--dim)'};
  const side='<div class="pj-box"><div class="pj-bt">References'+(refs.length?' <span>'+refs.length+'</span>':'')+'</div>'+
      (refs.length?refs.map(r=>'<a class="pj-ref" href="'+esc(r.u)+'" target="_blank" rel="noopener">'+esc(r.t)+' <i>↗</i><small>'+esc(r.u.replace(/^https?:\/\//,'').slice(0,60))+'</small></a>').join(''):'<div class="demo-note">No reference link in this text yet.</div>')+'</div>'+
    (notes.length?'<div class="pj-box"><div class="pj-bt">Notes <span>'+notes.length+'</span></div>'+notes.map(n=>'<div class="pj-li'+(n.id==PJ_NOTE?' on':'')+'" onclick="pjNote('+n.id+')"><span>'+esc(n.title)+'</span></div>').join('')+'</div>':'')+
    '<div class="pj-box"><div class="pj-bt">Tasks <span>'+dn+'/'+pt.length+'</span></div>'+
      (tasks.length?tasks.map(t=>'<div class="pj-li" onclick="editTask(S.tasks.find(x=>x.id=='+t.id+'))"><i style="background:'+(stc[t.status]||'var(--dim)')+'"></i><span'+(t.status==='Done'?' style="text-decoration:line-through;opacity:.6"':'')+'>'+esc(t.title)+'</span></div>').join(''):'<div class="demo-note">No task yet.</div>')+'</div>';
  let w=document.getElementById('pjw');
  if(!w){ w=document.createElement('div'); w.id='pjw'; w.onclick=e=>{ if(e.target===w) pjClose(); }; document.body.appendChild(w); document.addEventListener('keydown',pjKey); }
  const keep=w.querySelector('.pj-main'); const sc=keep?keep.scrollTop:0;
  w.innerHTML='<div class="pj-win"><div class="pj-head"><span class="dot" style="background:'+projColor(p.id)+';width:12px;height:12px"></span>'+
    '<div style="flex:1;min-width:0"><h1 class="pj-h1">'+esc(p.title)+'</h1><div class="pj-meta">'+
      (p.domain?'<span>'+esc(p.domain)+'</span>':'')+'<span class="chip" style="background:var(--panel3);color:var(--mut)">'+esc(p.status||'')+'</span>'+
      (p.deadline?'<span style="color:'+(d<0?'var(--red)':d<=14?'var(--amber)':'var(--mut)')+'">⏱ '+fmtdy(p.deadline)+'</span>':'')+
      '<span class="pj-prog"><span class="pbar"><i style="width:'+pc+'%"></i></span>'+pc+'% · '+dn+'/'+pt.length+' tasks</span></div></div>'+
    '<div class="pj-acts"><button class="btn ghost" onclick="PROJFILTER='+p.id+';pjClose();setView(\'board\')">Board →</button>'+
      '<button class="btn ghost" onclick="editProject(S.projects.find(x=>x.id=='+p.id+'))">Edit</button>'+
      '<button class="btn ghost pj-x" onclick="pjClose()" title="Close (Esc)">✕</button></div></div>'+
    '<div class="pj-body"><div class="pj-main">'+back+main+'</div><div class="pj-side">'+side+'</div></div></div>';
  const nm=w.querySelector('.pj-main'); if(nm&&!PJ_NOTE) nm.scrollTop=sc; }
const _renderPj=render;
render=function(){ const r=_renderPj.apply(this,arguments); try{ if(PJ_ID) pjPaint(); }catch(e){} return r; };
(function(){ const st=document.createElement('style'); st.textContent=
 '.proj h4{font-size:15.5px;line-height:1.35}'+
 '#pjw{position:fixed;inset:0;z-index:45;background:var(--ovlc,rgba(0,0,0,.35));backdrop-filter:blur(5px);-webkit-backdrop-filter:blur(5px);display:flex;align-items:center;justify-content:center;padding:3vh 3vw}'+
 '.pj-win{width:min(1240px,100%);height:min(94vh,100%);background:var(--panel);border:1px solid var(--line2);border-radius:20px;box-shadow:var(--sh3);display:flex;flex-direction:column;overflow:hidden;color:var(--txt)}'+
 '.pj-head{display:flex;gap:14px;align-items:flex-start;padding:22px 26px 16px;border-bottom:1px solid var(--line)}.pj-head .dot{margin-top:11px}'+
 '.pj-h1{font-size:24px;line-height:1.3;margin:0 0 8px;font-weight:750;letter-spacing:-.01em}'+
 '.pj-meta{display:flex;gap:12px;align-items:center;flex-wrap:wrap;font-size:13.5px;color:var(--mut)}.pj-prog{display:flex;gap:8px;align-items:center}.pj-prog .pbar{width:120px}'+
 '.pj-acts{display:flex;gap:6px;flex:none}.pj-x{font-size:15px;padding:6px 12px}'+
 '.pj-body{flex:1;display:grid;grid-template-columns:minmax(0,1fr) 340px;min-height:0}'+
 '.pj-main{overflow-y:auto;padding:24px 34px 40px}.pj-side{overflow-y:auto;padding:20px 20px 30px;border-left:1px solid var(--line);background:color-mix(in srgb,var(--panel2) 70%,transparent)}'+
 '.pj-md{font-size:16.5px;line-height:1.72;color:var(--txt);max-width:820px}.pj-md>div[style*="font-weight:700"]{font-size:20px!important;margin:22px 0 8px!important;color:var(--txt)}'+
 '.pj-md li{margin:4px 0}.pj-md a{color:var(--acc);text-decoration:underline;text-underline-offset:2px;font-weight:600}.pj-md .katex{font-size:1.06em}'+
 '.pj-h2{font-size:20px;margin:6px 0 14px}.pj-back{margin-bottom:14px}.pj-foot{margin-top:24px;padding-top:12px;border-top:1px solid var(--line);font-size:13px;color:var(--mut)}'+
 '.pj-box{margin-bottom:20px}.pj-bt{font-size:12.5px;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:var(--mut);margin-bottom:8px}.pj-bt span{font-weight:700;color:var(--acc);margin-left:4px}'+
 '.pj-ref{display:block;padding:8px 10px;margin-bottom:6px;border-radius:10px;background:var(--panel);border:1px solid var(--line);color:var(--txt);text-decoration:none;font-size:14px;font-weight:600;line-height:1.35}'+
 '.pj-ref:hover{border-color:var(--acc)}.pj-ref i{font-style:normal;color:var(--acc)}.pj-ref small{display:block;font-weight:400;font-size:11.5px;color:var(--mut);margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}'+
 '.pj-li{display:flex;gap:8px;align-items:flex-start;padding:7px 8px;border-radius:8px;font-size:14px;line-height:1.4;cursor:pointer}.pj-li:hover,.pj-li.on{background:var(--accbg)}'+
 '.pj-li i{flex:none;width:8px;height:8px;border-radius:50%;margin-top:6px}'+
 '@media(max-width:900px){.pj-body{grid-template-columns:1fr}.pj-side{border-left:0;border-top:1px solid var(--line)}.pj-main{padding:18px}.pj-head{flex-wrap:wrap}}';
 document.head.appendChild(st); })();
Object.assign(VA_FR,{"References": "R\u00e9f\u00e9rences", "\u2190 Project": "\u2190 Projet", "No reference link in this text yet.": "Aucun lien de r\u00e9f\u00e9rence dans ce texte pour l\u2019instant.", "No task yet.": "Aucune t\u00e2che pour l\u2019instant."});

const Q_CATS=['Mathematics','Research','Science','Philosophy','Discipline','Writing','Motivation','Other'];
const Q_FALLBACK=[{text:'Mathematics is the art of giving the same name to different things.',author:'Henri Poincaré'},{text:'The important thing is not to stop questioning.',author:'Albert Einstein'},{text:'What I cannot create, I do not understand.',author:'Richard Feynman'}];
let DASH_Q=null, QM_Q='', QM_CAT='', QM_TIMER=null;
function qPool(){ const p=(S.quotes||[]).filter(q=>!+q.hidden&&q.text); return p.length?p:Q_FALLBACK; }
function qPick(used,maxLen){ const pool=qPool(); let c=pool.filter(q=>!used.has(q.id||q.text)&&(!maxLen||q.text.length<=maxLen)); if(!c.length) c=pool.filter(q=>!used.has(q.id||q.text)); if(!c.length) c=pool;
  const w=q=>+q.fav?4:1; let r=Math.random()*c.reduce((a,q)=>a+w(q),0); for(const q of c){ r-=w(q); if(r<=0) return q; } return c[c.length-1]; }
function qResolve(x){ if(x&&x.id){ const q=(S.quotes||[]).find(y=>y.id===x.id); if(q&&!+q.hidden) return q; } return x&&!x.id?x:null; }
function dashQuotes(){
  if(DASH_Q&&Date.now()-DASH_Q.t<30*60000){ const r=DASH_Q.q.map(qResolve); if(r.every(Boolean)) return r; }
  const used=new Set(), out=[];
  [220,100,0].forEach(m=>{ const q=qPick(used,m); used.add(q.id||q.text); out.push(q); });
  DASH_Q={t:Date.now(),q:out}; return out;
}
function qNext(i){ const cur=dashQuotes(), used=new Set(cur.map(q=>q.id||q.text)); DASH_Q.q[i]=qPick(used,[220,100,0][i]); render(); }
async function qFav(id){ const q=(S.quotes||[]).find(x=>x.id===id); if(!q) return; await mutate('PUT','quotes',id,{fav:+q.fav?0:1}); await load(); toast(+q.fav?'Removed from favourites':'Added to favourites — it will appear more often'); qmRender(); }
async function qHide(id,h){ await mutate('PUT','quotes',id,{hidden:h?1:0}); if(h&&DASH_Q) DASH_Q.q=DASH_Q.q.map(x=>x&&x.id===id?qPick(new Set(DASH_Q.q.map(y=>y.id||y.text)),0):x); await load(); toast(h?'Quote hidden — it will not be shown again':'Quote shown again'); qmRender(); }
function qActs(q,i){ return '<span class="vq-acts"><button title="Another quote" onclick="event.stopPropagation();qNext('+i+')">↻</button>'+(q.id?'<button title="Favourite" onclick="event.stopPropagation();qFav('+q.id+')">'+(+q.fav?'★':'☆')+'</button><button title="Do not show again" onclick="event.stopPropagation();qHide('+q.id+',1)">✕</button>':'')+'<button title="All quotes" onclick="event.stopPropagation();qManage()">☰</button></span>'; }
function editQuote(q){ q=q||{category:'Research'};
  modal(q.id?'Edit quote':'Add quote',[{k:'text',label:'Quote',type:'textarea',rows:4},{k:'author',label:'Author',half:true},{k:'category',label:'Category',type:'select',options:Q_CATS,def:'Research',half:true}],q,
    async o=>{ if(!String(o.text||'').trim()){ toast('The quote is empty'); return; } if(!q.id){ o.source='Mine'; o.fav=0; o.hidden=0; } await save('quotes',o,q.id); toast('Quote saved'); qmRender(); },
    q.id?()=>del('quotes',q.id).then(()=>{ toast('Quote deleted'); qmRender(); }):null); }
async function qCollect(){ try{ await api('GET','/api/quotes/collect'); }catch(e){ toast('VanoAtlas server unreachable'); return; }
  toast('Collecting quotes online (Wikiquote + ZenQuotes)…'); qmStatus(); clearInterval(QM_TIMER);
  QM_TIMER=setInterval(async()=>{ let s={}; try{ s=await api('GET','/api/quotes/status'); }catch(e){} qmStatus(s); if(!s.running){ clearInterval(QM_TIMER); await load(); qmRender(); toast(s.error?('No new quotes: '+s.error.slice(0,90)):(s.msg||'Done')); } },2500); }
async function qmStatus(s){ if(!s){ try{ s=await api('GET','/api/quotes/status'); }catch(e){ s={}; } } const e=document.getElementById('qmStat'); if(e) e.innerHTML=(s.running?'⏳ ':'')+esc(s.msg||'')+(s.last?' · last collection '+esc(String(s.last).replace('T',' ').slice(0,16)):'')+(s.error?' · <span style="color:var(--pink)">'+esc(s.error).slice(0,140)+'</span>':''); }
function qManage(){ let o=document.getElementById('qovl'); if(!o){ o=document.createElement('div'); o.id='qovl'; o.onclick=e=>{ if(e.target===o) qmClose(); }; document.body.appendChild(o); }
  o.innerHTML='<div class="qm-box"><div style="display:flex;justify-content:space-between;align-items:center;gap:8px"><h3 style="margin:0">Quotes <span class="demo-note" id="qmCount"></span></h3><button class="btn ghost" onclick="qmClose()">✕</button></div>'+
   '<div class="demo-note" style="margin:4px 0 10px">Shown on the dashboard, changing at each visit (↻ to change now). ★ favourites appear more often. New quotes are collected online every week from Wikiquote (mathematicians, scientists, philosophers) and ZenQuotes.</div>'+
   '<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center"><input id="qmQ" placeholder="Search a quote or an author…" value="'+esc(QM_Q)+'" oninput="QM_Q=this.value;qmRender()" style="flex:1;min-width:180px;padding:8px 11px;border:1px solid var(--line);border-radius:10px;background:var(--panel2);color:var(--txt)">'+
   '<select class="btn ghost" onchange="QM_CAT=this.value;qmRender()"><option value="">All categories</option><option value="★">★ Favourites</option><option value="hidden">Hidden</option>'+Q_CATS.map(c=>'<option'+(QM_CAT===c?' selected':'')+'>'+c+'</option>').join('')+'</select>'+
   '<button class="btn ghost" onclick="editQuote()">+ Add quote</button><button class="btn" onclick="qCollect()">Collect online now</button></div>'+
   '<div class="demo-note" id="qmStat" style="margin-top:8px"></div><div id="qmList" class="qm-list"></div></div>';
  o.classList.add('show'); qmRender(); qmStatus(); }
function qmClose(){ const o=document.getElementById('qovl'); if(o) o.classList.remove('show'); clearInterval(QM_TIMER); }
function qmRender(){ const L=document.getElementById('qmList'); if(!L) return; const all=S.quotes||[], q=QM_Q.trim().toLowerCase();
  const items=all.filter(x=>(QM_CAT==='hidden'?+x.hidden:!+x.hidden)&&(QM_CAT===''||QM_CAT==='hidden'||(QM_CAT==='★'?+x.fav:x.category===QM_CAT))&&(!q||(x.text+' '+x.author).toLowerCase().includes(q)))
    .sort((a,b)=>(+b.fav-+a.fav)||String(b.created_at||'').localeCompare(String(a.created_at||'')));
  const c=document.getElementById('qmCount'); if(c) c.textContent='· '+all.filter(x=>!+x.hidden).length+' active';
  L.innerHTML=items.slice(0,400).map(x=>'<div class="qm-row"><div style="flex:1;min-width:0"><div class="qm-t">“'+esc(x.text)+'”</div><div class="demo-note">— '+esc(x.author||'Unknown')+' · '+esc(x.category||'')+' · '+esc(x.source||'')+'</div></div>'+
    '<div class="qm-a"><button class="btn ghost" title="Favourite" onclick="qFav('+x.id+')">'+(+x.fav?'★':'☆')+'</button><button class="btn ghost" title="'+(+x.hidden?'Show again':'Hide')+'" onclick="qHide('+x.id+','+(+x.hidden?0:1)+')">'+(+x.hidden?'↺':'✕')+'</button><button class="btn ghost" title="Edit" onclick="editQuote(byId(\'quotes\','+x.id+'))">✎</button></div></div>').join('')||'<div class="empty">No quote here.</div>'; }
(function(){ const st=document.createElement('style'); st.textContent=
 '.vq-a{opacity:.8;font-style:normal;white-space:nowrap}.vq-acts{display:inline-flex;gap:2px;margin-left:6px;opacity:.35;transition:opacity .15s;vertical-align:middle}'+
 '.hero-copy p:hover .vq-acts,.quote-card:hover .vq-acts,.hero-date:hover .vq-acts{opacity:1}'+
 '.vq-acts button{background:transparent;border:0;color:inherit;cursor:pointer;font-size:13px;padding:1px 4px;border-radius:6px}.vq-acts button:hover{background:rgba(127,127,127,.18)}'+
 '.quote-card .vq-acts{position:absolute;top:14px;right:12px;margin:0}'+
 '#qovl{position:fixed;inset:0;z-index:48;display:none;align-items:center;justify-content:center;background:var(--ovlc,rgba(0,0,0,.4));backdrop-filter:blur(3px)}#qovl.show{display:flex}'+
 '.qm-box{width:min(820px,94vw);max-height:88vh;display:flex;flex-direction:column;background:var(--panel);color:var(--txt);border:1px solid var(--line);border-radius:18px;padding:18px;box-shadow:var(--sh2)}'+
 '.qm-list{margin-top:10px;overflow:auto;flex:1}.qm-row{display:flex;gap:10px;align-items:flex-start;padding:9px 4px;border-top:1px solid var(--line)}'+
 '.qm-t{font-size:13.5px;line-height:1.45}.qm-a{display:flex;gap:4px}.qm-a .btn{padding:3px 8px;font-size:12px}';
 document.head.appendChild(st); })();
{ const _qSetView=setView; setView=function(v){ if(v==='dash'&&VIEW!=='dash') DASH_Q=null; return _qSetView(v); }; }

document.querySelectorAll('.nav').forEach(b=>b.onclick=()=>setView(b.dataset.v));
document.getElementById('search').addEventListener('input',e=>{ Q=e.target.value.toLowerCase(); render(); });
document.addEventListener('keydown',e=>{
  const tag=document.activeElement.tagName;
  if(e.key==='Escape'){ if(FOCUS.running){document.body.classList.remove('zen-shell');} else {document.getElementById('focusovl').classList.remove('show');document.body.classList.remove('zen-shell');} document.getElementById('ovl').classList.remove('show'); document.activeElement.blur(); return; }
  if(tag==='INPUT'||tag==='TEXTAREA'||tag==='SELECT') return;
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){e.preventDefault();openCommandCenter();}
  else if(e.key==='/'){ e.preventDefault(); document.getElementById('search').focus(); }
  else if(e.key==='n'){ e.preventDefault(); quickNew(); }
  else if(e.key==='t'){ e.preventDefault(); toggleTheme(); }
  else if(e.key>='1'&&e.key<='8'){ const v=['dash','board','projects','agenda','daily','analytics','matrix','notes'][+e.key-1]; if(v) setView(v); }
});

load();

(function(){
  const P={
    printemps:{shape:'petal',colors:['#f4a6c0','#f7c4d6','#e98fb0','#c5e6b8'],vy:26,sway:34,alpha:.85},
    ete:{shape:'glow',colors:['#ffd25a','#ffb347','#fff0a0'],vy:-14,sway:22,alpha:.75},
    automne:{shape:'leaf',colors:['#c8501e','#e08a1e','#a63a14','#d9a21b'],vy:34,sway:48,alpha:.85},
    hiver:{shape:'flake',colors:['#ffffff','#dbe9ff','#bcd4f5'],vy:22,sway:20,alpha:.9}
  };
  const cv=document.getElementById('seasonFx'); if(!cv) return;
  const ctx=cv.getContext('2d'), reduce=matchMedia('(prefers-reduced-motion: reduce)');
  let theme=null, W=0, H=0, parts=[], running=false, last=0;
  const rnd=(a,b)=>a+Math.random()*(b-a);
  function make(init){ const z=rnd(.35,1); return {x:rnd(0,W),y:init?rnd(0,H):(P[theme].vy<0?H+20:-20),z,size:rnd(7,15)*z,rot:rnd(0,6.28),vr:rnd(-.6,.6),ph:rnd(0,6.28),fr:rnd(.25,.6),col:Math.floor(rnd(0,4))}; }
  function resize(){ const d=Math.min(devicePixelRatio||1,2); W=innerWidth; H=innerHeight; cv.width=W*d; cv.height=H*d; ctx.setTransform(d,0,0,d,0,0);
    const n=Math.max(28,Math.min(80,Math.round(W*H/20000))); while(parts.length<n) parts.push(make(true)); parts.length=n; }
  function draw(p,T,col){ const s=p.size; ctx.fillStyle=col;
    if(T.shape==='petal'){ ctx.beginPath(); ctx.ellipse(0,0,s*.55,s,0,0,6.2832); ctx.fill(); }
    else if(T.shape==='leaf'){ ctx.beginPath(); ctx.moveTo(0,-s); ctx.quadraticCurveTo(s*.9,-s*.2,0,s); ctx.quadraticCurveTo(-s*.9,-s*.2,0,-s); ctx.fill(); }
    else if(T.shape==='glow'){ const g=ctx.createRadialGradient(0,0,0,0,0,s*1.6); g.addColorStop(0,col); g.addColorStop(1,'rgba(255,210,90,0)'); ctx.fillStyle=g; ctx.beginPath(); ctx.arc(0,0,s*1.6,0,6.2832); ctx.fill(); }
    else { ctx.beginPath(); ctx.arc(0,0,s*.38,0,6.2832); ctx.fill(); } }
  function frame(now){ if(!running||!theme) return; const dt=Math.min((now-last)/1000,.05); last=now; const k=reduce.matches?.2:1, T=P[theme];
    ctx.clearRect(0,0,W,H);
    for(const p of parts){ p.ph+=p.fr*dt*k; p.rot+=p.vr*dt*k; p.y+=T.vy*p.z*dt*k; p.x+=Math.sin(p.ph)*T.sway*p.z*dt*k;
      if(T.vy>=0?p.y>H+30:p.y<-30) Object.assign(p,make(false)); if(p.x<-30)p.x=W+30; else if(p.x>W+30)p.x=-30;
      ctx.save(); ctx.translate(p.x,p.y); ctx.rotate(T.shape==='glow'?0:p.rot);
      ctx.globalAlpha=.6*T.alpha*(.35+.65*p.z)*(T.shape==='glow'?.55+.45*Math.sin(p.ph*2):1);
      draw(p,T,T.colors[p.col%T.colors.length]); ctx.restore(); }
    requestAnimationFrame(frame); }
  function start(){ if(!running&&theme&&!document.hidden){ running=true; last=performance.now(); requestAnimationFrame(frame); } }
  function sync(){ const t=document.documentElement.dataset.theme; const on=!!P[t];
    document.documentElement.classList.toggle('season-on',on);
    if(on){ if(t!==theme){ theme=t; parts=[]; resize(); } start(); } else { theme=null; running=false; ctx.clearRect(0,0,W,H); } }
  document.addEventListener('visibilitychange',()=>{ if(document.hidden) running=false; else start(); });
  addEventListener('resize',()=>{ if(theme) resize(); });
  new MutationObserver(sync).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
  sync();
})();


</script>
</body>
</html>
'''


SW_JS = r'''
const C='vanoatlas-v714-20261009';
self.addEventListener('install',e=>{e.waitUntil(caches.open(C).then(c=>c.addAll(['/','/manifest.json','/icon-192.png','/icon-512.png'])));self.skipWaiting();});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k!==C).map(k=>caches.delete(k)))).then(()=>self.clients.claim()));});
self.addEventListener('fetch',e=>{
  const u=new URL(e.request.url);
  if(e.request.method==='GET'&&(u.pathname==='/'||u.pathname==='/index.html'||u.pathname==='/manifest.json')){
    e.respondWith(fetch(e.request.url,{cache:'no-cache',credentials:'same-origin'}).then(r=>{const cl=r.clone();caches.open(C).then(c=>c.put(e.request,cl));return r;}).catch(()=>caches.match(u.pathname==='/index.html'?'/':e.request)));
  }
});
'''

_V_GLYPH = ["10001", "10001", "10001", "10001", "01010", "01010", "00100"]


def _png(width, height, rgba_bytes):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(rgba_bytes[y * stride:(y + 1) * stride])
    idat = zlib.compress(bytes(raw), 9)
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def make_icon(size):
    bg = (0x1F, 0x4E, 0x37, 255)
    fg = (0xFB, 0xF7, 0xEF, 255)
    px = [bg] * (size * size)
    gh, gw = len(_V_GLYPH), len(_V_GLYPH[0])
    box_h = int(size * 0.56)
    box_w = int(box_h * gw / gh)
    ox, oy = (size - box_w) // 2, (size - box_h) // 2
    for gy in range(box_h):
        sy = min(gy * gh // box_h, gh - 1)
        for gx in range(box_w):
            sx = min(gx * gw // box_w, gw - 1)
            if _V_GLYPH[sy][sx] == "1":
                px[(oy + gy) * size + (ox + gx)] = fg
    buf = bytearray()
    for p in px:
        buf.extend(p)
    return _png(size, size, bytes(buf))


ICON192 = make_icon(192)
ICON512 = make_icon(512)

MANIFEST = json.dumps({
    "name": "VanoAtlas", "short_name": "VanoAtlas",
    "start_url": "/", "display": "standalone",
    "background_color": "#FBF7EF", "theme_color": "#1F4E37",
    "icons": [
        {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
    ],
})



import re as _re
import ssl as _ssl
import urllib.request as _urlreq
import urllib.parse as _urlparse
import xml.etree.ElementTree as _ET

_UA = "VanoAtlas/6 (personal research tracker; mailto:local)"


def _http_get(url, accept=None, timeout=20):
    headers = {"User-Agent": _UA}
    if accept:
        headers["Accept"] = accept
    contexts = [None]
    try:
        import certifi
        contexts.append(_ssl.create_default_context(cafile=certifi.where()))
    except Exception:
        pass
    last = None
    for ctx in contexts:
        try:
            req = _urlreq.Request(url, headers=headers)
            with _urlreq.urlopen(req, timeout=timeout, context=ctx) as r:
                return r.read()
        except Exception as e:
            last = e
    if url.startswith("https://"):
        try:
            req = _urlreq.Request("http://" + url[8:], headers=headers)
            with _urlreq.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e
    raise last or RuntimeError("network error")


QUOTES_SEED = [
    ("Mathematics is the art of giving the same name to different things.", "Henri Poincaré", "Mathematics"),
    ("It is by logic that we prove, but by intuition that we discover.", "Henri Poincaré", "Mathematics"),
    ("Science is built up of facts, as a house is built of stones; but an accumulation of facts is no more a science than a heap of stones is a house.", "Henri Poincaré", "Science"),
    ("We must know. We will know.", "David Hilbert", "Mathematics"),
    ("The art of doing mathematics consists in finding that special case which contains all the germs of generality.", "David Hilbert", "Mathematics"),
    ("The essence of mathematics lies in its freedom.", "Georg Cantor", "Mathematics"),
    ("In mathematics the art of proposing a question must be held of higher value than solving it.", "Georg Cantor", "Research"),
    ("A mathematician who is not also something of a poet will never be a perfect mathematician.", "Karl Weierstrass", "Mathematics"),
    ("Young man, in mathematics you don't understand things. You just get used to them.", "John von Neumann", "Mathematics"),
    ("Mathematics is the queen of the sciences.", "Carl Friedrich Gauss", "Mathematics"),
    ("The mathematician's patterns, like the painter's or the poet's, must be beautiful.", "G. H. Hardy", "Mathematics"),
    ("Beauty is the first test: there is no permanent place in the world for ugly mathematics.", "G. H. Hardy", "Mathematics"),
    ("Pure mathematics is, in its way, the poetry of logical ideas.", "Albert Einstein", "Mathematics"),
    ("Do not worry about your difficulties in mathematics. I can assure you mine are still greater.", "Albert Einstein", "Mathematics"),
    ("The important thing is not to stop questioning.", "Albert Einstein", "Research"),
    ("If I have seen further it is by standing on the shoulders of Giants.", "Isaac Newton", "Research"),
    ("God made the integers, all else is the work of man.", "Leopold Kronecker", "Mathematics"),
    ("Mathematics, rightly viewed, possesses not only truth, but supreme beauty.", "Bertrand Russell", "Mathematics"),
    ("Mathematics is the music of reason.", "James Joseph Sylvester", "Mathematics"),
    ("Algebra is the offer made by the devil to the mathematician.", "Michael Atiyah", "Mathematics"),
    ("Mathematics is not about numbers, equations, computations, or algorithms: it is about understanding.", "William Thurston", "Mathematics"),
    ("The only way to learn mathematics is to do mathematics.", "Paul Halmos", "Mathematics"),
    ("A good stack of examples, as large as possible, is indispensable for a thorough understanding of any concept.", "Paul Halmos", "Research"),
    ("It appears to me that if one wants to make progress in mathematics, one should study the masters and not the pupils.", "Niels Henrik Abel", "Research"),
    ("Proofs really aren't there to convince you that something is true — they're there to show you why it is true.", "Andrew Gleason", "Mathematics"),
    ("What I cannot create, I do not understand.", "Richard Feynman", "Research"),
    ("The first principle is that you must not fool yourself — and you are the easiest person to fool.", "Richard Feynman", "Research"),
    ("Research is to see what everybody else has seen, and to think what nobody else has thought.", "Albert Szent-Györgyi", "Research"),
    ("In the fields of observation chance favours only the prepared mind.", "Louis Pasteur", "Research"),
    ("Science is a way of thinking much more than it is a body of knowledge.", "Carl Sagan", "Science"),
    ("The opposite of a correct statement is a false statement. But the opposite of a profound truth may well be another profound truth.", "Niels Bohr", "Science"),
    ("An expert is a man who has made all the mistakes which can be made in a very narrow field.", "Niels Bohr", "Research"),
    ("The seeker after the truth is not one who studies the writings of the ancients and puts his trust in them, but rather the one who suspects his faith in them.", "Ibn al-Haytham", "Research"),
    ("Divide each of the difficulties under examination into as many parts as possible, and as might be necessary for its adequate solution.", "René Descartes", "Research"),
    ("What is well conceived is clearly said, and the words to say it come easily.", "Nicolas Boileau", "Writing"),
    ("Wonder is the feeling of a philosopher, and philosophy begins in wonder.", "Plato", "Philosophy"),
    ("The unexamined life is not worth living.", "Socrates", "Philosophy"),
    ("Whereof one cannot speak, thereof one must be silent.", "Ludwig Wittgenstein", "Philosophy"),
    ("He who has a why to live can bear almost any how.", "Friedrich Nietzsche", "Philosophy"),
    ("Waste no more time arguing what a good man should be. Be one.", "Marcus Aurelius", "Discipline"),
    ("The impediment to action advances action. What stands in the way becomes the way.", "Marcus Aurelius", "Discipline"),
    ("It is not that we have a short time to live, but that we waste a lot of it.", "Seneca", "Discipline"),
    ("We are what we repeatedly do. Excellence, then, is not an act, but a habit.", "Will Durant", "Discipline"),
    ("A journey of a thousand miles begins with a single step.", "Laozi", "Discipline"),
    ("Genius is one percent inspiration and ninety-nine percent perspiration.", "Thomas Edison", "Discipline"),
    ("Nothing in life is to be feared, it is only to be understood.", "Marie Curie", "Science"),
    ("Knowledge is power.", "Francis Bacon", "Philosophy"),
    ("To those who do not know mathematics it is difficult to get across a real feeling as to the beauty, the deepest beauty, of nature.", "Richard Feynman", "Science"),
]
QUOTES_PEOPLE = [
    ("Henri Poincaré", "Mathematics"), ("David Hilbert", "Mathematics"), ("Carl Friedrich Gauss", "Mathematics"),
    ("Leonhard Euler", "Mathematics"), ("Georg Cantor", "Mathematics"), ("G. H. Hardy", "Mathematics"),
    ("Srinivasa Ramanujan", "Mathematics"), ("Emmy Noether", "Mathematics"), ("Hermann Weyl", "Mathematics"),
    ("John von Neumann", "Mathematics"), ("Paul Erdős", "Mathematics"), ("Alexander Grothendieck", "Mathematics"),
    ("Michael Atiyah", "Mathematics"), ("William Thurston", "Mathematics"), ("Paul Halmos", "Mathematics"),
    ("Bernhard Riemann", "Mathematics"), ("Évariste Galois", "Mathematics"), ("Sofia Kovalevskaya", "Mathematics"),
    ("Blaise Pascal", "Mathematics"), ("Pierre-Simon Laplace", "Mathematics"), ("Alan Turing", "Mathematics"),
    ("Kurt Gödel", "Mathematics"), ("George Pólya", "Research"), ("Terence Tao", "Mathematics"),
    ("Isaac Newton", "Science"), ("Albert Einstein", "Science"), ("Richard Feynman", "Science"),
    ("Marie Curie", "Science"), ("Niels Bohr", "Science"), ("Paul Dirac", "Science"), ("Max Planck", "Science"),
    ("Galileo Galilei", "Science"), ("Carl Sagan", "Science"), ("Louis Pasteur", "Science"),
    ("Ibn al-Haytham", "Science"), ("Bertrand Russell", "Philosophy"), ("Ludwig Wittgenstein", "Philosophy"),
    ("René Descartes", "Philosophy"), ("Plato", "Philosophy"), ("Aristotle", "Philosophy"),
    ("Friedrich Nietzsche", "Philosophy"), ("Baruch Spinoza", "Philosophy"), ("Immanuel Kant", "Philosophy"),
    ("Marcus Aurelius", "Discipline"), ("Seneca the Younger", "Discipline"), ("Epictetus", "Discipline"),
    ("Michel de Montaigne", "Philosophy"), ("Ibn Khaldun", "Philosophy"), ("Rumi", "Philosophy"),
]
QUOTES_STATE = {"running": False, "msg": "Idle", "error": "", "last": "", "added": 0}
_Q_EN = {"the", "is", "of", "and", "to", "a", "in", "that", "we", "not", "it", "be", "are", "one", "what", "you"}


def _q_norm(t):
    return _re.sub(r"[^a-z0-9]+", "", str(t).lower())[:160]


def _q_setting(k, v=None):
    conn = db()
    if v is None:
        r = conn.execute("SELECT value FROM app_settings WHERE key=?", (k,)).fetchone()
        conn.close()
        return r["value"] if r else None
    conn.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES(?,?)", (k, str(v)))
    conn.commit()
    conn.close()


def quotes_add(items):
    conn = db()
    have = {_q_norm(r["text"]) for r in conn.execute("SELECT text FROM quotes")}
    now = datetime.now().isoformat(timespec="seconds")
    n = 0
    for text, author, src, cat in items:
        text = " ".join(str(text or "").split()).strip().strip('"“”').strip()
        k = _q_norm(text)
        if len(k) < 12 or k in have:
            continue
        have.add(k)
        conn.execute("INSERT INTO quotes(text,author,source,category,fav,hidden,created_at) VALUES(?,?,?,?,0,0,?)",
                     (text, (author or "Unknown").strip(), src, cat, now))
        n += 1
    conn.commit()
    conn.close()
    return n


def quotes_seed():
    if _q_setting("quotes_seeded"):
        return
    quotes_add([(t, a, "VanoAtlas", c) for t, a, c in QUOTES_SEED])
    _q_setting("quotes_seeded", datetime.now().isoformat(timespec="seconds"))


def _wq_clean(s):
    import html as _html
    s = _re.sub(r"<ref[^>]*/>", "", s)
    s = _re.sub(r"<ref[^>]*>.*?</ref>", "", s, flags=_re.S)
    for _ in range(5):
        s = _re.sub(r"\{\{[^{}]*\}\}", "", s)
    s = _re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", s)
    s = _re.sub(r"\[https?://\S+\s+([^\]]*)\]", r"\1", s)
    s = _re.sub(r"\[https?://\S+\]", "", s)
    s = _re.sub(r"<br\s*/?>", " ", s)
    s = _re.sub(r"<[^>]+>", "", s)
    s = s.replace("'''", "").replace("''", "")
    s = _html.unescape(s)
    return " ".join(s.split()).strip(" *:#").strip('"“”').strip()


def _wq_ok(t):
    if not (30 <= len(t) <= 260) or _re.search(r"[{}=|<>\[\]]|https?:|\bp\.\s*\d", t):
        return False
    if not (t[0].isalpha() or t[0] in "'‘"):
        return False
    words = set(_re.findall(r"[a-z]+", t.lower()))
    return len(words & _Q_EN) >= 2


def wikiquote_quotes(page):
    url = ("https://en.wikiquote.org/w/api.php?action=parse&format=json&prop=wikitext&redirects=1&page="
           + _urlparse.quote(page.replace(" ", "_")))
    w = json.loads(_http_get(url, timeout=25))["parse"]["wikitext"]["*"]
    stop = _re.search(r"^==\s*(Quotes about|About\b|Disputed|Misattributed|Attributed|External links|See also|Sources|References)",
                      w, _re.M | _re.I)
    if stop:
        w = w[:stop.start()]
    out = []
    for line in w.splitlines():
        if not line.startswith("*") or line.startswith("**") or line.startswith("*:"):
            continue
        t = _wq_clean(line[1:])
        if _wq_ok(t):
            out.append(t)
    return out


def quotes_collect(n_pages=8):
    import random as _random
    if QUOTES_STATE["running"]:
        return QUOTES_STATE
    QUOTES_STATE.update(running=True, msg="Collecting quotes…", error="")
    added, errs = 0, []
    try:
        for name, cat in _random.sample(QUOTES_PEOPLE, min(n_pages, len(QUOTES_PEOPLE))):
            QUOTES_STATE["msg"] = f"Wikiquote · {name}"
            try:
                qs = wikiquote_quotes(name)
                _random.shuffle(qs)
                added += quotes_add([(t, name.replace("Seneca the Younger", "Seneca"), "Wikiquote", cat) for t in qs[:10]])
            except Exception as e:
                errs.append(f"{name}: {str(e)[:80]}")
            time.sleep(1)
        QUOTES_STATE["msg"] = "ZenQuotes"
        try:
            d = json.loads(_http_get("https://zenquotes.io/api/quotes", timeout=20))
            added += quotes_add([(x.get("q", ""), x.get("a", "") or "Unknown", "ZenQuotes", "Motivation") for x in d
                                 if isinstance(x, dict) and x.get("q") and "zenquotes" not in (x.get("q", "") + x.get("a", "")).lower()
                                 and 20 <= len(x.get("q", "")) <= 260])
        except Exception as e:
            errs.append("ZenQuotes: " + str(e)[:80])
        now = datetime.now().isoformat(timespec="seconds")
        if added or not errs:
            _q_setting("quotes_last_collect", now)
        QUOTES_STATE.update(msg=f"{added} new quote{'s' if added != 1 else ''} collected", last=now, added=added,
                            error=("; ".join(errs[:3]) if errs and not added else ""))
    except Exception as e:
        QUOTES_STATE.update(msg="Collection failed", error=str(e)[:200])
    finally:
        QUOTES_STATE["running"] = False
    return QUOTES_STATE


def _quotes_loop():
    time.sleep(45)
    while True:
        try:
            last = _q_setting("quotes_last_collect")
            if not last or datetime.fromisoformat(last) < datetime.now() - timedelta(days=7):
                quotes_collect()
        except Exception as e:
            QUOTES_STATE["error"] = str(e)[:200]
        time.sleep(6 * 3600)






def _meta(k, v=None):
    k = "meta_" + k
    c = db()
    try:
        if v is None:
            r = c.execute("SELECT value FROM app_settings WHERE key=?", (k,)).fetchone()
            return r["value"] if r else None
        c.execute("INSERT INTO app_settings(key,value) VALUES(?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
        c.commit()
    finally:
        c.close()


PLANNER_DEFAULT = {"wake": "07:00", "leave": "08:15", "am_start": "09:00", "am_end": "12:00",
                   "pm_start": "13:00", "pm_end": "17:00", "meet_day": 0, "meet_start": "10:00",
                   "meet_end": "11:00", "meet_title": "", "weekend": True}
PLAN_STATE = {"running": False, "msg": "Idle", "error": ""}


def planner_cfg():
    d = dict(PLANNER_DEFAULT)
    try:
        d.update(json.loads(_meta("planner_cfg") or "{}"))
    except Exception:
        pass
    return d


def planner_save(**kw):
    d = planner_cfg()
    for k, v in kw.items():
        if k in PLANNER_DEFAULT:
            d[k] = int(v) if k == "meet_day" else (str(v) in ("1", "true", "True") if k == "weekend" else str(v))
    _meta("planner_cfg", json.dumps(d))
    planner_ensure_meeting(force=True)
    return d


def _hm(s):
    h, m = (s or "0:0").split(":")[:2]
    return int(h) * 60 + int(m)


def _fmt(mins):
    return f"{mins // 60:02d}:{mins % 60:02d}"


def planner_ensure_meeting(force=False):
    cfg = planner_cfg()
    c = db()
    try:
        title = (cfg.get("meet_title") or "").strip()
        if not title:
            return
        row = c.execute("SELECT id FROM meetings WHERE title=? AND recur_freq='weekly'", (title,)).fetchone()
        today = datetime.now().date()
        first = today + timedelta(days=(cfg["meet_day"] - today.weekday()) % 7)
        data = {"title": title, "meeting_date": first.isoformat(), "meeting_type": "Advisory Meeting",
                "start_time": cfg["meet_start"], "end_time": cfg["meet_end"], "meeting_time": cfg["meet_start"],
                "attendees": "", "location": "",
                "recur_freq": "weekly", "recur_until": (today + timedelta(days=365)).isoformat(),
                "description": "Weekly meeting (added by the Day Planner)."}
        if row is None:
            c.close()
            db_insert("meetings", data)
            return
        if force:
            c.execute("UPDATE meetings SET start_time=?, end_time=?, meeting_time=?, meeting_date=? WHERE id=?",
                      (cfg["meet_start"], cfg["meet_end"], cfg["meet_start"], first.isoformat(), row["id"]))
            c.commit()
    finally:
        try:
            c.close()
        except Exception:
            pass


def _plan_candidates(day):
    c = db()
    rows = [dict(r) for r in c.execute("SELECT * FROM tasks WHERE status!='Done'")]
    c.close()
    di = day.isoformat()
    def key(t):
        dl = t.get("deadline") or "9999-12-31"
        return (0 if (t.get("planned_date") or "") == di else 1,
                0 if dl <= (day + timedelta(days=3)).isoformat() else 1,
                0 if t.get("status") == "In Progress" else 1,
                {"High": 0, "Normal": 1, "Low": 2}.get(t.get("priority"), 1), dl)
    return sorted(rows, key=key)


def planner_build(day=None, replace=False):
    PLAN_STATE.update(running=True, msg="Planning the day…", error="")
    try:
        if True:
            day = day or datetime.now().date()
            di = day.isoformat()
            cfg = planner_cfg()
            mark = "plan_ids_" + di
            old = json.loads(_meta(mark) or "[]")
            c = db()
            if old and not replace:
                c.close()
                PLAN_STATE["msg"] = "Today is already planned"
                return
            if old:
                c.execute(f"DELETE FROM daily_tasks WHERE done=0 AND id IN ({','.join('?' * len(old))})", old)
                c.commit()
            c.close()
            wd = day.weekday()
            items = []
            add = lambda s, e, title, cat: items.append((s, e, title, cat))
            wake, leave = _hm(cfg["wake"]), _hm(cfg["leave"])
            add(wake, wake + 30, "Wake up · water, stretch", "Health")
            add(wake + 30, leave - 10, "Breakfast & get ready", "Personal")
            if wd < 5:
                add(leave, leave, "Leave home", "Personal")
            if wd < 5:
                am0, am1, pm0, pm1 = _hm(cfg["am_start"]), _hm(cfg["am_end"]), _hm(cfg["pm_start"]), _hm(cfg["pm_end"])
                add(am0 - 30, am0, "Plan the day: priorities and inbox", "Research")
                tasks = _plan_candidates(day)
                blocks = [(am0, am0 + 120, "Deep work"), (am0 + 135, am1, "Deep work"), (pm0, pm0 + 90, "Work")]
                is_meet = wd == int(cfg["meet_day"])
                ms, me = _hm(cfg["meet_start"]), _hm(cfg["meet_end"])
                if is_meet:
                    if pm0 + 90 < ms - 60:
                        blocks.append((pm0 + 90, ms - 60, "Work"))
                    add(ms - 60, ms, "Prepare the meeting: progress since last week, open questions, next steps", "Research")
                    add(ms, me, cfg["meet_title"], "Research")
                    add(me, me + 20, "Write the meeting notes and the action items", "Research")
                    if me + 20 < pm1 - 30:
                        blocks.append((me + 20, pm1 - 30, "Work"))
                else:
                    blocks.append((pm0 + 90, pm1 - 30, "Work"))
                extra = []
                for i, (s, e, label) in enumerate(blocks):
                    if s >= e:
                        continue
                    if i < len(tasks):
                        tk = tasks[i]
                        extra_t = f" · due {tk['deadline']}" if tk.get("deadline") else ""
                        add(s, e, f"{label}: {tk['title']}{extra_t}", "Research")
                    elif extra:
                        add(s, e, extra.pop(0), "Research")
                    else:
                        add(s, e, f"{label}: focused research", "Research")
                    if i == 0:
                        add(e, e + 15, "Break · walk, water", "Health")
                add(am1, pm0, "Lunch break", "Personal")
                for x in extra[:1]:
                    add(pm1 - 60, pm1 - 30, x, "Research")
                wrap = max(pm1 - 30, me + 20) if is_meet else pm1 - 30
                if wrap < pm1:
                    add(wrap, pm1, "Wrap-up: mark what is done, plan tomorrow", "Research")
                add(pm1 + 60, pm1 + 120, "Sport or walk", "Sport")
            elif cfg.get("weekend"):
                add(_hm("09:30"), _hm("11:00"), "Light research: read one paper", "Research")
                add(_hm("11:00"), _hm("12:00"), "Weekly review: what moved forward, priorities for next week", "Research")
                add(_hm("16:00"), _hm("17:30"), "Sport, family and friends", "Social")
            ids = []
            for s, e, title, cat in sorted(items):
                ids.append(db_insert("daily_tasks", {"title": title, "category": cat, "done": 0, "task_date": di,
                                                     "task_time": _fmt(s), "task_time_end": _fmt(e) if e > s else ""}))
            _meta(mark, json.dumps(ids))
            PLAN_STATE["msg"] = f"Day planned: {len(ids)} entries"
    except Exception as e:
        PLAN_STATE.update(error=str(e)[:300], msg="Error")
    finally:
        PLAN_STATE["running"] = False


_PAGE = {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _gzip_ok(self, body):
        return len(body) > 1400 and "gzip" in (self.headers.get("Accept-Encoding") or "")

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        gz = self._gzip_ok(body)
        if gz:
            import gzip as _gz
            body = _gz.compress(body, 5)
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        if gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _page(self):
        if not _PAGE.get("etag"):
            import gzip as _gz
            raw = HTML.encode()
            _PAGE.update(raw=raw, gz=_gz.compress(raw, 6), etag='"' + _hashlib.md5(raw).hexdigest()[:16] + '"')
        if self.headers.get("If-None-Match") == _PAGE["etag"]:
            self.send_response(304)
            self.send_header("ETag", _PAGE["etag"])
            self.end_headers()
            return
        gz = "gzip" in (self.headers.get("Accept-Encoding") or "")
        body = _PAGE["gz"] if gz else _PAGE["raw"]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("ETag", _PAGE["etag"])
        if gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n)) if n else {}

    def _route(self):
        parts = urlparse(self.path).path.strip("/").split("/")
        if len(parts) >= 2 and parts[0] == "api" and parts[1] in TABLES:
            return parts[1], (int(parts[2]) if len(parts) > 2 else None)
        return None, None

    def _raw(self, body, ctype, no_cache=False):
        self._raw_bytes(body.encode(), ctype, no_cache=no_cache)

    def _raw_bytes(self, body, ctype, no_cache=False):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if no_cache:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, fp, ctype=None, cache=False):
        data = Path(fp).read_bytes()
        ctype = ctype or mimetypes.guess_type(str(fp))[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            try:
                a = int(a or 0)
                b = int(b) if b else len(data) - 1
            except ValueError:
                a, b = 0, len(data) - 1
            chunk = data[a:b + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {a}-{a + len(chunk) - 1}/{len(data)}")
        else:
            chunk = data
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(chunk)))
        self.send_header("Cache-Control", "public, max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(chunk)

    def do_GET(self):
        u = urlparse(self.path)
        path = u.path
        if path.startswith("/api/planner/"):
            from urllib.parse import parse_qs as _pq
            q = {k: v[0] for k, v in _pq(u.query, keep_blank_values=True).items()}
            try:
                if path == "/api/planner/replan":
                    planner_build(replace=True)
                    self._json({"ok": True, **PLAN_STATE})
                elif path == "/api/planner/config":
                    self._json(planner_cfg())
                elif path == "/api/planner/save":
                    self._json(planner_save(**q))
                else:
                    self._json({"error": "unknown"}, 404)
            except Exception as e:
                self._json({"error": str(e)}, 500)
            return
        if path == "/" or path == "/index.html":
            self._page()
        elif path == "/sw.js":
            self._raw(SW_JS, "application/javascript", no_cache=True)
        elif path == "/manifest.json":
            self._raw(MANIFEST, "application/manifest+json")
        elif path == "/icon-192.png":
            self._raw_bytes(ICON192, "image/png")
        elif path == "/icon-512.png":
            self._raw_bytes(ICON512, "image/png")
        elif path == "/api/quotes/collect":
            if not QUOTES_STATE["running"]:
                QUOTES_STATE["running"] = True
                QUOTES_STATE["msg"] = "Starting…"
                def _go():
                    QUOTES_STATE["running"] = False
                    quotes_collect()
                threading.Thread(target=_go, daemon=True).start()
            self._json(dict(QUOTES_STATE))
        elif path == "/api/quotes/status":
            self._json(dict(QUOTES_STATE))
        elif path == "/api/ping":
            self._json({"ok": True, "version": APP_VERSION})
        elif path == "/api/all":
            self._json(db_all())
        elif path == "/api/icloud/status":
            self._json(icloud_status())
        elif path == "/api/settings":
            self._json(get_settings())
        elif path == "/api/data/health":
            self._json(data_health())
        elif path.startswith("/api/notes/") and path.endswith("/pdf"):
            self._serve_note_pdf(path.split("/")[3])
        elif path.startswith("/assets/"):
            self._serve_asset(path[len("/assets/"):])
        else:
            self._json({"error": "not found"}, 404)

    def _serve_asset(self, name):
        safe = Path(name).name
        fp = ASSETS_DIR / safe
        if not safe or not fp.is_file() or ASSETS_DIR not in fp.resolve().parents:
            self._json({"error": "not found"}, 404)
            return
        ctype = mimetypes.guess_type(fp.name)[0] or "application/octet-stream"
        data = fp.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=604800")
        self.end_headers()
        self.wfile.write(data)

    def _serve_note_pdf(self, rid):
        conn = db()
        row = conn.execute("SELECT * FROM notes WHERE id=?", (rid,)).fetchone()
        conn.close()
        if not row:
            self._json({"error": "note not found"}, 404)
            return
        tex_source, prefer_engine = wrap_note_as_latex(row["title"], row["content"])
        pdf_path, error = compile_latex_to_pdf(tex_source, base_name=f"note_{rid}",
                                                prefer_engine=prefer_engine)
        if error:
            self._json({"error": error}, 500)
            return
        data = pdf_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'inline; filename="{pdf_path.name}"')
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/settings":
            self._json(set_settings(self._body()))
            return
        if path == "/api/data/cleanup":
            self._json(safe_data_cleanup())
            return
        if path == "/api/notify/test":
            mac_notify("VanoAtlas", "Test notification — notifications are working.")
            self._json({"ok": True})
            return
        if path == "/api/gcal/sync":
            self._json(gcal_sync())
            return
        if path == "/api/drive/backup":
            self._json(drive_backup())
            return
        if path == "/api/icloud/sync":
            self._json(icloud_sync())
            return
        if path == "/api/icloud/save_creds":
            body = self._body()
            email = (body.get("email") or "").strip()
            app_password = (body.get("app_password") or "").strip()
            if not email or not app_password:
                self._json({"ok": False, "error": "Apple ID and app-specific password are both required"})
                return
            _save_icloud_creds(email, app_password)
            self._json({"ok": True})
            return
        if path == "/api/icloud/disconnect":
            _icloud_disconnect()
            self._json({"ok": True})
            return
        table, _ = self._route()
        if table:
            rid = db_insert(table, self._body())
            self._json({"ok": True, "id": rid})
        else:
            self._json({"error": "not found"}, 404)

    def do_PUT(self):
        table, rid = self._route()
        if table and rid:
            db_update(table, rid, self._body())
            self._json({"ok": True})
        else:
            self._json({"error": "not found"}, 404)

    def do_DELETE(self):
        table, rid = self._route()
        if table and rid:
            db_delete(table, rid)
            self._json({"ok": True})
        else:
            self._json({"error": "not found"}, 404)


def port_busy(port):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def is_our_server(port):
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as r:
            return json.loads(r.read()).get("ok") is True
    except Exception:
        return False


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None



def stop_existing_vanoatlas(port):
    if not is_our_server(port):
        return False
    try:
        out = subprocess.check_output(["lsof", "-ti", f":{port}"], text=True, stderr=subprocess.DEVNULL)
        pids = {int(x.strip()) for x in out.splitlines() if x.strip().isdigit()}
        for pid in pids:
            if pid != os.getpid():
                os.kill(pid, signal.SIGTERM)
        deadline = time.time() + 2.5
        while time.time() < deadline and port_busy(port):
            time.sleep(0.1)
        return not port_busy(port)
    except Exception:
        return False



def main():
    silent = os.environ.get("VANOATLAS_SILENT") == "1"
    _v6_marker = DB_DIR / ".v6_backup_done"
    if DB_PATH.exists() and not _v6_marker.exists():
        print("VanoAtlas v6: backup ->", _backup_db("before_v6"))
        try:
            _v6_marker.write_text(datetime.now().isoformat())
        except OSError:
            pass
    init_db()
    try:
        quotes_seed()
    except Exception as e:
        print('quotes seed:', e)
    cleanup_on_upgrade()
    port = PORT
    url = f"http://localhost:{port}"

    if port_busy(port):
        if is_our_server(port):
            print(f"Replacing an older VanoAtlas instance on port {port}…")
            if not stop_existing_vanoatlas(port):
                print("Could not stop the existing VanoAtlas automatically.")
                print(f"Run: lsof -ti:{port} | xargs kill -9")
                return
        else:
            print(f"Port {port} is in use by another program (not VanoAtlas).")
            print(f"Close whatever is using port {port}, then run this again.")
            print(f"  Find it with:  lsof -i :{port}")
            return

    server = ThreadingHTTPServer(("0.0.0.0" if LAN else "127.0.0.1", port), Handler)
    if not silent:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    threading.Thread(target=_auto_backup_loop, daemon=True).start()
    threading.Thread(target=_auto_calendar_sync_loop, daemon=True).start()
    threading.Thread(target=_notify_loop, daemon=True).start()
    threading.Thread(target=_quotes_loop, daemon=True).start()
    print(f"VanoAtlas v{APP_VERSION} · running at {url}   (Ctrl-C to quit)")
    ip = lan_ip() if LAN else ""
    if ip:
        print(f"  On your phone (same Wi-Fi): http://{ip}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
