"""Full-window attention alerts for the water and medicine reminders.

``AlertLayer`` sits on top of the whole window (header included).

* Water:    bright-blue strobe + rising water, waves, bubbles and a bouncing
            "Drink Water" headline. Runs for WATER_SECONDS, then closes itself.
* Medicine: bright-red strobe with the medicine name exactly as the user typed it.
            Never stops on its own - only the "Thanks for reminding" button
            (or "I've taken it") closes it.

Photosensitivity: the strobe is a square wave at 2 flashes per second, below the
3-per-second limit in the WCAG / Epilepsy Foundation guidance. "Reduce flashing"
(Appearance > Behaviour) swaps it for a slow, soft pulse.
Everything is plain GTK widgets + CSS, so there is no extra dependency.
"""
import math
import random
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .common import clear_children, hbox, lbl, load_css, play_chime, vbox  # noqa: E402

WATER_SECONDS = 10
FLASH_HZ = 2.0            # flashes per second (guideline maximum is 3)
SOFT_PULSE_HZ = 0.5

CSS = """
.alert-layer { background-color: #000000; }
.alert-base-water { background-color: #02233f; }
.alert-base-med   { background-color: #3a0000; }
.alert-bright-water { background-color: #1ec8ff; }
.alert-bright-med   { background-color: #ff1f1f; }
.alert-water-body { background-image: linear-gradient(to bottom,
                    rgba(255,255,255,0.55), rgba(255,255,255,0.22)); }
.alert-wave   { background-color: rgba(255,255,255,0.38); border-radius: 9999px; }
.alert-bubble { background-color: rgba(255,255,255,0.40); border-radius: 9999px;
                border: 2px solid rgba(255,255,255,0.85); }
window.studyhud-window .alert-layer label.alert-title {
    color: #ffffff; font-size: 88px; font-weight: 800;
    text-shadow: 0 4px 22px rgba(0,30,60,0.70), 0 0 4px rgba(0,30,60,0.8); }
window.studyhud-window .alert-layer label.alert-eyebrow {
    color: #ffffff; font-size: 22px; font-weight: 800; letter-spacing: 6px;
    text-shadow: 0 2px 12px rgba(0,0,0,0.8); }
window.studyhud-window .alert-layer label.alert-name {
    color: #ffffff; font-size: 84px; font-weight: 800;
    text-shadow: 0 4px 22px rgba(0,0,0,0.85), 0 0 5px rgba(0,0,0,0.9); }
window.studyhud-window .alert-layer label.alert-sub {
    color: #ffffff; font-size: 24px; font-weight: 600;
    text-shadow: 0 2px 12px rgba(0,0,0,0.85); }
window.studyhud-window .alert-layer label.alert-note {
    color: #ffffff; font-size: 15px; text-shadow: 0 1px 8px rgba(0,0,0,0.85); }
window.studyhud-window .alert-layer button.alert-btn {
    min-height: 58px; padding: 0 38px; border-radius: 30px; font-size: 19px;
    font-weight: 800; background-image: none; background-color: #ffffff;
    border: none; box-shadow: 0 6px 26px rgba(0,0,0,0.45); }
window.studyhud-window .alert-layer button.alert-btn label { color: #12202b; }
window.studyhud-window .alert-layer button.alert-btn:hover { background-color: #f1f6fa; }
window.studyhud-window .alert-layer button.alert-btn.alert-ghost {
    background-color: rgba(0,0,0,0.45); border: 2px solid rgba(255,255,255,0.9); }
window.studyhud-window .alert-layer button.alert-btn.alert-ghost label { color: #ffffff; }
"""

_css_ready = False


def _install_css():
    global _css_ready
    if _css_ready or Gdk.Display.get_default() is None:
        return
    provider = Gtk.CssProvider()
    load_css(provider, CSS)
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)
    _css_ready = True


def _box(css, **props):
    b = Gtk.Box(**props)
    b.add_css_class(css)
    return b


class AlertLayer(Gtk.Overlay):
    def __init__(self, ctx):
        super().__init__(hexpand=True, vexpand=True)
        _install_css()
        self.ctx = ctx
        self.window = None            # MainWindow, set after construction
        self.current = None
        self._queue = []
        self._tick_id = 0
        self._t0 = 0.0
        self._forced_fs = False
        self._ending = False
        self._water = None
        self._letters = []
        self._eyebrow = None
        self._countdown = None
        self._primary = None
        self.add_css_class("alert-layer")
        self.set_visible(False)

        self.base = Gtk.Box(hexpand=True, vexpand=True)
        self.set_child(self.base)
        self.bright = Gtk.Box(hexpand=True, vexpand=True)
        self.bright.set_can_target(False)
        self.add_overlay(self.bright)
        self.fx = Gtk.Fixed(hexpand=True, vexpand=True)
        self.fx.set_can_target(False)
        self.add_overlay(self.fx)
        self.content = vbox(22, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.add_overlay(self.content)

    # ------------------------------------------------------------- public
    @property
    def is_active(self):
        return self.current is not None

    @property
    def kind(self):
        return self.current["kind"] if self.current else None

    def show_water(self, preview=False):
        """Returns True if the alert is (or will be) shown."""
        if self.current is not None and self.current["kind"] == "med":
            return False
        if any(a["kind"] == "med" for a in self._queue):
            return False
        if self.current is not None:          # a water alert is already running
            return True
        self._start({"kind": "water", "preview": preview})
        return True

    def show_medicine(self, med_id, name, dosage="", due="", preview=False):
        alert = {"kind": "med", "id": med_id, "name": name, "dosage": dosage,
                 "due": due, "preview": preview}
        if self.current is not None and self.current["kind"] == "water":
            self._stop_current(restore_window=False)      # medicine outranks water
            self._start(alert)
            return True
        if self.current is None:
            self._start(alert)
            return True
        if any(a is not self.current and a["kind"] == "med" and a["id"] == med_id
               for a in self._queue) or (self.current["kind"] == "med"
                                         and self.current["id"] == med_id):
            return True                                   # same dose already showing
        self._queue.append(alert)
        return True

    def preview_water(self):
        self.show_water(preview=True)

    def preview_medicine(self, name="Sample medicine", dosage="1 tablet"):
        self.show_medicine(-1, name, dosage, time.strftime("%H:%M"), preview=True)

    def handle_escape(self):
        """Esc closes a water alert; a medicine alert only closes via its button."""
        if self.current is not None and self.current["kind"] == "water":
            self.dismiss()

    def dismiss(self, *_):
        if self.current is None:
            return
        self._stop_current(restore_window=True)
        if self._queue:
            self._start(self._queue.pop(0))

    # ------------------------------------------------------------ lifecycle
    def _start(self, alert):
        self.current = alert
        self._ending = False
        kind = alert["kind"]
        self._reduce = self.ctx.db.get_setting("alerts.reduce_flash", "0") == "1"
        for k in ("water", "med"):
            self.base.remove_css_class(f"alert-base-{k}")
            self.bright.remove_css_class(f"alert-bright-{k}")
        self.base.add_css_class(f"alert-base-{kind}")
        self.bright.add_css_class(f"alert-bright-{kind}")
        self._build(alert)
        self.set_visible(True)
        self._window_begin()
        play_chime()
        self._t0 = time.monotonic()
        self._frame(0.0)
        self._tick_id = self.add_tick_callback(self._on_tick)
        if self._primary is not None:
            self._primary.grab_focus()

    def _stop_current(self, restore_window):
        if self._tick_id:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        self.current = None
        self._ending = False
        self.set_visible(False)
        clear_children(self.content)
        clear_children(self.fx)
        self._water, self._letters = None, []
        self._eyebrow = self._countdown = self._primary = None
        if restore_window:
            self._window_end()

    def _window_begin(self):
        w = self.window
        if w is None:
            return
        try:
            w.present()
            if not w.is_fullscreen():
                w.fullscreen()
                self._forced_fs = True
        except Exception:
            pass

    def _window_end(self):
        w = self.window
        if w is not None and self._forced_fs and not getattr(w, "focus_mode", False):
            try:
                w.unfullscreen()
            except Exception:
                pass
        self._forced_fs = False

    # --------------------------------------------------------------- build
    def _build(self, alert):
        clear_children(self.content)
        clear_children(self.fx)
        if alert["kind"] == "water":
            self._build_water()
        else:
            self._build_med(alert)

    def _build_water(self):
        body = _box("alert-water-body")
        self.fx.put(body, 0, 0)
        waves = []
        for _ in range(2):
            w = _box("alert-wave")
            self.fx.put(w, 0, 0)
            waves.append(w)
        bubbles = []
        rnd = random.Random(7)
        for _ in range(18):
            size = rnd.randint(10, 36)
            b = _box("alert-bubble")
            b.set_size_request(size, size)
            self.fx.put(b, 0, 0)
            bubbles.append(dict(w=b, size=size, x=rnd.random(), speed=rnd.uniform(70, 190),
                                off=rnd.random() * 900, sway=rnd.uniform(8, 26),
                                ph=rnd.random() * 6.28))
        self._water = dict(body=body, waves=waves, bubbles=bubbles)

        row = hbox(0, halign=Gtk.Align.CENTER)
        self._letters = []
        for ch in "Drink Water":
            l = lbl(ch if ch != " " else "", "alert-title", xalign=0.5)
            if ch == " ":
                l.set_size_request(34, -1)
            row.append(l)
            self._letters.append(l)
        self.content.append(row)
        self.content.append(lbl("Take a few sips. Stay hydrated.", "alert-sub", xalign=0.5))
        self._countdown = lbl("", "alert-note", xalign=0.5)
        btn = Gtk.Button(label="Drank water", halign=Gtk.Align.CENTER)
        btn.add_css_class("alert-btn")
        btn.connect("clicked", self._on_drank)
        self._primary = btn
        self.content.append(btn)
        self.content.append(self._countdown)

    def _build_med(self, a):
        self._eyebrow = lbl("MEDICINE TIME", "alert-eyebrow", xalign=0.5)
        self.content.append(self._eyebrow)
        name = lbl(a["name"], "alert-name", xalign=0.5, wrap=True, justify=Gtk.Justification.CENTER)
        name.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        name.set_max_width_chars(22)
        self.content.append(name)
        detail = " · ".join(x for x in (a.get("dosage", "").strip(),
                                        f"due {a['due']}" if a.get("due") else "") if x)
        if detail:
            self.content.append(lbl(detail, "alert-sub", xalign=0.5))
        thanks = Gtk.Button(label="Thanks for reminding", halign=Gtk.Align.CENTER)
        thanks.add_css_class("alert-btn")
        thanks.connect("clicked", self._on_thanks)
        taken = Gtk.Button(label="I've taken it", halign=Gtk.Align.CENTER)
        taken.add_css_class("alert-btn")
        taken.add_css_class("alert-ghost")
        taken.connect("clicked", self._on_taken)
        row = vbox(14, halign=Gtk.Align.CENTER)
        row.set_margin_top(18)
        row.append(thanks)
        row.append(taken)
        self.content.append(row)
        self._primary = thanks

    # ------------------------------------------------------------ actions
    def _on_drank(self, *_):
        a = self.current
        if a is not None and not a.get("preview"):
            self.ctx.health.drank_water()
        self.dismiss()

    def _on_thanks(self, *_):
        a = self.current
        if a is not None and not a.get("preview"):
            self.ctx.notifier.close(f"med-{a['id']}")
        self.dismiss()

    def _on_taken(self, *_):
        a = self.current
        if a is not None and not a.get("preview"):
            self.ctx.health.mark_taken(a["id"])
        self.dismiss()

    # ----------------------------------------------------------- animation
    def _on_tick(self, widget, clock):
        a = self.current
        if a is None:
            return GLib.SOURCE_REMOVE
        t = time.monotonic() - self._t0
        self._frame(t)
        if a["kind"] == "water" and t >= WATER_SECONDS and not self._ending:
            self._ending = True
            GLib.timeout_add(1, self._auto_close)   # idle_add would be starved by redraws
        return GLib.SOURCE_CONTINUE

    def _auto_close(self):
        if self.current is not None and self.current["kind"] == "water":
            self.dismiss()
        return False

    def _frame(self, t):
        if self._reduce:
            v = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(2 * math.pi * SOFT_PULSE_HZ * t))
        else:
            v = 1.0 if int(t * FLASH_HZ * 2) % 2 == 0 else 0.0
        self.bright.set_opacity(v)
        kind = self.current["kind"]
        if kind == "water":
            self._animate_water(t)
            if self._countdown is not None:
                left = max(0, math.ceil(WATER_SECONDS - t))
                self._countdown.set_text(f"Closing in {left}s")
        elif self._eyebrow is not None:
            self._eyebrow.set_opacity(0.65 + 0.35 * math.sin(t * 5))

    def _animate_water(self, t):
        if not self._water:
            return
        W = self.get_width() or 1000
        H = self.get_height() or 700
        rise = min(1.0, t / 2.5)
        rise = 1 - (1 - rise) ** 3                              # ease-out
        level = H * 0.55 * rise + math.sin(t * 1.6) * H * 0.012
        top = H - level
        body = self._water["body"]
        body.set_size_request(W, int(level) + 200)
        self.fx.move(body, 0, top)
        for i, w in enumerate(self._water["waves"]):
            ww, wh = int(W * 1.4), 70 + 18 * i
            w.set_size_request(ww, wh)
            x = -0.2 * W + math.sin(t * (1.3 + 0.7 * i) + i * 2) * W * 0.09
            self.fx.move(w, x, top - wh * 0.55 + math.sin(t * 2.1 + i) * 6)
        travel = max(40.0, level)
        for b in self._water["bubbles"]:
            y = H - ((t * b["speed"] + b["off"]) % travel) - b["size"]
            x = b["x"] * W + math.sin(t * 2 + b["ph"]) * b["sway"]
            self.fx.move(b["w"], x, y)
        for i, l in enumerate(self._letters):                   # bouncing headline
            lift = max(0.0, math.sin(t * 4.2 - i * 0.55)) * 26
            l.set_margin_bottom(int(lift))
            l.set_margin_top(int(26 - lift))
