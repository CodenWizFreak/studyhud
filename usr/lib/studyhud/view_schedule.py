"""Schedule: recurring weekly planner (left) + live "Today" timeline (right)."""
import datetime as dt
import math
import sqlite3

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from .common import (DAY_ABBR, DAYS, PALETTE, TimeEntry, clear_children, eyebrow,  # noqa: E402
                     fmt_minutes, hbox, hex_to_rgba, hhmm_to_min, lbl, make_dot,
                     rgba_to_hex, vbox)


def _epoch(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return dt.datetime.combine(day, dt.time(h, m)).timestamp()


class ScheduleView(Gtk.Box):
    def __init__(self, ctx):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        self.ctx, self.db = ctx, ctx.db
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.sel_dow = dt.date.today().weekday()
        self._subs = []
        self._select_id = None
        self._syncing = False
        self._editing = None            # id of the block whose time is being edited
        self._build_planner()
        self._build_timeline()
        self._reload_subjects()
        self._rebuild_blocks()
        self._rebuild_timeline()
        GLib.timeout_add_seconds(30, self._tick)
        self.db.subscribe(self._on_data)

    # ---------------------------------------------------------- planner
    def _build_planner(self):
        panel = vbox(12, "glass")
        panel.set_size_request(410, -1)
        panel.append(eyebrow("Weekly template · repeats every week"))

        days = hbox(0, "linked")
        self.day_btns, first = [], None
        for i, name in enumerate(DAY_ABBR):
            b = Gtk.ToggleButton(label=name)
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._on_day, i)
            self.day_btns.append(b)
            days.append(b)
        panel.append(days)
        self.day_title = lbl("", "title-lg")
        panel.append(self.day_title)

        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.blocks_box = vbox(8)
        scroller.set_child(self.blocks_box)
        panel.append(scroller)

        panel.append(eyebrow("Add a block"))
        times = hbox(8)
        self.start_e, self.end_e = TimeEntry(9, 0), TimeEntry(10, 0)
        for w in (self.start_e, lbl("to", "muted"), self.end_e):
            times.append(w)
        panel.append(times)
        pick = hbox(8)
        self.subject_dd = Gtk.DropDown.new(Gtk.StringList.new([]), None)
        self.subject_dd.set_hexpand(True)
        self.subject_dd.connect("notify::selected", self._on_pick)
        self.color_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.color_btn.set_tooltip_text("Subject colour (shown everywhere)")
        self.color_btn.connect("notify::rgba", self._on_color)
        pick.append(self.subject_dd)
        pick.append(self.color_btn)
        panel.append(pick)
        self.new_entry = Gtk.Entry(placeholder_text="New subject name")
        self.new_entry.connect("activate", lambda *_: self._add_block())
        panel.append(self.new_entry)
        self.topic = Gtk.Entry(placeholder_text="Topic (optional)")
        self.topic.connect("activate", lambda *_: self._add_block())
        panel.append(self.topic)
        add_row = hbox(10)
        add = Gtk.Button(label="Add block")
        add.add_css_class("accent-btn")
        add.connect("clicked", lambda *_: self._add_block())
        self.msg = lbl("", "caption", hexpand=True)
        add_row.append(add)
        add_row.append(self.msg)
        panel.append(add_row)
        self.append(panel)
        self.day_btns[self.sel_dow].set_active(True)

    def _on_day(self, btn, idx):
        if btn.get_active():
            self.sel_dow = idx
            self.msg.set_text("")
            self._rebuild_blocks()

    def _reload_subjects(self):
        keep = self._select_id
        if keep is None:
            i = self.subject_dd.get_selected()
            if 0 <= i < len(self._subs):
                keep = self._subs[i]["id"]
        self._select_id = None
        self._syncing = True
        # only subjects that still have a block somewhere in the week; a subject whose
        # last block was deleted leaves the list at once (typing its name again re-links it)
        self._subs = list(self.db.timetable_subjects())
        names = [s["name"] for s in self._subs] + ["+ New subject…"]
        self.subject_dd.set_model(Gtk.StringList.new(names))
        idx = next((i for i, s in enumerate(self._subs) if s["id"] == keep),
                   0 if self._subs else len(self._subs))
        self.subject_dd.set_selected(idx)
        self._syncing = False
        self._on_pick()

    def _is_new(self):
        return self.subject_dd.get_selected() >= len(self._subs)

    def _on_pick(self, *_):
        if self._syncing:
            return
        new = self._is_new()
        self.new_entry.set_visible(new)
        self._syncing = True
        if new:
            self.color_btn.set_rgba(hex_to_rgba(PALETTE[len(self._subs) % len(PALETTE)]))
        else:
            self.color_btn.set_rgba(hex_to_rgba(self._subs[self.subject_dd.get_selected()]["color"]))
        self._syncing = False

    def _on_color(self, *_):
        if self._syncing or self._is_new():
            return                      # a new subject takes the colour when it is added
        sid = self._subs[self.subject_dd.get_selected()]["id"]
        self.db.update_subject(sid, color=rgba_to_hex(self.color_btn.get_rgba()))
        self._select_id = sid
        self.db.notify("subjects")

    def _rebuild_blocks(self):
        self.day_title.set_text(DAYS[self.sel_dow])
        clear_children(self.blocks_box)
        blocks = self.db.template_for_dow(self.sel_dow)
        if not blocks:
            self.blocks_box.append(lbl("Nothing planned. Add a block below.", "muted"))
        if self._editing is not None and not any(b["id"] == self._editing for b in blocks):
            self._editing = None
        for b in blocks:
            if b["id"] == self._editing:
                self.blocks_box.append(self._edit_row(b))
                continue
            row = hbox(10, "tl-block")
            row.append(make_dot(b["subject_color"] or "#888888", 10))
            info = vbox(2, hexpand=True)
            info.append(lbl(f"{b['start_time']}–{b['end_time']}", "tnum"))
            subtitle = b["subject_name"] or "(deleted subject)"
            if b["topic"]:
                subtitle += f" → {b['topic']}"
            info.append(lbl(subtitle, "muted", ellipsize=Pango.EllipsizeMode.END))
            row.append(info)
            ed = Gtk.Button.new_from_icon_name("document-edit-symbolic")
            ed.add_css_class("flat")
            ed.set_valign(Gtk.Align.CENTER)
            ed.set_tooltip_text("Edit time")
            ed.connect("clicked", lambda _b, bid=b["id"]: self._start_edit(bid))
            row.append(ed)
            rm = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            rm.add_css_class("flat")
            rm.set_valign(Gtk.Align.CENTER)
            rm.connect("clicked", lambda _b, bid=b["id"]: self._remove(bid))
            row.append(rm)
            self.blocks_box.append(row)

    def _edit_row(self, b):
        row = vbox(8, "tl-block")
        head = hbox(8)
        head.append(make_dot(b["subject_color"] or "#888888", 10))
        head.append(lbl(b["subject_name"] or "(deleted subject)", "muted", hexpand=True,
                        ellipsize=Pango.EllipsizeMode.END))
        row.append(head)
        times = hbox(8)
        self._edit_s, self._edit_e = TimeEntry(0, 0), TimeEntry(0, 0)
        self._edit_s.set_hhmm(b["start_time"])
        self._edit_e.set_hhmm(b["end_time"])
        times.append(self._edit_s)
        times.append(lbl("to", "muted"))
        times.append(self._edit_e)
        row.append(times)
        btns = hbox(8)
        save = Gtk.Button(label="Save")
        save.add_css_class("accent-btn")
        save.connect("clicked", lambda *_: self._save_edit(b["id"]))
        cancel = Gtk.Button(label="Cancel")
        cancel.add_css_class("ghost-btn")
        cancel.connect("clicked", lambda *_: self._cancel_edit())
        btns.append(save)
        btns.append(cancel)
        row.append(btns)
        return row

    def _start_edit(self, bid):
        self._editing = bid
        self.msg.set_text("")
        self._rebuild_blocks()

    def _cancel_edit(self):
        self._editing = None
        self.msg.set_text("")
        self._rebuild_blocks()

    def _save_edit(self, bid):
        s, e = self._edit_s.get_hhmm(), self._edit_e.get_hhmm()
        if hhmm_to_min(e) <= hhmm_to_min(s):
            self.msg.set_text("End time must be after the start time.")
            return
        if self.db.block_overlaps(self.sel_dow, s, e, exclude_id=bid):
            self.msg.set_text("That overlaps another block on this day.")
            return
        try:
            self.db.update_block_times(bid, s, e)
        except sqlite3.Error:
            self.msg.set_text("Could not save that change. Please try again.")
            return
        self._editing = None
        self.msg.set_text("")
        self.db.notify("template")

    def _add_block(self):
        s, e = self.start_e.get_hhmm(), self.end_e.get_hhmm()
        if hhmm_to_min(e) <= hhmm_to_min(s):
            self.msg.set_text("End time must be after the start time.")
            return
        if self.db.block_overlaps(self.sel_dow, s, e):
            self.msg.set_text("That overlaps another block on this day.")
            return
        created = False
        if self._is_new():
            name = self.new_entry.get_text().strip()
            if not name:
                self.msg.set_text("Type a name for the new subject.")
                return
            existing = self.db.subject_by_name(name)
            if existing:
                sid = existing["id"]
            else:
                sid = self.db.add_subject(name, rgba_to_hex(self.color_btn.get_rgba()), 0)
                created = True
            self.new_entry.set_text("")
        else:
            sid = self._subs[self.subject_dd.get_selected()]["id"]
            if not self.db.subject_exists(sid):        # list was stale: refresh, don't crash
                self._reload_subjects()
                self.msg.set_text("That subject is no longer in your timetable. "
                                  "Pick another or add it as a new subject.")
                return
        try:
            self.db.add_block(self.sel_dow, s, e, sid, self.topic.get_text())
        except sqlite3.Error:
            self._reload_subjects()
            self.msg.set_text("Could not add that block. Please try again.")
            return
        self._select_id = sid
        if created:
            self.db.notify("subjects")
        self.topic.set_text("")
        self.start_e.set_hhmm(e)
        nxt = min(hhmm_to_min(e) + 60, 23 * 60 + 59)
        self.end_e.set_hhmm(f"{nxt // 60:02d}:{nxt % 60:02d}")
        self.msg.set_text("")
        self.db.notify("template")

    def _remove(self, bid):
        if self._editing == bid:
            self._editing = None
        self.db.delete_block(bid)
        self.db.notify("subjects")      # subject may have lost its last block: refresh list
        self.db.notify("template")

    # --------------------------------------------------------- timeline
    def _build_timeline(self):
        panel = vbox(12, "glass", hexpand=True)
        panel.append(eyebrow("Today"))
        self.today_title = lbl("", "title-lg")
        panel.append(self.today_title)
        self.tl_scroll = Gtk.ScrolledWindow(vexpand=True)
        self.tl_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.tl_box = vbox(0)
        self.tl_scroll.set_child(self.tl_box)
        panel.append(self.tl_scroll)
        self.append(panel)

    def _now_row(self, nowm):
        row = hbox(10, valign=Gtk.Align.CENTER)
        row.set_margin_top(4)
        row.set_margin_bottom(4)
        h, m = divmod(int(nowm), 60)
        row.append(lbl(f"NOW {h:02d}:{m:02d}", "caption", "accent-text", "tnum"))
        line = Gtk.Box(hexpand=True, valign=Gtk.Align.CENTER)
        line.add_css_class("tl-now")
        row.append(line)
        return row

    def _spacer(self, minutes):
        sp = Gtk.Box()
        sp.set_size_request(-1, int(max(6, min(40, minutes * 0.4))))
        return sp

    def _card(self, b, nowm, today):
        s, e = hhmm_to_min(b["start_time"]), hhmm_to_min(b["end_time"])
        active, done = s <= nowm < e, nowm >= e
        card = vbox(6, "tl-block")
        card.set_size_request(-1, int(max(78, min(230, (e - s) * 0.9))))
        if active:
            card.add_css_class("active")
        if done:
            card.add_css_class("done")

        head = hbox(8)
        head.append(lbl(f"{b['start_time']}–{b['end_time']}", "tnum", hexpand=True))
        if active:
            status = f"{math.ceil(e - nowm)} min left"
        elif done:
            status = "Done"
        else:
            status = f"in {fmt_minutes(s - nowm)}"
        head.append(lbl(status, "tnum", "accent-text" if active else "muted"))
        card.append(head)

        name = hbox(8)
        name.append(make_dot(b["subject_color"] or "#888888", 10))
        title = b["subject_name"] or "(deleted subject)"
        name.append(lbl(title, ellipsize=Pango.EllipsizeMode.END))
        card.append(name)
        if b["topic"]:
            card.append(lbl(b["topic"], "muted", ellipsize=Pango.EllipsizeMode.END))
        if active:
            pb = Gtk.ProgressBar()
            pb.add_css_class("slim")
            pb.set_fraction(max(0.0, min(1.0, (nowm - s) / max(1, e - s))))
            card.append(pb)

        planned = e - s
        logged = 0.0
        if b["subject_id"] is not None:
            logged = self.db.logged_overlap(
                b["subject_id"], _epoch(today, b["start_time"]), _epoch(today, b["end_time"])) / 60.0
        card.append(lbl(f"Planned {planned} min · Logged {int(round(logged))} min",
                        "caption", "tnum"))
        return card

    def _rebuild_timeline(self):
        adj = self.tl_scroll.get_vadjustment()
        keep = adj.get_value()
        clear_children(self.tl_box)
        now = dt.datetime.now()
        today = now.date()
        nowm = now.hour * 60 + now.minute + now.second / 60.0
        self.today_title.set_text(today.strftime("%A, %d %B %Y"))
        blocks = self.db.template_for_dow(today.weekday())
        if not blocks:
            self.tl_box.append(lbl("No blocks planned for today. Build your week on the left.",
                                   "muted"))
            self.tl_box.append(self._now_row(nowm))
            return
        prev_end, now_done = None, False
        for b in blocks:
            s, e = hhmm_to_min(b["start_time"]), hhmm_to_min(b["end_time"])
            gap_start = prev_end if prev_end is not None else 0
            if s > gap_start:
                if not now_done and gap_start <= nowm < s:
                    self.tl_box.append(self._now_row(nowm))
                    now_done = True
                elif prev_end is not None:
                    self.tl_box.append(self._spacer(s - gap_start))
            if prev_end is not None and not (s > gap_start):
                self.tl_box.append(self._spacer(4))
            self.tl_box.append(self._card(b, nowm, today))
            if s <= nowm < e:
                now_done = True
            prev_end = e
        if not now_done and nowm >= (prev_end or 0):
            self.tl_box.append(self._now_row(nowm))
        GLib.idle_add(lambda: adj.set_value(keep) or False)

    def _tick(self):
        self._rebuild_timeline()
        return True

    def _on_data(self, topic):
        if topic in ("subjects",):
            self._reload_subjects()
        if topic in ("subjects", "template"):
            self._rebuild_blocks()
        if topic in ("subjects", "template", "logs"):
            self._rebuild_timeline()
