"""Calendar & Tasks: a 6-year locked month grid + separate daily / monthly to-do lists."""
import calendar
import datetime as dt

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from .common import (DAY_ABBR, clear_children, eyebrow, fmt_minutes, hbox, lbl,  # noqa: E402
                     make_dot, vbox)


def _midnight(d):
    return dt.datetime.combine(d, dt.time()).timestamp()


# ============================================================== todo panel
class TodoPanel(Gtk.Box):
    def __init__(self, ctx, scope, title, extra_button=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("glass")
        self.ctx, self.db, self.scope = ctx, ctx.db, scope
        self.period = ""
        self.set_hexpand(True)
        self.set_vexpand(True)

        self.append(eyebrow(title))
        self.heading = lbl("", "title-lg")
        self.append(self.heading)

        self.entry = Gtk.Entry(placeholder_text="Add a task and press Enter")
        self.entry.connect("activate", self._add)
        self.append(self.entry)

        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.listbox.add_css_class("todo-list")
        scroller.set_child(self.listbox)
        self.append(scroller)
        self.counter = lbl("", "caption")
        self.append(self.counter)
        self.extra = extra_button
        if extra_button is not None:
            self.append(extra_button)

    def set_period(self, period, heading):
        self.period = period
        self.heading.set_text(heading)
        self.refresh()

    def refresh(self):
        clear_children(self.listbox)
        items = self.db.todos(self.scope, self.period) if self.period else []
        done = 0
        for t in items:
            done += t["done"]
            row = hbox(8)
            row.set_margin_top(2)
            row.set_margin_bottom(2)
            check = Gtk.CheckButton()
            check.set_active(bool(t["done"]))
            check.connect("toggled", lambda c, tid=t["id"]: self._toggle(tid, c.get_active()))
            text = lbl(t["text"], hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
            if t["done"]:
                text.add_css_class("done")
            rm = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            rm.add_css_class("flat")
            rm.connect("clicked", lambda _b, tid=t["id"]: self._remove(tid))
            for w in (check, text, rm):
                row.append(w)
            self.listbox.append(row)
        self.counter.set_text(f"{done} of {len(items)} done" if items else "Nothing here yet")
        if self.extra is not None:
            unfinished = any(not t["done"] for t in items)
            self.extra.set_sensitive(unfinished and self.period != dt.date.today().isoformat())

    def _add(self, entry):
        text = entry.get_text().strip()
        if text and self.period:
            self.db.add_todo(self.scope, self.period, text)
            entry.set_text("")
            self.refresh()

    def _toggle(self, tid, active):
        self.db.set_todo_done(tid, active)
        self.refresh()

    def _remove(self, tid):
        self.db.delete_todo(tid)
        self.refresh()


# ========================================================== reminder panel
class ReminderPanel(Gtk.Box):
    """Reminders for the selected day. Each one chimes once, the first time the
    app is open on that day."""

    def __init__(self, ctx):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("glass")
        self.ctx, self.db = ctx, ctx.db
        self.day = None
        self.append(eyebrow("Reminders"))
        self.entry = Gtk.Entry(placeholder_text="Remind me on this day (e.g. Physics test) - Enter")
        self.entry.connect("activate", self._add)
        self.append(self.entry)
        self.listbox = vbox(2)
        self.append(self.listbox)
        self.hint = lbl("You will hear a chime and see this when you open StudyHUD that day.",
                        "caption")
        self.append(self.hint)

    def set_day(self, d):
        self.day = d
        self.refresh()

    def refresh(self):
        clear_children(self.listbox)
        rows = self.db.reminders(self.day.isoformat()) if self.day else []
        for r in rows:
            row = hbox(8)
            row.append(Gtk.Image.new_from_icon_name("alarm-symbolic"))
            text = lbl(r["text"], hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
            row.append(text)
            if r["shown"]:
                row.append(lbl("reminded", "caption", "muted"))
            rm = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            rm.add_css_class("flat")
            rm.connect("clicked", lambda _b, rid=r["id"]: self._remove(rid))
            row.append(rm)
            self.listbox.append(row)
        self.hint.set_visible(not rows)

    def _add(self, entry):
        text = entry.get_text().strip()
        if text and self.day:
            self.db.add_reminder(self.day.isoformat(), text)
            entry.set_text("")
            self.refresh()
            self.db.notify("reminders")

    def _remove(self, rid):
        self.db.delete_reminder(rid)
        self.refresh()
        self.db.notify("reminders")


# ============================================================ main view
class CalendarTodosView(Gtk.Box):
    def __init__(self, ctx):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        self.ctx, self.db = ctx, ctx.db
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.min_day, self.max_day = self.db.calendar_bounds()
        today = dt.date.today()
        self.selected = min(max(today, self.min_day), self.max_day)
        self.view_y, self.view_m = self.selected.year, self.selected.month
        self._build()
        self._render_month()
        self._select(self.selected)
        GLib.timeout_add_seconds(60, self._midnight_check)
        self.db.subscribe(self._on_data)

    # ------------------------------------------------------------ build
    def _build(self):
        left = vbox(10, "glass")
        left.set_size_request(380, -1)
        left.append(eyebrow(f"Calendar · {self.min_day.year}–{self.max_day.year}"))

        nav = hbox(6)
        self.prev_btn = Gtk.Button.new_from_icon_name("go-previous-symbolic")
        self.next_btn = Gtk.Button.new_from_icon_name("go-next-symbolic")
        for b in (self.prev_btn, self.next_btn):
            b.add_css_class("flat")
        self.prev_btn.connect("clicked", lambda *_: self._shift(-1))
        self.next_btn.connect("clicked", lambda *_: self._shift(1))
        self.month_lbl = lbl("", "title-lg", hexpand=True, xalign=0.5)
        today_btn = Gtk.Button(label="Today")
        today_btn.add_css_class("ghost-btn")
        today_btn.connect("clicked", lambda *_: self._goto(dt.date.today()))
        for w in (self.prev_btn, self.month_lbl, self.next_btn, today_btn):
            nav.append(w)
        left.append(nav)

        self.grid = Gtk.Grid(column_homogeneous=True, row_spacing=2, column_spacing=2)
        left.append(self.grid)
        left.append(lbl("A dot marks days with logged study time; a bell marks days with reminders.",
                        "caption", wrap=True))
        self.append(left)

        right = vbox(14, hexpand=True)
        summary = vbox(8, "glass")
        summary.append(eyebrow("Selected day"))
        head = hbox(12)
        self.day_lbl = lbl("", "title-lg", hexpand=True)
        self.total_lbl = lbl("", "title-lg", "accent-text", "tnum")
        head.append(self.day_lbl)
        head.append(self.total_lbl)
        summary.append(head)
        self.breakdown = hbox(16)
        summary.append(self.breakdown)
        right.append(summary)

        self.reminders = ReminderPanel(self.ctx)
        right.append(self.reminders)

        lists = hbox(14, homogeneous=True, vexpand=True)
        move = Gtk.Button(label="Move unfinished to today", halign=Gtk.Align.START)
        move.add_css_class("ghost-btn")
        move.connect("clicked", self._move_unfinished)
        self.daily = TodoPanel(self.ctx, "daily", "Daily to-do", move)
        self.monthly = TodoPanel(self.ctx, "monthly", "Monthly to-do")
        lists.append(self.daily)
        lists.append(self.monthly)
        right.append(lists)
        self.append(right)

    # --------------------------------------------------------- calendar
    def _render_month(self):
        y, m = self.view_y, self.view_m
        self.month_lbl.set_text(dt.date(y, m, 1).strftime("%B %Y"))
        first_ok = (y, m) > (self.min_day.year, self.min_day.month)
        last_ok = (y, m) < (self.max_day.year, self.max_day.month)
        self.prev_btn.set_sensitive(first_ok)
        self.next_btn.set_sensitive(last_ok)

        clear_children(self.grid)
        for c, name in enumerate(DAY_ABBR):
            self.grid.attach(lbl(name[:2].upper(), "eyebrow", xalign=0.5), c, 0, 1, 1)

        start = _midnight(dt.date(y, m, 1))
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        totals = self.db.day_totals(start, _midnight(dt.date(ny, nm, 1)))
        remind_days = self.db.reminder_days(dt.date(y, m, 1).isoformat(),
                                            dt.date(ny, nm, 1).isoformat())
        today = dt.date.today()
        for r, week in enumerate(calendar.Calendar(0).monthdayscalendar(y, m), start=1):
            for c, day in enumerate(week):
                if day == 0:
                    continue
                d = dt.date(y, m, day)
                content = vbox(2, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
                content.append(lbl(str(day), "tnum", xalign=0.5))
                dot = Gtk.Box(halign=Gtk.Align.CENTER)
                dot.add_css_class("cal-dot")
                dot.set_opacity(1.0 if totals.get(d.isoformat(), 0) > 0 else 0.0)
                if d.isoformat() in remind_days:
                    bell = Gtk.Image.new_from_icon_name("alarm-symbolic")
                    bell.set_pixel_size(10)
                    content.append(bell)
                content.append(dot)
                btn = Gtk.Button()
                btn.set_child(content)
                btn.add_css_class("cal-day")
                if d == today:
                    btn.add_css_class("today")
                if d == self.selected:
                    btn.add_css_class("selected")
                if not (self.min_day <= d <= self.max_day):
                    btn.add_css_class("disabled")
                    btn.set_sensitive(False)
                btn.connect("clicked", lambda _b, d=d: self._select(d))
                self.grid.attach(btn, c, r, 1, 1)

    def _shift(self, delta):
        y, m = self.view_y, self.view_m + delta
        if m == 0:
            y, m = y - 1, 12
        elif m == 13:
            y, m = y + 1, 1
        first = dt.date(y, m, 1)
        last = dt.date(y, m, calendar.monthrange(y, m)[1])
        if last < self.min_day or first > self.max_day:
            return                                      # locked outside the 6-year window
        self._goto(dt.date.today() if (y, m) == (dt.date.today().year, dt.date.today().month)
                   else max(first, self.min_day))

    def _goto(self, d):
        d = min(max(d, self.min_day), self.max_day)
        self.view_y, self.view_m = d.year, d.month
        self._select(d)

    def _select(self, d):
        self.selected = d
        self.view_y, self.view_m = d.year, d.month
        self._render_month()
        self.day_lbl.set_text(d.strftime("%A, %d %B %Y"))
        start = _midnight(d)
        secs = self.db.seconds_between(start, start + 86400)
        self.total_lbl.set_text(fmt_minutes(secs / 60) if secs else "—")
        clear_children(self.breakdown)
        rows = self.db.seconds_by_subject_between(start, start + 86400)
        if not rows:
            self.breakdown.append(lbl("No study logged on this day.", "muted"))
        for r in rows:
            item = hbox(6)
            item.append(make_dot(r["color"], 8))
            item.append(lbl(f"{r['name']} · {fmt_minutes(r['sec'] / 60)}", "caption", "tnum"))
            self.breakdown.append(item)
        self.reminders.set_day(d)
        self.daily.set_period(d.isoformat(), "Tasks for " + d.strftime("%d %b"))
        self.monthly.set_period(d.strftime("%Y-%m"), d.strftime("%B %Y"))

    def _move_unfinished(self, *_):
        today = dt.date.today()
        if self.selected != today:
            self.db.move_unfinished(self.selected.isoformat(), today.isoformat())
            self.ctx.toast("Moved unfinished tasks to today")
            self.daily.refresh()

    def _midnight_check(self):
        self._render_month()
        return True

    def _on_data(self, topic):
        if topic == "logs":
            self._select(self.selected)
        elif topic == "reminders":
            self._render_month()
