"""Stats: usage analysis built from study_logs, the timetable and the insights engine.

Charts are plain GTK boxes (no cairo dependency): stacked bars use subject colours.
"""
import datetime as dt

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk, Pango  # noqa: E402

from . import insights_ml  # noqa: E402
from .common import (clear_children, colored_box, eyebrow, fmt_minutes, hbox, lbl,  # noqa: E402
                     make_dot, make_pbar, vbox)

RANGES = ((7, "7 days"), (30, "30 days"), (90, "90 days"))
CHART_H = 150
TAGS = {"circadian": "Focus window", "fatigue": "Session length", "drift": "Weekly pace",
        "markov": "Streak risk", "cold": "Getting started", "none": "Patterns"}


def _midnight(d):
    return dt.datetime.combine(d, dt.time()).timestamp()


class StatsView(Gtk.ScrolledWindow):
    def __init__(self, ctx):
        super().__init__()
        self.ctx, self.db = ctx, ctx.db
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.days = int(self.db.get_setting("stats.days", "7"))
        if self.days not in dict(RANGES):
            self.days = 7

        clamp = Adw.Clamp(maximum_size=940, tightening_threshold=760)
        page = vbox(14, margin_bottom=14)
        clamp.set_child(page)
        self.set_child(clamp)

        head = hbox(10)
        head.append(lbl("Usage stats", "title-lg", hexpand=True))
        first = None
        self.range_btns = {}
        for n, label in RANGES:
            b = Gtk.ToggleButton(label=label)
            b.add_css_class("mode-btn")
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._on_range, n)
            self.range_btns[n] = b
            head.append(b)
        page.append(head)
        self.body = vbox(14)
        page.append(self.body)

        self.range_btns[self.days].set_active(True)
        self._render()
        self.db.subscribe(lambda topic: self._render()
                          if topic in ("logs", "subjects", "template") else None)

    def _on_range(self, btn, n):
        if btn.get_active() and n != self.days:
            self.days = n
            self.db.set_setting("stats.days", n)
            self._render()

    # --------------------------------------------------------------- pieces
    def _card(self, title, *children):
        card = vbox(10, "glass")
        card.append(eyebrow(title))
        for c in children:
            card.append(c)
        return card

    def _tile(self, title, value, sub=""):
        t = vbox(2, "glass", hexpand=True)
        t.append(eyebrow(title))
        t.append(lbl(value, "value-md", "tnum"))
        t.append(lbl(sub, "caption", ellipsize=Pango.EllipsizeMode.END,
                     width_chars=6, max_width_chars=22))
        return t

    def _streak(self):
        today = dt.date.today()
        totals = self.db.day_totals(_midnight(today - dt.timedelta(days=400)),
                                    _midnight(today + dt.timedelta(days=1)))
        d = today if totals.get(today.isoformat(), 0) >= insights_ml.STUDY_DAY_SECONDS \
            else today - dt.timedelta(days=1)
        n = 0
        while totals.get(d.isoformat(), 0) >= insights_ml.STUDY_DAY_SECONDS:
            n += 1
            d -= dt.timedelta(days=1)
        return n

    # --------------------------------------------------------------- render
    def _render(self):
        clear_children(self.body)
        today = dt.date.today()
        first = today - dt.timedelta(days=self.days - 1)
        logs = self.db.logs_between(_midnight(first), _midnight(today + dt.timedelta(days=1)))

        if not logs:
            self.body.append(self._card(
                "Nothing logged yet",
                lbl(f"No study time in the last {self.days} days. Start the timer on the "
                    "Focus HUD (or press play on a subject) and your stats will appear here.",
                    "muted", wrap=True)))
            self._add_insights()
            return

        total = sum(r["duration_sec"] for r in logs)
        by_day = {}
        for r in logs:
            d = dt.datetime.fromtimestamp(r["start_ts"]).date()
            by_day[d] = by_day.get(d, 0) + r["duration_sec"]
        best_day = max(by_day.items(), key=lambda kv: kv[1])
        clean = sum(1 for r in logs if r["ended_by"] in ("stop", "complete"))
        longest = max(r["duration_sec"] for r in logs)

        tiles = hbox(10, homogeneous=True)
        tiles.append(self._tile("Total", fmt_minutes(total / 60),
                                f"{len(by_day)} active day{'s' if len(by_day) != 1 else ''}"))
        tiles.append(self._tile("Daily average", fmt_minutes(total / 60 / self.days),
                                f"best {best_day[0].strftime('%a %d %b')} · "
                                f"{fmt_minutes(best_day[1] / 60)}"))
        tiles.append(self._tile("Sessions", str(len(logs)),
                                f"avg {fmt_minutes(total / 60 / len(logs))} · "
                                f"longest {fmt_minutes(longest / 60)}"))
        streak = self._streak()
        tiles.append(self._tile("Streak", f"{streak} day{'s' if streak != 1 else ''}",
                                "10+ min counts as a study day"))
        tiles.append(self._tile("Clean sessions", f"{round(100 * clean / len(logs))}%",
                                "not paused or aborted early"))
        self.body.append(tiles)

        self.body.append(self._card("Study time per day", *self._daily_chart(logs, first, today)))
        self.body.append(self._card("By subject", *self._subject_rows(logs, total)))
        week = self._week_rows()
        if week:
            self.body.append(self._card("This week: plan vs actual", *week))
        self.body.append(self._card("When you study (by start hour)", *self._hour_chart(logs)))
        self._add_insights()

    # ---------------------------------------------------------- daily chart
    def _daily_chart(self, logs, first, today):
        step = 1 if self.days <= 30 else 7
        buckets = []                                   # (label, tooltip, {subject: [color, sec]})
        d = first
        while d <= today:
            end = min(today, d + dt.timedelta(days=step - 1))
            buckets.append([d, end, {}])
            d = end + dt.timedelta(days=1)
        for r in logs:
            day = dt.datetime.fromtimestamp(r["start_ts"]).date()
            for b in buckets:
                if b[0] <= day <= b[1]:
                    seg = b[2].setdefault(r["subject_name"], [r["subject_color"], 0])
                    seg[1] += r["duration_sec"]
                    break
        peak = max((sum(v[1] for v in b[2].values()) for b in buckets), default=0) or 1

        row = hbox(4, homogeneous=True)
        for i, (a, z, segs) in enumerate(buckets):
            col = vbox(4)
            area = vbox(1, valign=Gtk.Align.END, vexpand=True)
            area.set_size_request(-1, CHART_H)
            area.append(Gtk.Box(vexpand=True))              # pushes the bars to the baseline
            tot = sum(v[1] for v in segs.values())
            if tot == 0:
                stub = Gtk.Box()
                stub.add_css_class("bar-empty")
                area.append(stub)
            for name, (color, sec) in sorted(segs.items(), key=lambda kv: kv[1][1]):
                area.append(colored_box(color, -1, max(2, int(CHART_H * sec / peak))))
            col.append(area)
            if step == 1 and self.days <= 7:
                label = a.strftime("%a")
            elif step == 1:
                label = str(a.day) if (i % 5 == 0 or a == today) else ""
            else:
                label = a.strftime("%-d/%-m")
            col.append(lbl(label, "caption", xalign=0.5))
            when = a.strftime("%a %d %b") if a == z else f"{a.strftime('%d %b')} – {z.strftime('%d %b')}"
            detail = ", ".join(f"{n} {fmt_minutes(v[1] / 60)}" for n, v in segs.items())
            col.set_tooltip_text(f"{when}: {fmt_minutes(tot / 60)}" + (f"\n{detail}" if detail else ""))
            row.append(col)
        note = "weeks" if step == 7 else "days"
        return [row, lbl(f"Each bar is one {note[:-1]}; colours are your subjects. "
                         "Hover a bar for details.", "caption")]

    # ----------------------------------------------------- subject breakdown
    def _subject_rows(self, logs, total):
        agg = {}
        for r in logs:
            a = agg.setdefault(r["subject_name"], [r["subject_color"], 0, 0])
            a[1] += r["duration_sec"]
            a[2] += 1
        rows = []
        top = max(v[1] for v in agg.values()) or 1
        for name, (color, sec, n) in sorted(agg.items(), key=lambda kv: -kv[1][1]):
            r = hbox(12)
            r.append(make_dot(color, 10))
            r.append(lbl(name, ellipsize=Pango.EllipsizeMode.END, width_chars=14, max_width_chars=14))
            r.append(make_pbar(color, sec / top))
            r.append(lbl(f"{fmt_minutes(sec / 60)} · {round(100 * sec / total)}%", "caption", "tnum",
                         width_chars=14, xalign=1.0))
            rows.append(r)
        return rows

    def _week_rows(self):
        today = dt.date.today()
        w0 = _midnight(today - dt.timedelta(days=today.weekday()))
        done = {r["id"]: r["sec"] for r in
                self.db.seconds_by_subject_between(w0, _midnight(today + dt.timedelta(days=1)))}
        planned = self.db.template_minutes_by_subject()
        rows = []
        for s in self.db.timetable_subjects():
            plan = planned.get(s["id"], 0)
            if not plan:
                continue
            got = done.get(s["id"], 0) / 60
            r = hbox(12)
            r.append(make_dot(s["color"], 10))
            r.append(lbl(s["name"], ellipsize=Pango.EllipsizeMode.END, width_chars=14,
                         max_width_chars=14))
            r.append(make_pbar(s["color"], got / plan))
            r.append(lbl(f"{fmt_minutes(got)} / {fmt_minutes(plan)}", "caption", "tnum",
                         width_chars=14, xalign=1.0))
            rows.append(r)
        return rows

    # ------------------------------------------------------------ hour chart
    def _hour_chart(self, logs):
        mins = [0.0] * 24
        for r in logs:
            mins[dt.datetime.fromtimestamp(r["start_ts"]).hour] += r["duration_sec"] / 60
        peak = max(mins) or 1
        row = hbox(3, homogeneous=True)
        for h, m in enumerate(mins):
            col = vbox(4)
            area = vbox(0, valign=Gtk.Align.END, vexpand=True)
            area.set_size_request(-1, 90)
            area.append(Gtk.Box(vexpand=True))
            bar = Gtk.Box()
            if m > 0:
                bar.add_css_class("statbar")
                bar.set_size_request(-1, max(3, int(90 * m / peak)))
            else:
                bar.add_css_class("bar-empty")
            area.append(bar)
            col.append(area)
            col.append(lbl(f"{h:02d}" if h % 3 == 0 else "", "caption", "tnum", xalign=0.5))
            col.set_tooltip_text(f"{h:02d}:00 – {fmt_minutes(m)}")
            row.append(col)
        best = max(range(24), key=lambda h: mins[h])
        return [row, lbl(f"Most study starts around {best:02d}:00. Hours are local time.",
                         "caption")]

    # -------------------------------------------------------------- insights
    def _add_insights(self):
        try:
            items = insights_ml.analyze(self.db)["items"]
        except Exception:
            return
        box = vbox(10)
        for prio, tag, text in items:
            r = vbox(2)
            r.append(lbl(TAGS.get(tag, "Insight").upper(), "eyebrow"))
            r.append(lbl(text, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                         max_width_chars=90))
            box.append(r)
        card = self._card("Insights from your history", box)
        self.body.append(card)
