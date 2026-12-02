"""Subjects tab: every subject written in the weekly timetable, with its colour dot,
today's study time, this week's progress against the timetable, and a play button."""
import datetime as dt

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from .common import (DAY_ABBR, clear_children, eyebrow, fmt_minutes, hbox, lbl,  # noqa: E402
                     make_dot, vbox)


def _midnight(d):
    return dt.datetime.combine(d, dt.time()).timestamp()


class SubjectsView(Gtk.ScrolledWindow):
    def __init__(self, ctx):
        super().__init__()
        self.ctx, self.db = ctx, ctx.db
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        page = vbox(12, margin_start=4, margin_end=4)
        self.set_child(page)

        head = hbox(12)
        head.append(lbl("Subjects", "title-lg", hexpand=True))
        self.today_total = lbl("", "title-lg", "accent-text", "tnum")
        head.append(self.today_total)
        page.append(head)
        page.append(lbl("Subjects come from your weekly timetable. Add, rename or recolour "
                        "them in Schedule.", "muted"))
        self.hidden_note = lbl("", "caption", "muted", wrap=True)
        page.append(self.hidden_note)
        self.list = vbox(8)
        page.append(self.list)
        tip = Gtk.Button(label="Open timetable", halign=Gtk.Align.START)
        tip.add_css_class("ghost-btn")
        tip.connect("clicked", lambda *_: self.ctx.window.dock_btns["schedule"].set_active(True))
        page.append(tip)

        self._render()
        GLib.timeout_add_seconds(60, lambda: (self._render(), True)[1])
        self.db.subscribe(lambda topic: self._render()
                          if topic in ("subjects", "template", "logs") else None)

    def _render(self):
        clear_children(self.list)
        today = dt.date.today()
        day0 = _midnight(today)
        week0 = _midnight(today - dt.timedelta(days=today.weekday()))
        today_by = {r["id"]: r["sec"] for r in self.db.seconds_by_subject_between(day0, day0 + 86400)}
        week_by = {r["id"]: r["sec"] for r in self.db.seconds_by_subject_between(week0, day0 + 86400)}
        planned = self.db.template_minutes_by_subject()
        subjects = self.db.timetable_subjects()
        listed = self.db.timetable_seconds_between(day0, day0 + 86400)
        hidden = self.db.seconds_between(day0, day0 + 86400) - listed
        self.today_total.set_text(fmt_minutes(listed / 60))
        # time logged on subjects you later removed is kept for Stats/Calendar, but it is
        # not part of this list, so say so instead of silently adding it to the total
        self.hidden_note.set_visible(hidden > 0)
        self.hidden_note.set_text(f"{fmt_minutes(hidden / 60)} today was logged on subjects "
                                  "no longer in your timetable (still counted in Stats and "
                                  "Calendar).")

        if not subjects:
            self.list.append(lbl("No subjects yet. Add a block in Schedule → Weekly template "
                                 "and its subject will appear here.", "muted"))
        for s in subjects:
            row = hbox(14, "tl-block")
            row.set_margin_top(0)
            row.append(make_dot(s["color"], 14))

            info = vbox(3, hexpand=True)
            info.append(lbl(s["name"], "title-lg", ellipsize=Pango.EllipsizeMode.END))
            days = " ".join(DAY_ABBR[d] for d in self.db.subject_days(s["id"]))
            plan_min = planned.get(s["id"], 0)
            week_min = week_by.get(s["id"], 0) / 60
            info.append(lbl(f"{days}  ·  {fmt_minutes(plan_min)} planned per week",
                            "caption", "tnum"))
            bar = Gtk.ProgressBar()
            bar.add_css_class("slim")
            bar.set_fraction(min(1.0, week_min / plan_min) if plan_min else 0.0)
            bar.set_margin_top(4)
            info.append(bar)
            info.append(lbl(f"This week {fmt_minutes(week_min)} of {fmt_minutes(plan_min)}",
                            "caption", "tnum"))
            row.append(info)

            row.append(lbl(fmt_minutes(today_by.get(s["id"], 0) / 60) if today_by.get(s["id"]) else "0m",
                           "title-lg", "tnum", valign=Gtk.Align.CENTER))
            play = Gtk.Button.new_from_icon_name("media-playback-start-symbolic")
            play.add_css_class("play-btn")
            play.set_valign(Gtk.Align.CENTER)
            play.set_tooltip_text(f"Start studying {s['name']}")
            play.connect("clicked", lambda _b, sid=s["id"]: self.ctx.window.start_subject(sid))
            row.append(play)
            self.list.append(row)
