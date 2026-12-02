"""Health: 30-minute water reminder + medicine schedule.

``HealthService`` owns the background timers so reminders keep firing no matter
which view is open. ``HealthView`` is only the UI on top of it.
"""
import datetime as dt
import time
import traceback

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from .common import (DAY_ABBR, TimeEntry, clear_children, eyebrow, fmt_clock,  # noqa: E402
                     hbox, hhmm_to_min, lbl, play_chime, vbox)
from .db import today_str  # noqa: E402

WATER_INTERVAL = 30 * 60
MED_REPEAT_SECONDS = 15 * 60       # re-alert an un-actioned dose every 15 min ...
MED_MAX_ALERTS = 3                 # ... at most 3 times
MED_WINDOW_SECONDS = 3 * 3600      # stop alerting 3 h after the due time
SNOOZE_SECONDS = 10 * 60


class HealthService:
    def __init__(self, ctx):
        self.ctx, self.db = ctx, ctx.db
        self.water_enabled = self.db.get_setting("water_enabled", "1") == "1"
        self._deadline = time.monotonic() + WATER_INTERVAL
        self._listeners = []
        self._next_alert = {}      # (med_id, date) -> epoch of next allowed alert
        self._alert_count = {}     # (med_id, date) -> alerts sent
        GLib.timeout_add_seconds(1, self._water_tick)
        GLib.timeout_add_seconds(30, self._med_tick)
        GLib.timeout_add_seconds(3, self._first_med_tick)

    def subscribe(self, cb):
        self._listeners.append(cb)

    def _emit(self):
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:
                traceback.print_exc()

    # -------------------------------------------------------------- water
    @property
    def water_remaining(self):
        return max(0, int(self._deadline - time.monotonic() + 0.999))

    def glasses_today(self):
        return self.db.water_get(today_str())

    def set_water_enabled(self, on):
        self.water_enabled = on
        self.db.set_setting("water_enabled", "1" if on else "0")
        self.reset_water()

    def reset_water(self):
        self._deadline = time.monotonic() + WATER_INTERVAL
        self._emit()

    def drank_water(self):
        self.db.water_add(today_str(), 1)
        self.ctx.notifier.close("water")
        self.reset_water()
        self.ctx.toast("Glass logged — stay hydrated")

    def _water_tick(self):
        if self.water_enabled and time.monotonic() >= self._deadline:
            self._deadline = time.monotonic() + WATER_INTERVAL
            self.ctx.notify("water", "Time for water",
                            "Take a few sips. It has been 30 minutes.",
                            actions=[("drank", "Drank Water")])
            alerts = getattr(self.ctx, "alerts", None)
            if not (alerts and alerts.show_water()):
                play_chime()
        self._emit()
        return True

    # ----------------------------------------------------------- medicine
    def mark_taken(self, med_id):
        self.db.med_mark_taken(med_id, today_str())
        self.ctx.notifier.close(f"med-{med_id}")
        self._emit()
        self.db.notify("meds")

    def snooze(self, med_id):
        key = (med_id, today_str())
        self._next_alert[key] = time.time() + SNOOZE_SECONDS
        self.ctx.notifier.close(f"med-{med_id}")
        self.ctx.toast("Snoozed for 10 minutes")

    def _first_med_tick(self):
        self._med_tick()
        return False

    def _med_tick(self):
        now = dt.datetime.now()
        today = now.date().isoformat()
        for m in self.db.meds():
            if not (m["days_mask"] >> now.weekday()) & 1:
                continue
            if self.db.med_taken(m["id"], today):
                continue
            due = now.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(
                minutes=hhmm_to_min(m["time_of_day"]))
            late = (now - due).total_seconds()
            if late < 0 or late > MED_WINDOW_SECONDS:
                continue
            key = (m["id"], today)
            if time.time() < self._next_alert.get(key, 0):
                continue
            if self._alert_count.get(key, 0) >= MED_MAX_ALERTS:
                continue
            self._alert_count[key] = self._alert_count.get(key, 0) + 1
            self._next_alert[key] = time.time() + MED_REPEAT_SECONDS
            body = f"{m['dosage']} · due {m['time_of_day']}".strip(" ·")
            self.ctx.notify(f"med-{m['id']}", f"Time for {m['name']}", body, urgent=True,
                            actions=[(f"taken:{m['id']}", "Mark Taken"),
                                     (f"snooze:{m['id']}", "Snooze 10m")])
            alerts = getattr(self.ctx, "alerts", None)
            if not (alerts and alerts.show_medicine(m["id"], m["name"], m["dosage"],
                                                    m["time_of_day"])):
                play_chime()
            self._emit()
        return True


class HealthView(Gtk.Box):
    def __init__(self, ctx):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        self.ctx, self.db, self.svc = ctx, ctx.db, ctx.health
        self.set_hexpand(True)
        self.set_vexpand(True)
        self._syncing = False
        self._build_water()
        self._build_meds()
        self.svc.subscribe(self._refresh)
        self.db.subscribe(lambda topic: self._rebuild_meds() if topic == "meds" else None)
        GLib.timeout_add_seconds(30, lambda: (self._rebuild_meds(), True)[1])
        self._refresh()
        self._rebuild_meds()

    # -------------------------------------------------------------- water
    def _build_water(self):
        card = vbox(10, "glass")
        card.set_size_request(300, -1)
        card.append(eyebrow("Hydration"))
        self.glasses_lbl = lbl("0", "value-lg", "tnum")
        card.append(self.glasses_lbl)
        card.append(lbl("glasses today", "muted"))
        self.count_lbl = lbl("", "tnum")
        self.count_lbl.set_margin_top(10)
        card.append(self.count_lbl)

        row = hbox(10)
        row.append(lbl("Remind every 30 minutes", hexpand=True))
        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER, active=self.svc.water_enabled)
        self.switch.connect("notify::active", self._on_switch)
        row.append(self.switch)
        card.append(row)

        btns = hbox(10)
        btns.set_margin_top(8)
        drank = Gtk.Button(label="Drank water")
        drank.add_css_class("accent-btn")
        drank.connect("clicked", lambda *_: self.svc.drank_water())
        reset = Gtk.Button(label="Reset timer")
        reset.add_css_class("ghost-btn")
        reset.connect("clicked", lambda *_: self.svc.reset_water())
        btns.append(drank)
        btns.append(reset)
        card.append(btns)
        prev = Gtk.Button(label="Preview alert", halign=Gtk.Align.START)
        prev.add_css_class("ghost-btn")
        prev.set_tooltip_text("Shows the 10-second water alert (flashing)")
        prev.connect("clicked", lambda *_: self.ctx.alerts.preview_water())
        card.append(prev)
        self.append(card)

    def _on_switch(self, sw, _p):
        if not self._syncing:
            self.svc.set_water_enabled(sw.get_active())

    def _refresh(self):
        self.glasses_lbl.set_text(str(self.svc.glasses_today()))
        if self.svc.water_enabled:
            self.count_lbl.set_text(f"Next reminder in {fmt_clock(self.svc.water_remaining)}")
        else:
            self.count_lbl.set_text("Reminders paused")
        self._syncing = True
        self.switch.set_active(self.svc.water_enabled)
        self._syncing = False

    # ----------------------------------------------------------- medicine
    def _build_meds(self):
        card = vbox(12, "glass", hexpand=True)
        card.append(eyebrow("Medicine schedule"))
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.med_box = vbox(8)
        scroller.set_child(self.med_box)
        card.append(scroller)

        card.append(eyebrow("Add medicine"))
        r1 = hbox(8)
        self.name_e = Gtk.Entry(placeholder_text="Name", hexpand=True)
        self.dose_e = Gtk.Entry(placeholder_text="Dosage (e.g. 1 tablet)", hexpand=True)
        for e in (self.name_e, self.dose_e):
            e.set_width_chars(8)
        r1.append(self.name_e)
        r1.append(self.dose_e)
        card.append(r1)
        r2 = hbox(10)
        self.time_e = TimeEntry(8, 0, minute_step=1)
        r2.append(self.time_e)
        r2.append(Gtk.Box(hexpand=True))
        add = Gtk.Button(label="Add medicine")
        add.add_css_class("accent-btn")
        add.connect("clicked", self._add_med)
        r2.append(add)
        card.append(r2)
        self.day_toggles = []
        days = hbox(0, "linked")
        for i, a in enumerate(DAY_ABBR):
            t = Gtk.ToggleButton(label=a[0], active=True)
            t.set_tooltip_text(a)
            self.day_toggles.append(t)
            days.append(t)
        card.append(days)
        prev = Gtk.Button(label="Preview alert", halign=Gtk.Align.START)
        prev.add_css_class("ghost-btn")
        prev.set_tooltip_text("Shows the medicine alert (flashing) using the name typed above")
        prev.connect("clicked", self._preview_med)
        card.append(prev)
        self.msg = lbl("", "caption")
        card.append(self.msg)
        self.append(card)

    def _preview_med(self, *_):
        name = self.name_e.get_text().strip()
        dose = self.dose_e.get_text().strip()
        if not name:
            first = next(iter(self.db.meds()), None)
            name, dose = (first["name"], first["dosage"]) if first else ("Sample medicine",
                                                                         "1 tablet")
        self.ctx.alerts.preview_medicine(name, dose)

    def _add_med(self, *_):
        name = self.name_e.get_text().strip()
        if not name:
            self.msg.set_text("Give the medicine a name.")
            return
        mask = sum(1 << i for i, t in enumerate(self.day_toggles) if t.get_active())
        if mask == 0:
            self.msg.set_text("Pick at least one day.")
            return
        self.db.add_med(name, self.dose_e.get_text(), self.time_e.get_hhmm(), mask)
        self.name_e.set_text("")
        self.dose_e.set_text("")
        self.msg.set_text("")
        self.db.notify("meds")

    def _rebuild_meds(self):
        clear_children(self.med_box)
        now = dt.datetime.now()
        today = now.date().isoformat()
        meds = self.db.meds()
        if not meds:
            self.med_box.append(lbl("No medicines yet.", "muted"))
        for m in meds:
            row = hbox(10, "tl-block")
            info = vbox(2, hexpand=True)
            title = m["name"] + (f" · {m['dosage']}" if m["dosage"] else "")
            info.append(lbl(title, ellipsize=Pango.EllipsizeMode.END))
            days = " ".join(a[0] if (m["days_mask"] >> i) & 1 else "·"
                            for i, a in enumerate(DAY_ABBR))
            info.append(lbl(f"{m['time_of_day']}  ·  {days}", "caption", "tnum"))
            row.append(info)

            scheduled = (m["days_mask"] >> now.weekday()) & 1
            due_min = hhmm_to_min(m["time_of_day"])
            nowm = now.hour * 60 + now.minute
            taken = self.db.med_taken(m["id"], today)
            if not scheduled:
                status = "Not today"
            elif taken:
                status = "Taken ✓"
            elif nowm - due_min > MED_WINDOW_SECONDS / 60:
                status = "Missed"
            elif nowm >= due_min:
                status = "Due now"
            else:
                status = f"At {m['time_of_day']}"
            row.append(lbl(status, "tnum", "accent-text" if status in ("Due now",) else "muted"))
            if scheduled and not taken:
                ok = Gtk.Button(label="Mark taken")
                ok.add_css_class("ghost-btn")
                ok.set_valign(Gtk.Align.CENTER)
                ok.connect("clicked", lambda _b, mid=m["id"]: self.svc.mark_taken(mid))
                row.append(ok)
            rm = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            rm.add_css_class("flat")
            rm.set_valign(Gtk.Align.CENTER)
            rm.connect("clicked", lambda _b, mid=m["id"]: (self.db.delete_med(mid),
                                                          self.db.notify("meds")))
            row.append(rm)
            self.med_box.append(row)
