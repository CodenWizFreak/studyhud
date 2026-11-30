"""Focus HUD: stopwatch / Pomodoro timer, subject management, focus mode."""
import datetime as dt
import math
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from . import insights_ml  # noqa: E402
from .common import (eyebrow, fmt_clock, fmt_minutes, hbox, lbl, make_dot,  # noqa: E402
                     play_chime, set_dot_color, vbox)

IDLE, RUNNING, PAUSED = 0, 1, 2
MODES = (("stopwatch", "Stopwatch"), ("p25", "25 / 5"), ("p50", "50 / 10"), ("custom", "Custom"))
MIN_LOG_SECONDS = 5


# ===================================================================== HUD
class HudView(Gtk.Box):
    def __init__(self, ctx):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ctx, self.db = ctx, ctx.db
        self.set_hexpand(True)
        self.set_vexpand(True)

        self.state = IDLE
        self.mode = self.db.get_setting("hud.mode", "stopwatch")
        if self.mode not in dict(MODES):
            self.mode = "stopwatch"
        self.focus = False
        self.phase, self.cycle = "work", 1
        self.session_subject_id = None
        self._sw_prev = 0.0          # stopwatch: committed seconds of this session
        self._seg_mono = 0.0         # stopwatch: monotonic start of the running segment
        self._phase_total = 0        # pomodoro: length of the current phase (s)
        self._phase_prev = 0.0       # pomodoro: seconds already elapsed in this phase
        self._run_mono = 0.0         # pomodoro: monotonic start of the running stretch
        self._subjects = []
        self._loading = False
        self._insight_key = None
        self._insight_text = ""

        self._build()
        self._reload_subjects()
        self._set_mode(self.mode, initial=True)
        self._refresh_ticker(force=True)

        GLib.timeout_add(200, self._tick)
        GLib.timeout_add_seconds(30, self._ticker_tick)
        self.db.subscribe(self._on_data)

    # ------------------------------------------------------------- build
    def _build(self):
        center = vbox(16, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, vexpand=True)

        # subject picker
        self.subject_row = hbox(10, halign=Gtk.Align.CENTER)
        self.subject_dd = Gtk.DropDown.new(Gtk.StringList.new([]), None)
        self.subject_dd.set_size_request(220, -1)
        self.subject_dd.connect("notify::selected", self._on_subject_changed)
        for setter in (self.subject_dd.set_factory, self.subject_dd.set_list_factory):
            f = Gtk.SignalListItemFactory()
            f.connect("setup", self._factory_setup)
            f.connect("bind", self._factory_bind)
            setter(f)
        edit = Gtk.Button.new_from_icon_name("document-edit-symbolic")
        edit.add_css_class("flat")
        edit.set_tooltip_text("Edit subjects in the weekly timetable")
        edit.connect("clicked", lambda *_: self.ctx.window.dock_btns["schedule"].set_active(True))
        for w in (self.subject_dd, edit):
            self.subject_row.append(w)
        center.append(self.subject_row)
        self.empty_hint = lbl("Add your subjects in Schedule → Weekly template to start studying.",
                              "muted", xalign=0.5)
        center.append(self.empty_hint)

        # mode toggles
        self.mode_row = hbox(4, halign=Gtk.Align.CENTER)
        self.mode_btns, first = {}, None
        for key, label in MODES:
            b = Gtk.ToggleButton(label=label)
            b.add_css_class("mode-btn")
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._on_mode_toggled, key)
            self.mode_btns[key] = b
            self.mode_row.append(b)
        center.append(self.mode_row)

        # custom pomodoro lengths
        self.custom_row = hbox(8, halign=Gtk.Align.CENTER)
        self.custom_work = Gtk.SpinButton.new_with_range(1, 180, 1)
        self.custom_break = Gtk.SpinButton.new_with_range(1, 60, 1)
        self.custom_work.set_value(int(self.db.get_setting("hud.custom_work", "40")))
        self.custom_break.set_value(int(self.db.get_setting("hud.custom_break", "8")))
        for sp in (self.custom_work, self.custom_break):
            sp.connect("value-changed", self._on_custom_changed)
        for w in (self.custom_work, lbl("min focus", "muted"),
                  self.custom_break, lbl("min break", "muted")):
            self.custom_row.append(w)
        center.append(self.custom_row)

        # the clock
        self.phase_lbl = eyebrow("Stopwatch")
        self.phase_lbl.set_halign(Gtk.Align.CENTER)
        center.append(self.phase_lbl)
        self.timer_lbl = lbl("00:00", "timer-giant", xalign=0.5)
        center.append(self.timer_lbl)
        self.subject_lbl = lbl("", "subject-title", xalign=0.5)
        self.subject_lbl.set_visible(False)
        center.append(self.subject_lbl)
        self.progress = Gtk.ProgressBar()
        self.progress.add_css_class("slim")
        self.progress.set_size_request(440, -1)
        self.progress.set_halign(Gtk.Align.CENTER)
        center.append(self.progress)

        # controls
        self.controls = hbox(10, halign=Gtk.Align.CENTER)
        self.controls.set_margin_top(10)
        self.start_btn = Gtk.Button(label="Start")
        self.start_btn.add_css_class("accent-btn")
        self.start_btn.connect("clicked", lambda *_: self.toggle_pause())
        self.stop_btn = Gtk.Button(label="Stop")
        self.stop_btn.add_css_class("ghost-btn")
        self.stop_btn.connect("clicked", lambda *_: self.stop())
        self.skip_btn = Gtk.Button(label="Skip break")
        self.skip_btn.add_css_class("ghost-btn")
        self.skip_btn.connect("clicked", lambda *_: self._skip_break())
        for b in (self.start_btn, self.stop_btn, self.skip_btn):
            self.controls.append(b)
        center.append(self.controls)
        self.append(center)

        # bottom ticker: insight · next block · today
        self.ticker = hbox(18, "ticker")
        self.ticker.set_margin_start(14)
        self.ticker.set_margin_end(4)
        self.ticker.set_margin_bottom(4)
        self.insight_lbl = lbl("", "muted", wrap=True, hexpand=True, xalign=0.0)
        self.insight_lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.insight_lbl.set_width_chars(12)        # let the window shrink
        self.insight_lbl.set_max_width_chars(80)
        self.next_lbl = lbl("", "caption", "tnum", halign=Gtk.Align.END)
        self.today_lbl = lbl("", "caption", "tnum", halign=Gtk.Align.END)
        for w in (self.insight_lbl, self.next_lbl, self.today_lbl):
            self.ticker.append(w)
        self.append(self.ticker)

    # ----------------------------------------------------------- subjects
    def _reload_subjects(self):
        self._loading = True
        self._subjects = list(self.db.timetable_subjects())
        self.empty_hint.set_visible(not self._subjects and not self.focus)
        names = [s["name"] for s in self._subjects]
        self.subject_dd.set_model(Gtk.StringList.new(names))
        last = int(self.db.get_setting("hud.subject", "0") or 0)
        idx = next((i for i, s in enumerate(self._subjects) if s["id"] == last), 0)
        if self._subjects:
            self.subject_dd.set_selected(idx)
        self._loading = False
        self._update_subject_widgets()
        self._sync_controls()

    # coloured dot beside each subject name (dropdown button and popup list)
    def _factory_setup(self, factory, item):
        row = hbox(8)
        row.append(make_dot("#888888", 10))
        row.append(lbl(""))
        item.set_child(row)

    def _factory_bind(self, factory, item):
        row = item.get_child()
        pos = item.get_position()
        if 0 <= pos < len(self._subjects):
            subj = self._subjects[pos]
            set_dot_color(row.get_first_child(), subj["color"])
            row.get_last_child().set_text(subj["name"])

    def select_and_start(self, sid):
        if self.state != IDLE:
            self.ctx.toast("Stop the current session before switching subject")
            return
        idx = next((i for i, s in enumerate(self._subjects) if s["id"] == sid), None)
        if idx is None:
            return
        self.subject_dd.set_selected(idx)
        self.start()

    def current_subject(self):
        i = self.subject_dd.get_selected()
        if 0 <= i < len(self._subjects):
            return self._subjects[i]
        return None

    def _on_subject_changed(self, *_):
        if self._loading:
            return
        s = self.current_subject()
        if s:
            self.db.set_setting("hud.subject", s["id"])
        self._update_subject_widgets()

    def _update_subject_widgets(self):
        self._update_labels()

    # -------------------------------------------------------------- modes
    def _on_mode_toggled(self, btn, key):
        if btn.get_active():
            self._set_mode(key)

    def _set_mode(self, key, initial=False):
        self.mode = key
        self.db.set_setting("hud.mode", key)
        self.mode_btns[key].set_active(True)
        self.custom_row.set_visible(key == "custom" and not self.focus)
        if self.state == IDLE:
            self._reset_display()
        self._sync_controls()

    def _on_custom_changed(self, *_):
        self.db.set_setting("hud.custom_work", self.custom_work.get_value_as_int())
        self.db.set_setting("hud.custom_break", self.custom_break.get_value_as_int())
        if self.state == IDLE:
            self._reset_display()

    def is_pomodoro(self):
        return self.mode != "stopwatch"

    def _lengths(self):
        """(work_seconds, break_seconds) for the active pomodoro mode."""
        if self.mode == "p25":
            return 25 * 60, 5 * 60
        if self.mode == "p50":
            return 50 * 60, 10 * 60
        return (self.custom_work.get_value_as_int() * 60,
                self.custom_break.get_value_as_int() * 60)

    # -------------------------------------------------------- timer logic
    def toggle_pause(self):
        if self.state == RUNNING:
            self.pause()
        else:
            self.start()

    def start(self):
        subj = self.current_subject()
        if not subj:
            self.ctx.toast("Add a subject first")
            return
        mono = time.monotonic()
        if self.state == IDLE:
            self.session_subject_id = subj["id"]
            self._sw_prev = 0.0
            self.phase, self.cycle = "work", 1
            if self.is_pomodoro():
                self._phase_total, self._phase_prev = self._lengths()[0], 0.0
        if self.is_pomodoro():
            self._run_mono = mono
        else:
            self._seg_mono = mono
        self.state = RUNNING
        self._sync_controls()
        self._tick()

    def pause(self):
        if self.state != RUNNING:
            return
        mono = time.monotonic()
        if self.is_pomodoro():
            self._phase_prev += mono - self._run_mono
        else:
            dur = int(mono - self._seg_mono)
            self._commit(dur, "pause")
            self._sw_prev += mono - self._seg_mono
        self.state = PAUSED
        self._sync_controls()
        self._tick()

    def stop(self):
        if self.state == IDLE:
            return
        mono = time.monotonic()
        if self.is_pomodoro():
            elapsed = self._phase_prev + (mono - self._run_mono if self.state == RUNNING else 0)
            if self.phase == "work" and elapsed >= 60:
                self._commit(int(elapsed), "abort")
        elif self.state == RUNNING:
            self._commit(int(mono - self._seg_mono), "stop")
        self.state = IDLE
        self.phase, self.cycle = "work", 1
        self._sw_prev = 0.0
        self.ctx.window.set_title("StudyHUD")
        self._reset_display()
        self._sync_controls()

    def shutdown(self):
        """Commit whatever is in flight when the app closes."""
        if self.state != IDLE:
            self.stop()

    def _skip_break(self):
        if self.is_pomodoro() and self.phase == "break" and self.state != IDLE:
            self.phase, self.cycle = "work", self.cycle + 1
            self._phase_total, self._phase_prev = self._lengths()[0], 0.0
            self._run_mono = time.monotonic()
            self._update_labels()
            self._sync_controls()

    def _commit(self, dur, ended_by):
        if dur < MIN_LOG_SECONDS or self.session_subject_id is None:
            return
        end = int(time.time())
        planned = self._lengths()[0] if self.is_pomodoro() else 0
        self.db.add_log(self.session_subject_id, end - dur, end, dur,
                        "pomodoro" if self.is_pomodoro() else "stopwatch", planned, ended_by)
        self.db.notify("logs")

    def _phase_done(self):
        subj = self.db.subject(self.session_subject_id)
        sname = subj["name"] if subj else "your subject"
        if self.phase == "work":
            self._commit(int(self._phase_total), "complete")
            brk = self._lengths()[1]
            self.phase, self._phase_total = "break", brk
            self.ctx.notify("pomodoro", "Focus interval complete",
                            f"Nice work on {sname}. Take a {brk // 60} minute break.")
        else:
            self.phase, self.cycle = "work", self.cycle + 1
            self._phase_total = self._lengths()[0]
            self.ctx.notify("pomodoro", "Break over", f"Back to {sname} - cycle {self.cycle}.")
        play_chime()
        self._phase_prev = 0.0
        self._run_mono = time.monotonic()
        self._sync_controls()

    def _tick(self):
        if self.state == RUNNING:
            mono = time.monotonic()
            if self.is_pomodoro():
                elapsed = self._phase_prev + (mono - self._run_mono)
                if elapsed >= self._phase_total:
                    self._phase_done()
                    elapsed = 0.0
                remaining = self._phase_total - elapsed
                text = fmt_clock(math.ceil(remaining))
                self.progress.set_fraction(min(1.0, elapsed / max(1, self._phase_total)))
            else:
                total = self._sw_prev + (mono - self._seg_mono)
                text = fmt_clock(total)
                self.progress.set_fraction((total % 3600) / 3600.0)
            self.timer_lbl.set_text(text)
            self._update_labels()
            self.ctx.window.set_title(f"{text} · StudyHUD")
        elif self.state == PAUSED:
            self.timer_lbl.set_text(self._paused_text())
        return True

    def _paused_text(self):
        if self.is_pomodoro():
            return fmt_clock(math.ceil(self._phase_total - self._phase_prev))
        return fmt_clock(self._sw_prev)

    def _reset_display(self):
        if self.is_pomodoro():
            self.timer_lbl.set_text(fmt_clock(self._lengths()[0]))
        else:
            self.timer_lbl.set_text("00:00")
        self.progress.set_fraction(0.0)
        self._update_labels()

    def _update_labels(self):
        s = self.current_subject()
        sname = s["name"] if s else ""
        if self.state != IDLE and self.session_subject_id is not None:
            run = self.db.subject(self.session_subject_id)
            sname = run["name"] if run else sname
        if self.is_pomodoro():
            if self.state == IDLE:
                tag = "Pomodoro"
            else:
                tag = ("Focus" if self.phase == "work" else "Break") + f" · cycle {self.cycle}"
        else:
            tag = "Stopwatch"
        if self.state == PAUSED:
            tag += " · paused"
        self.phase_lbl.set_text(tag.upper())
        brk = self.is_pomodoro() and self.phase == "break" and self.state != IDLE
        self.subject_lbl.set_text(("Break · " if brk else "") + sname)

    def _sync_controls(self):
        idle = self.state == IDLE
        self.start_btn.set_label({IDLE: "Start", RUNNING: "Pause", PAUSED: "Resume"}[self.state])
        self.start_btn.set_sensitive(self.current_subject() is not None)
        self.stop_btn.set_visible(not idle)
        self.skip_btn.set_visible(self.is_pomodoro() and self.phase == "break" and not idle)
        self.subject_dd.set_sensitive(idle)
        for b in self.mode_btns.values():
            b.set_sensitive(idle)
        self.custom_work.set_sensitive(idle)
        self.custom_break.set_sensitive(idle)
        self._update_labels()

    # --------------------------------------------------------- focus mode
    def set_focus_mode(self, on):
        self.focus = on
        self.subject_row.set_visible(not on)
        self.empty_hint.set_visible(not on and not self._subjects)
        self.mode_row.set_visible(not on)
        self.custom_row.set_visible(not on and self.mode == "custom")
        self.phase_lbl.set_visible(not on)
        self.controls.set_visible(not on)
        self.ticker.set_visible(not on)
        self.subject_lbl.set_visible(on)
        self._update_labels()

    # ------------------------------------------------------------- ticker
    def _on_data(self, topic):
        if topic in ("subjects", "template"):
            self._reload_subjects()
        if topic in ("logs", "template", "subjects"):
            self._refresh_ticker(force=True)

    def _ticker_tick(self):
        self._refresh_ticker()
        return True

    def _refresh_ticker(self, force=False):
        now = dt.datetime.now()
        key = (int(time.time() // insights_ml.ROTATE_SECONDS), self.db.data_version)
        if force or key != self._insight_key:
            self._insight_key = key
            self.insight_lbl.set_text(insights_ml.pick_insight(self.db))
        # next scheduled block
        nowm = now.hour * 60 + now.minute
        text = "No blocks planned today"
        for b in self.db.template_for_dow(now.weekday()):
            sh, sm = map(int, b["start_time"].split(":"))
            eh, em = map(int, b["end_time"].split(":"))
            s, e = sh * 60 + sm, eh * 60 + em
            name = b["subject_name"] or "Study"
            if s <= nowm < e:
                text = f"Now · {name} · {e - nowm} min left"
                break
            if nowm < s:
                text = f"Next · {b['start_time']} {name} · in {fmt_minutes(s - nowm)}"
                break
        else:
            if self.db.template_for_dow(now.weekday()):
                text = "Today's blocks are done"
        self.next_lbl.set_text(text)
        start = dt.datetime.combine(now.date(), dt.time()).timestamp()
        secs = self.db.seconds_between(start, start + 86400)
        self.today_lbl.set_text(f"Today · {fmt_minutes(secs / 60)}")
