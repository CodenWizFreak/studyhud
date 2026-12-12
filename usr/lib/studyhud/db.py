"""SQLite persistence layer for StudyHUD (standard library only).

All user data lives in ~/.local/share/studyhud/studyhud.db (override the
directory with the STUDYHUD_DATA_DIR environment variable, handy for tests).

Conventions
-----------
* Timestamps are Unix epoch seconds (UTC); "local date" strings are YYYY-MM-DD.
* Day of week: 0 = Monday ... 6 = Sunday.  Medicine ``days_mask`` bit 0 = Monday.
"""
import datetime as dt
import os
import sqlite3
import time
import traceback

APP_DIR_NAME = "studyhud"
DEFAULT_SUBJECT_COLOR = "#3fd9ff"


def data_dir():
    d = os.environ.get("STUDYHUD_DATA_DIR")
    if not d:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "share")
        d = os.path.join(base, APP_DIR_NAME)
    os.makedirs(d, exist_ok=True)
    return d


def db_path():
    return os.path.join(data_dir(), "studyhud.db")


def today_str():
    return dt.date.today().isoformat()


SCHEMA = """
CREATE TABLE IF NOT EXISTS app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS daily_unlocks (
    unlocked_date TEXT PRIMARY KEY,
    unlocked_at   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS subjects (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL,
    color               TEXT NOT NULL DEFAULT '#3fd9ff',
    weekly_target_hours REAL NOT NULL DEFAULT 0,
    created_at          INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS study_logs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id   INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
    start_ts     INTEGER NOT NULL,
    end_ts       INTEGER NOT NULL,
    duration_sec INTEGER NOT NULL,
    mode         TEXT NOT NULL DEFAULT 'stopwatch',
    planned_sec  INTEGER NOT NULL DEFAULT 0,
    ended_by     TEXT NOT NULL DEFAULT 'stop',   -- stop | pause | complete | abort
    completed    INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_logs_start ON study_logs(start_ts);
CREATE TABLE IF NOT EXISTS weekly_template (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dow        INTEGER NOT NULL,
    start_time TEXT NOT NULL,
    end_time   TEXT NOT NULL,
    subject_id INTEGER REFERENCES subjects(id) ON DELETE CASCADE,
    topic      TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS todos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    scope      TEXT NOT NULL CHECK (scope IN ('daily','monthly')),
    period     TEXT NOT NULL,                  -- YYYY-MM-DD or YYYY-MM
    text       TEXT NOT NULL,
    done       INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_todos_scope ON todos(scope, period);
CREATE TABLE IF NOT EXISTS reminders (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    remind_on  TEXT NOT NULL,                  -- YYYY-MM-DD
    text       TEXT NOT NULL,
    shown      INTEGER NOT NULL DEFAULT 0,     -- 1 once it has chimed on its day
    created_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_reminders_day ON reminders(remind_on);
CREATE TABLE IF NOT EXISTS water_logs (
    log_date TEXT PRIMARY KEY,
    glasses  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS medicines (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    dosage      TEXT NOT NULL DEFAULT '',
    time_of_day TEXT NOT NULL,
    days_mask   INTEGER NOT NULL DEFAULT 127,
    active      INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS med_logs (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    med_id   INTEGER NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
    log_date TEXT NOT NULL,
    status   TEXT NOT NULL DEFAULT 'taken',
    ts       INTEGER NOT NULL,
    UNIQUE (med_id, log_date)
);
"""


class Database:
    def __init__(self, path=None):
        self.path = path or db_path()
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._subs = []
        self.data_version = 0
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self._first_run_setup()

    # ------------------------------------------------------------ plumbing
    def q(self, sql, params=()):
        return self.conn.execute(sql, params).fetchall()

    def one(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()

    def x(self, sql, params=()):
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur.lastrowid

    def close(self):
        try:
            self.conn.commit()
            self.conn.close()
        except sqlite3.Error:
            pass

    def subscribe(self, callback):
        self._subs.append(callback)

    def notify(self, topic):
        self.data_version += 1
        for cb in list(self._subs):
            try:
                cb(topic)
            except Exception:  # a broken view must never break the app
                traceback.print_exc()

    def _first_run_setup(self):
        if self.meta_get("install_year") is None:
            self.meta_set("install_year", str(dt.date.today().year))

    def reset_all(self):
        """Delete EVERYTHING the app has stored (logs, timetable, subjects, to-dos,
        water/medicine data, settings, wallpaper) and start fresh. Only today's
        daily-unlock stamp is kept so an offline user is not locked out by the gate."""
        c = self.conn
        for table in ("med_logs", "medicines", "water_logs", "todos", "reminders", "weekly_template",
                      "study_logs", "subjects", "settings", "app_meta"):
            c.execute(f"DELETE FROM {table}")
        c.execute("DELETE FROM daily_unlocks WHERE unlocked_date <> ?", (today_str(),))
        c.execute("DELETE FROM sqlite_sequence")
        c.commit()
        c.execute("VACUUM")
        for name in os.listdir(data_dir()):
            if name.startswith("wallpaper"):
                try:
                    os.remove(os.path.join(data_dir(), name))
                except OSError:
                    pass
        self._first_run_setup()
        self.notify("reset")

    # ---------------------------------------------------- meta & settings
    def meta_get(self, key, default=None):
        r = self.one("SELECT value FROM app_meta WHERE key=?", (key,))
        return r["value"] if r else default

    def meta_set(self, key, value):
        self.x("INSERT INTO app_meta(key,value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def get_setting(self, key, default=None):
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return r["value"] if r else default

    def set_setting(self, key, value):
        self.x("INSERT INTO settings(key,value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def calendar_bounds(self):
        """(first_day, last_day) of the locked 6-year calendar."""
        y = int(self.meta_get("install_year", dt.date.today().year))
        return dt.date(y, 1, 1), dt.date(y + 5, 12, 31)

    # ------------------------------------------------------- daily unlock
    def is_unlocked(self, date_str):
        return self.one("SELECT 1 FROM daily_unlocks WHERE unlocked_date=?",
                        (date_str,)) is not None

    def unlock(self, date_str):
        self.x("INSERT OR IGNORE INTO daily_unlocks(unlocked_date, unlocked_at) VALUES(?,?)",
               (date_str, int(time.time())))

    # ------------------------------------------------------------ subjects
    def subjects(self):
        return self.q("SELECT * FROM subjects ORDER BY id")

    def timetable_subjects(self):
        """Subjects that appear in the weekly timetable (what the HUD and the
        Subjects tab show)."""
        return self.q("SELECT s.* FROM subjects s WHERE EXISTS "
                      "(SELECT 1 FROM weekly_template t WHERE t.subject_id=s.id) "
                      "ORDER BY s.name COLLATE NOCASE")

    def subject_by_name(self, name):
        return self.one("SELECT * FROM subjects WHERE name=? COLLATE NOCASE", (name.strip(),))

    def template_minutes_by_subject(self):
        out = {}
        for r in self.q("SELECT subject_id, start_time, end_time FROM weekly_template"):
            sh, sm = map(int, r["start_time"].split(":"))
            eh, em = map(int, r["end_time"].split(":"))
            out[r["subject_id"]] = out.get(r["subject_id"], 0) + max(0, eh * 60 + em - sh * 60 - sm)
        return out

    def subject_days(self, sid):
        return [r["dow"] for r in self.q(
            "SELECT DISTINCT dow FROM weekly_template WHERE subject_id=? ORDER BY dow", (sid,))]

    def subject(self, sid):
        return self.one("SELECT * FROM subjects WHERE id=?", (sid,))

    def add_subject(self, name, color=DEFAULT_SUBJECT_COLOR, target_hours=0.0):
        return self.x("INSERT INTO subjects(name,color,weekly_target_hours,created_at) "
                      "VALUES(?,?,?,?)", (name, color, float(target_hours), int(time.time())))

    def update_subject(self, sid, **fields):
        allowed = {"name", "color", "weekly_target_hours"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields)
        self.x(f"UPDATE subjects SET {sets} WHERE id=?", (*fields.values(), sid))

    def delete_subject(self, sid):
        self.x("DELETE FROM subjects WHERE id=?", (sid,))

    # ---------------------------------------------------------- study logs
    def add_log(self, subject_id, start_ts, end_ts, duration_sec, mode,
                planned_sec=0, ended_by="stop"):
        completed = 1 if ended_by in ("stop", "complete") else 0
        return self.x(
            "INSERT INTO study_logs(subject_id,start_ts,end_ts,duration_sec,mode,"
            "planned_sec,ended_by,completed) VALUES(?,?,?,?,?,?,?,?)",
            (subject_id, int(start_ts), int(end_ts), int(duration_sec), mode,
             int(planned_sec), ended_by, completed))

    def logs_between(self, a, b):
        return self.q(
            "SELECT l.*, COALESCE(s.name,'(removed subject)') AS subject_name, "
            "COALESCE(s.color,'#888888') AS subject_color "
            "FROM study_logs l LEFT JOIN subjects s ON s.id=l.subject_id "
            "WHERE l.start_ts>=? AND l.start_ts<? ORDER BY l.start_ts", (int(a), int(b)))

    def seconds_between(self, a, b):
        r = self.one("SELECT COALESCE(SUM(duration_sec),0) AS s FROM study_logs "
                     "WHERE start_ts>=? AND start_ts<?", (int(a), int(b)))
        return int(r["s"])

    def timetable_seconds_between(self, a, b):
        """Seconds studied on subjects that are still in the timetable (the ones the
        Subjects tab lists). Time on removed subjects stays in the history/stats."""
        r = self.one("SELECT COALESCE(SUM(duration_sec),0) AS s FROM study_logs "
                     "WHERE start_ts>=? AND start_ts<? AND subject_id IN "
                     "(SELECT subject_id FROM weekly_template WHERE subject_id IS NOT NULL)",
                     (int(a), int(b)))
        return int(r["s"])

    def seconds_by_subject_between(self, a, b):
        return self.q(
            "SELECT s.id AS id, COALESCE(s.name,'(deleted subject)') AS name, "
            "COALESCE(s.color,'#888888') AS color, SUM(l.duration_sec) AS sec "
            "FROM study_logs l LEFT JOIN subjects s ON s.id=l.subject_id "
            "WHERE l.start_ts>=? AND l.start_ts<? GROUP BY s.id ORDER BY sec DESC",
            (int(a), int(b)))

    def day_totals(self, a, b):
        """{'YYYY-MM-DD': seconds} for local dates in [a, b)."""
        rows = self.q(
            "SELECT date(start_ts,'unixepoch','localtime') AS d, SUM(duration_sec) AS s "
            "FROM study_logs WHERE start_ts>=? AND start_ts<? GROUP BY d",
            (int(a), int(b)))
        return {r["d"]: int(r["s"]) for r in rows}

    def logged_overlap(self, subject_id, a, b):
        """Seconds of logged study for a subject overlapping the window [a, b]."""
        r = self.one(
            "SELECT COALESCE(SUM(MIN(duration_sec, MAX(0, MIN(end_ts,?) - MAX(start_ts,?)))),0) AS s "
            "FROM study_logs WHERE subject_id=? AND end_ts>? AND start_ts<?",
            (int(b), int(a), subject_id, int(a), int(b)))
        return int(r["s"])

    # ----------------------------------------------------- weekly template
    def template_for_dow(self, dow):
        return self.q(
            "SELECT t.*, s.name AS subject_name, s.color AS subject_color "
            "FROM weekly_template t LEFT JOIN subjects s ON s.id=t.subject_id "
            "WHERE t.dow=? ORDER BY t.start_time", (dow,))

    def add_block(self, dow, start, end, subject_id, topic=""):
        return self.x("INSERT INTO weekly_template(dow,start_time,end_time,subject_id,topic) "
                      "VALUES(?,?,?,?,?)", (dow, start, end, subject_id, topic.strip()))

    def delete_block(self, bid):
        row = self.one("SELECT subject_id FROM weekly_template WHERE id=?", (bid,))
        self.x("DELETE FROM weekly_template WHERE id=?", (bid,))
        if row and row["subject_id"] is not None:
            sid = row["subject_id"]
            # drop a subject nobody references any more (keeps the picker tidy);
            # subjects with study history are kept so past stats stay intact
            if (not self.one("SELECT 1 FROM weekly_template WHERE subject_id=?", (sid,))
                    and not self.one("SELECT 1 FROM study_logs WHERE subject_id=?", (sid,))):
                self.delete_subject(sid)

    def block_overlaps(self, dow, start, end, exclude_id=None):
        r = self.one("SELECT 1 FROM weekly_template WHERE dow=? AND start_time<? AND end_time>? "
                     "AND id<>?", (dow, end, start, -1 if exclude_id is None else exclude_id))
        return r is not None

    def update_block_times(self, bid, start, end):
        self.x("UPDATE weekly_template SET start_time=?, end_time=? WHERE id=?",
               (start, end, bid))

    def subject_exists(self, sid):
        return self.one("SELECT 1 FROM subjects WHERE id=?", (sid,)) is not None

    # --------------------------------------------------------------- todos
    def todos(self, scope, period):
        return self.q("SELECT * FROM todos WHERE scope=? AND period=? "
                      "ORDER BY done, id", (scope, period))

    def add_todo(self, scope, period, text):
        return self.x("INSERT INTO todos(scope,period,text,created_at) VALUES(?,?,?,?)",
                      (scope, period, text.strip(), int(time.time())))

    def set_todo_done(self, tid, done):
        self.x("UPDATE todos SET done=? WHERE id=?", (1 if done else 0, tid))

    def delete_todo(self, tid):
        self.x("DELETE FROM todos WHERE id=?", (tid,))

    def move_unfinished(self, from_date, to_date):
        self.x("UPDATE todos SET period=? WHERE scope='daily' AND period=? AND done=0",
               (to_date, from_date))

    # ----------------------------------------------------------- reminders
    def reminders(self, date_str):
        return self.q("SELECT * FROM reminders WHERE remind_on=? ORDER BY id", (date_str,))

    def reminder_days(self, start_str, end_str):
        """Set of YYYY-MM-DD strings in [start, end) that have a reminder."""
        return {r["remind_on"] for r in self.q(
            "SELECT DISTINCT remind_on FROM reminders WHERE remind_on>=? AND remind_on<?",
            (start_str, end_str))}

    def add_reminder(self, date_str, text):
        return self.x("INSERT INTO reminders(remind_on,text,created_at) VALUES(?,?,?)",
                      (date_str, text.strip(), int(time.time())))

    def delete_reminder(self, rid):
        self.x("DELETE FROM reminders WHERE id=?", (rid,))

    def take_due_reminders(self, date_str):
        """Reminders for ``date_str`` that have not chimed yet. They are marked as
        shown in the same step, so each reminder fires exactly once."""
        rows = self.q("SELECT * FROM reminders WHERE remind_on=? AND shown=0 ORDER BY id",
                      (date_str,))
        if rows:
            self.x("UPDATE reminders SET shown=1 WHERE remind_on=? AND shown=0", (date_str,))
        return rows

    # --------------------------------------------------------------- water
    def water_get(self, date_str):
        r = self.one("SELECT glasses FROM water_logs WHERE log_date=?", (date_str,))
        return int(r["glasses"]) if r else 0

    def water_add(self, date_str, n=1):
        self.x("INSERT INTO water_logs(log_date,glasses) VALUES(?,?) "
               "ON CONFLICT(log_date) DO UPDATE SET glasses=glasses+excluded.glasses",
               (date_str, n))

    # ------------------------------------------------------------ medicine
    def meds(self, active_only=True):
        sql = "SELECT * FROM medicines"
        if active_only:
            sql += " WHERE active=1"
        return self.q(sql + " ORDER BY time_of_day, id")

    def add_med(self, name, dosage, time_of_day, days_mask=127):
        return self.x("INSERT INTO medicines(name,dosage,time_of_day,days_mask) VALUES(?,?,?,?)",
                      (name.strip(), dosage.strip(), time_of_day, int(days_mask)))

    def delete_med(self, mid):
        self.x("DELETE FROM medicines WHERE id=?", (mid,))

    def med_taken(self, mid, date_str):
        return self.one("SELECT 1 FROM med_logs WHERE med_id=? AND log_date=? AND status='taken'",
                        (mid, date_str)) is not None

    def med_mark_taken(self, mid, date_str):
        self.x("INSERT OR REPLACE INTO med_logs(med_id,log_date,status,ts) VALUES(?,?,?,?)",
               (mid, date_str, "taken", int(time.time())))
