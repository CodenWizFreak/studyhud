"""StudyHUD entry point: application, main window, dock, focus mode, CLI helpers."""
import datetime as dt
import os
import shlex
import subprocess
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import __version__  # noqa: E402
from . import daily_gate, db as dbmod  # noqa: E402
from .common import APP_ID, Notifier, fmt_clock, hbox, lbl, vbox  # noqa: E402

HELP = f"""StudyHUD {__version__} - calm study timer, planner and habit companion

usage: studyhud [option]
  (no option)     start the app
  --selftest      run headless checks (database, gate logic, insights, themes)
  --reset-gate    forget today's daily unlock so the Daily Sync screen shows again
  --reset-data    delete ALL stored data (asks for confirmation)
  --db-path       print the database location
  --version       print the version
"""


# ======================================================== Do-Not-Disturb
class DndController:
    """Toggle GNOME notification banners while Focus Mode is on."""
    SCHEMA, KEY = "org.gnome.desktop.notifications", "show-banners"

    def __init__(self, db):
        self.db = db
        if self.db.get_setting("dnd.active", "0") == "1":      # crashed while in focus mode
            self._restore()

    def _gsettings(self, *args):
        try:
            r = subprocess.run(["gsettings", *args], capture_output=True, text=True, timeout=3)
            return r.stdout.strip() if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None

    def enable(self):
        if self.db.get_setting("dnd.active", "0") != "1":
            prev = self._gsettings("get", self.SCHEMA, self.KEY) or "true"
            self.db.set_setting("dnd.previous", prev)
            self.db.set_setting("dnd.active", "1")
        self._gsettings("set", self.SCHEMA, self.KEY, "false")

    def disable(self):
        if self.db.get_setting("dnd.active", "0") == "1":
            self._restore()

    def _restore(self):
        prev = self.db.get_setting("dnd.previous", "true")
        self._gsettings("set", self.SCHEMA, self.KEY, "true" if prev != "false" else "false")
        self.db.set_setting("dnd.active", "0")


# =========================================================== app context
class Context:
    """Small service locator handed to every view."""

    def __init__(self, app, db):
        self.app, self.db = app, db
        self.window = None
        self.theme = None
        self.health = None
        self.notifier = Notifier(self._on_notification_action)

    def toast(self, text):
        if self.window is not None:
            self.window.toasts.add_toast(Adw.Toast.new(text))

    def notify(self, tag, title, body="", actions=None, urgent=False):
        self.notifier.send(tag, title, body, actions, urgent)

    def _on_notification_action(self, tag, key):
        if key == "drank":
            self.health.drank_water()
        elif key.startswith("taken:"):
            self.health.mark_taken(int(key.split(":")[1]))
        elif key.startswith("snooze:"):
            self.health.snooze(int(key.split(":")[1]))
        elif key == "default" and self.window is not None:
            self.window.present()


# ============================================================ main window
VIEWS = (("hud", "Focus HUD", "alarm-symbolic"),
         ("subjects", "Subjects", "view-list-symbolic"),
         ("schedule", "Schedule", "document-open-recent-symbolic"),
         ("calendar", "Calendar & Tasks", "x-office-calendar-symbolic"),
         ("stats", "Stats", "view-continuous-symbolic"),
         ("health", "Health", "emblem-favorite-symbolic"),
         ("appearance", "Appearance", "color-select-symbolic"))


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app, ctx):
        super().__init__(application=app, title="StudyHUD", default_width=1120, default_height=720)
        self.set_size_request(780, 560)
        self.add_css_class("studyhud-window")
        self.ctx = ctx
        ctx.window = self
        self.focus_mode = False
        self.dnd = DndController(ctx.db)

        # Slim transparent header bar: drag area, double-click to maximise, and all
        # three window buttons (forced, so they show whatever the desktop layout is).
        self.header = Adw.HeaderBar()
        self.header.set_decoration_layout(":minimize,maximize,close")
        self.header.set_title_widget(Gtk.Label(label=""))
        self.toolbar = Adw.ToolbarView()
        self.toolbar.add_top_bar(self.header)
        self.toolbar.set_extend_content_to_top_edge(True)   # wallpaper shows behind it
        self.set_content(self.toolbar)
        self.toasts = Adw.ToastOverlay()
        self.toolbar.set_content(self.toasts)
        base = Gtk.Overlay()
        self.toasts.set_child(base)
        bg = Gtk.Box(hexpand=True, vexpand=True)
        bg.add_css_class("app-bg")
        base.set_child(bg)

        self.root_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                                    transition_duration=350, hexpand=True, vexpand=True)
        base.add_overlay(self.root_stack)

        # keys: Esc leaves focus mode, Space pauses/resumes while in it
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        self.connect("close-request", self._on_close)

        if daily_gate.is_unlocked_today(ctx.db):
            self._build_app()
            self.root_stack.set_visible_child_name("app")
        else:
            gate = daily_gate.DailyGateView(ctx, self._after_gate)
            self.root_stack.add_named(gate, "gate")
            self.root_stack.set_visible_child_name("gate")

    def _after_gate(self):
        self._build_app()
        self.root_stack.set_visible_child_name("app")

    # ----------------------------------------------------------- app page
    def _build_app(self):
        from .view_appearance import AppearanceView
        from .view_calendar_todos import CalendarTodosView
        from .view_health import HealthView
        from .view_hud import HudView
        from .view_schedule import ScheduleView
        from .view_stats import StatsView
        from .view_subjects import SubjectsView

        ctx = self.ctx
        overlay = Gtk.Overlay(hexpand=True, vexpand=True)
        row = hbox(0, hexpand=True, vexpand=True)
        overlay.set_child(row)

        # floating left dock (56 px)
        self.dock = vbox(6, "dock", valign=Gtk.Align.CENTER, halign=Gtk.Align.START)
        self.dock.set_size_request(56, -1)
        self.dock.set_margin_start(12)
        self.dock_btns, first = {}, None
        for name, title, icon in VIEWS:
            b = Gtk.ToggleButton()
            b.set_icon_name(icon)
            b.set_tooltip_text(title)
            b.add_css_class("dock-btn")
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._on_dock, name)
            self.dock_btns[name] = b
            self.dock.append(b)
        row.append(self.dock)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=280, hexpand=True, vexpand=True,
                               hhomogeneous=False, vhomogeneous=False)
        self.stack.set_margin_top(60)
        self.stack.set_margin_end(18)
        self.stack.set_margin_bottom(18)
        self.stack.set_margin_start(16)
        row.append(self.stack)

        from .view_health import HealthService
        ctx.health = HealthService(ctx)
        self.hud = HudView(ctx)
        self.stack.add_named(self.hud, "hud")
        self.stack.add_named(SubjectsView(ctx), "subjects")
        self.stack.add_named(ScheduleView(ctx), "schedule")
        self.stack.add_named(CalendarTodosView(ctx), "calendar")
        self.stack.add_named(StatsView(ctx), "stats")
        self.stack.add_named(HealthView(ctx), "health")
        self.stack.add_named(AppearanceView(ctx), "appearance")

        # top-right pill bar
        self.pills = hbox(8, valign=Gtk.Align.CENTER)
        self.water_pill = lbl("", "pill", "caption", "tnum")
        self.clock_pill = lbl("", "pill", "caption", "tnum")
        self.focus_btn = Gtk.ToggleButton()
        fb = hbox(6)
        fb.append(Gtk.Image.new_from_icon_name("view-fullscreen-symbolic"))
        fb.append(lbl("Focus", "caption"))
        self.focus_btn.set_child(fb)
        self.focus_btn.add_css_class("pill")
        self.focus_btn.add_css_class("pill-btn")
        self.focus_btn.set_tooltip_text("Focus Mode - hides everything but the timer "
                                        "(Space pauses, Esc exits)")
        self.focus_btn.connect("toggled", lambda b: self.set_focus_mode(b.get_active()))
        for w in (self.water_pill, self.clock_pill, self.focus_btn):
            self.pills.append(w)
        self.header.pack_end(self.pills)        # sits just left of the window buttons
        self.root_stack.add_named(overlay, "app")

        ctx.health.subscribe(self._update_pills)
        GLib.timeout_add_seconds(20, lambda: (self._update_pills(), True)[1])
        self._update_pills()
        self.dock_btns["hud"].set_active(True)

    def start_subject(self, sid):
        """Play button on the Subjects tab: jump to the HUD and start that subject."""
        self.dock_btns["hud"].set_active(True)
        self.hud.select_and_start(sid)

    def _on_dock(self, btn, name):
        if btn.get_active():
            self.stack.set_visible_child_name(name)

    def _update_pills(self):
        h = self.ctx.health
        self.water_pill.set_text(f"Water {fmt_clock(h.water_remaining)}"
                                 if h.water_enabled else "Water off")
        self.clock_pill.set_text(dt.datetime.now().strftime("%H:%M"))

    # ---------------------------------------------------------- focus mode
    def set_focus_mode(self, on):
        if on == self.focus_mode:
            return
        self.focus_mode = on
        if self.focus_btn.get_active() != on:
            self.focus_btn.set_active(on)
        if on:
            self.dock_btns["hud"].set_active(True)
            self.dnd.enable()
            self.toasts.add_toast(Adw.Toast.new("Focus Mode · Space pauses · Esc exits"))
        else:
            self.dnd.disable()
        self.dock.set_visible(not on)
        self.water_pill.set_visible(not on)
        self.clock_pill.set_visible(not on)
        if on:
            self.focus_btn.add_css_class("faded")
        else:
            self.focus_btn.remove_css_class("faded")
        self.hud.set_focus_mode(on)

    def _on_key(self, ctrl, keyval, keycode, state):
        if not self.focus_mode:
            return False
        if keyval == Gdk.KEY_Escape:
            self.set_focus_mode(False)
            return True
        if keyval == Gdk.KEY_space:
            self.hud.toggle_pause()
            return True
        return False

    def wipe_and_restart(self):
        """Erase all data, then relaunch a fresh copy of the app."""
        if getattr(self, "hud", None):
            self.hud.state = 0                 # discard any running session, do not log it
        self.dnd.disable()
        self.ctx.db.reset_all()
        cmd = (f"sleep 1; exec {shlex.quote(sys.executable)} "
               f"{shlex.quote(os.path.realpath(sys.argv[0]))}")
        try:
            subprocess.Popen(["sh", "-c", cmd], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
        self.get_application().quit()

    def _on_close(self, *_):
        if getattr(self, "hud", None):
            self.hud.shutdown()
        self.dnd.disable()
        return False


# ================================================================== app
class StudyApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.db = None
        self.ctx = None
        self.win = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        GLib.set_application_name("StudyHUD")
        Gtk.Window.set_default_icon_name("studyhud")
        self.db = dbmod.Database()
        self.ctx = Context(self, self.db)
        from .theme_engine import ThemeEngine
        self.ctx.theme = ThemeEngine(self.db)

    def do_activate(self):
        if self.win is None:
            self.win = MainWindow(self, self.ctx)
        self.win.present()

    def do_shutdown(self):
        if self.db is not None:
            self.db.close()
        Adw.Application.do_shutdown(self)


# ============================================================== selftest
def _selftest():
    import random
    import tempfile
    import time

    tmp = tempfile.mkdtemp(prefix="studyhud-selftest-")
    os.environ["STUDYHUD_DATA_DIR"] = tmp
    from . import insights_ml
    from .theme_engine import PRESETS, build_css, DEFAULTS

    failures = []

    def check(name, cond, detail=""):
        print(("  PASS  " if cond else "  FAIL  ") + name + (f"  [{detail}]" if detail else ""))
        if not cond:
            failures.append(name)

    print("StudyHUD self-test  (temp data dir:", tmp + ")")
    d = dbmod.Database()
    check("database created with schema", os.path.exists(d.path))
    check("install_year stored", d.meta_get("install_year") == str(dt.date.today().year))
    lo, hi = d.calendar_bounds()
    check("calendar bounded to 6 years", hi.year - lo.year == 5 and lo.month == lo.day == 1,
          f"{lo} .. {hi}")
    check("no subjects until the timetable creates them", len(d.timetable_subjects()) == 0)

    today = dbmod.today_str()
    check("gate: locked on a fresh database", not daily_gate.is_unlocked_today(d))
    daily_gate.mark_unlocked(d)
    d.close()
    d = dbmod.Database()
    check("gate: unlock survives app restart (offline reopen)", daily_gate.is_unlocked_today(d))
    check("gate: tomorrow would be locked again",
          not d.is_unlocked((dt.date.today() + dt.timedelta(days=1)).isoformat()))
    check("gate: fallback quote pool available", len(daily_gate.FALLBACK_QUOTES) >= 10)
    check("quotes are never stored in the database",
          not any("quote" in r["name"].lower() for r in d.q(
              "SELECT name FROM sqlite_master WHERE type='table'")))

    # cold start
    res = insights_ml.analyze(d)
    check("insights: cold start handled (0 sessions)", res["cold"], res["items"][0][2])

    # synthetic 70-day history with a clear rhythm
    rng = random.Random(7)
    a = d.add_subject("Linear Algebra", "#3fd9ff", 0)
    b = d.add_subject("Statistics", "#9b7bff", 0)
    for dow in range(5):
        d.add_block(dow, "19:00", "23:00", a, "Problem sets")
    d.add_block(5, "10:00", "11:00", b, "")
    names = [r["name"] for r in d.timetable_subjects()]
    check("timetable subjects feed HUD / Subjects tab", names == ["Linear Algebra", "Statistics"], str(names))
    blk = d.template_for_dow(5)[0]["id"]
    d.delete_block(blk)
    check("subject with no blocks/logs is dropped", d.subject_by_name("Statistics") is None)
    b = d.add_subject("Statistics", "#9b7bff", 0)
    d.add_block(5, "10:00", "11:00", b, "")
    now = time.time()
    for back in range(70, 0, -1):
        day = dt.date.today() - dt.timedelta(days=back)
        p = 0.9 if day.weekday() < 5 else 0.25
        if rng.random() > p:
            continue
        for hour, base, subj in ((20, 55, a), (15, 25, b)):
            if rng.random() < 0.8:
                mins = max(8, rng.gauss(base, 12))
                interrupted = rng.random() < 1 / (1 + 2.718 ** (-(mins - 45) / 6))
                ts = dt.datetime.combine(day, dt.time(hour, rng.randint(0, 40))).timestamp()
                dur = int(mins * 60 * (0.3 if subj == a and back < 21 else 1))   # subject A fades
                d.add_log(subj, ts, ts + dur, dur, "stopwatch", 0,
                          "pause" if interrupted else "stop")
    sessions = insights_ml.load_sessions(d)
    check("synthetic sessions loaded", len(sessions) > 40, f"{len(sessions)} sessions")
    c = insights_ml.circadian_windows(sessions)
    check("k-means: circadian peak found", c is not None,
          f"peak {insights_ml._window_text(c['peak']['center'])}" if c else "")
    check("k-means: peak is the evening cluster", c and 18 <= c["peak"]["center"] <= 23)
    t = insights_ml.fatigue_threshold(sessions)
    check("logistic: fatigue threshold plausible", t is not None and 15 <= t <= 90,
          f"{t:.0f} min" if t else "none")
    items = insights_ml.analyze(d)["items"]
    tags = {i[1] for i in items}
    check("EWMA/OLS: drift warning raised", "drift" in tags)
    check("insights: ranked list ready", len(items) >= 3, f"{len(items)} candidates")
    for pr, tag, text in items:
        print(f"          [{pr:>2}] {tag:<9} {text}")
    check("pick_insight returns one sentence", isinstance(insights_ml.pick_insight(d), str))

    # themes
    for key in PRESETS:
        s = dict(DEFAULTS, preset=key)
        css = build_css(s)
        check(f"theme css builds: {key}", "${" not in css and ".app-bg" in css)

    # real GTK parse test if a display exists
    if Gtk.init_check():
        from .theme_engine import ThemeEngine
        te = ThemeEngine(d)
        for key in PRESETS:
            te.apply_preset(key)
        check("GTK accepts all preset CSS", not te.parse_errors, "; ".join(te.parse_errors[:3]))
        te.apply_preset("obsidian")
        te.set(glass_opacity=60)
        check("live CSS reload < 5 ms (slider change)", te.last_ms < 5.0, f"{te.last_ms:.2f} ms")
    else:
        print("  SKIP  GTK CSS parse test (no display available)")

    # full data reset
    wp = os.path.join(dbmod.data_dir(), "wallpaper.png")
    open(wp, "wb").write(b"x")
    d.add_med("M", "1", "08:00"); d.add_todo("daily", today, "t"); d.water_add(today, 2)
    d.set_setting("theme.preset", "violet")
    d.reset_all()
    counts = [d.one(f"SELECT COUNT(*) c FROM {t}")["c"] for t in
              ("study_logs", "subjects", "weekly_template", "todos", "water_logs", "medicines", "settings")]
    check("reset: all user tables empty", counts == [0] * 7, str(counts))
    check("reset: wallpaper file removed", not os.path.exists(wp))
    check("reset: fresh install_year, today's unlock kept",
          d.meta_get("install_year") == str(dt.date.today().year) and d.is_unlocked(today))
    d.close()
    print("\nRESULT:", "ALL CHECKS PASSED" if not failures else f"{len(failures)} FAILED: {failures}")
    return 0 if not failures else 1


# ================================================================= main
def main(argv=None):
    argv = argv if argv is not None else sys.argv
    args = argv[1:]
    if args and args[0] in ("-h", "--help"):
        print(HELP)
        return 0
    if args and args[0] == "--version":
        print(__version__)
        return 0
    if args and args[0] == "--db-path":
        print(dbmod.db_path())
        return 0
    if args and args[0] == "--selftest":
        return _selftest()
    if args and args[0] == "--reset-data":
        if input(f"This permanently deletes ALL StudyHUD data in {dbmod.data_dir()}.\n"
                 "Type DELETE to continue: ").strip() != "DELETE":
            print("Cancelled.")
            return 1
        d = dbmod.Database()
        d.reset_all()
        d.close()
        print("All data deleted.")
        return 0
    if args and args[0] == "--reset-gate":
        d = dbmod.Database()
        d.x("DELETE FROM daily_unlocks WHERE unlocked_date=?", (dbmod.today_str(),))
        d.close()
        print("Today's unlock removed. The Daily Sync screen will show on next launch.")
        return 0
    return StudyApp().run([argv[0]])
