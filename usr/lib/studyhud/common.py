"""Shared helpers: widget shorthands, status dots, time entry, chime, notifications."""
import os
import shutil
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

APP_ID = "io.github.codenwizfreak.StudyHUD"
DESKTOP_ENTRY = "studyhud"

PALETTE = ["#3fd9ff", "#9b7bff", "#ffb02e", "#2dd4bf",
           "#ff6b8a", "#7ee081", "#f5a3ff", "#8ab4ff"]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DAY_ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

VERTICAL = Gtk.Orientation.VERTICAL
HORIZONTAL = Gtk.Orientation.HORIZONTAL


# ------------------------------------------------------------------- CSS
def load_css(provider, css):
    if hasattr(provider, "load_from_string"):      # GTK >= 4.12
        provider.load_from_string(css)
    else:
        provider.load_from_data(css.encode("utf-8"))


# ------------------------------------------------------- tiny widget DSL
def vbox(spacing=0, *css, **props):
    b = Gtk.Box(orientation=VERTICAL, spacing=spacing, **props)
    for c in css:
        b.add_css_class(c)
    return b


def hbox(spacing=0, *css, **props):
    b = Gtk.Box(orientation=HORIZONTAL, spacing=spacing, **props)
    for c in css:
        b.add_css_class(c)
    return b


def lbl(text="", *css, xalign=0.0, **props):
    l = Gtk.Label(label=text, xalign=xalign, **props)
    for c in css:
        l.add_css_class(c)
    return l


def eyebrow(text):
    return lbl(text.upper(), "eyebrow")


def clear_children(widget):
    child = widget.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        widget.remove(child)
        child = nxt


# --------------------------------------------------------------- formats
def fmt_clock(sec):
    sec = max(0, int(sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_minutes(mins):
    mins = int(round(max(0, mins)))
    h, m = divmod(mins, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def hhmm_to_min(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def rgba_to_hex(rgba):
    return "#{:02x}{:02x}{:02x}".format(
        int(rgba.red * 255 + 0.5), int(rgba.green * 255 + 0.5), int(rgba.blue * 255 + 0.5))


def hex_to_rgba(h):
    c = Gdk.RGBA()
    if not c.parse(h or "#888888"):
        c.parse("#888888")
    return c


# ------------------------------------------------------------ status dots
_dot_providers = {}


def _norm_hex(c):
    c = (c or "").strip().lstrip("#").lower()
    return c if len(c) == 6 and all(ch in "0123456789abcdef" for ch in c) else "888888"


def set_dot_color(dot, color):
    key = _norm_hex(color)
    if key not in _dot_providers:
        p = Gtk.CssProvider()
        load_css(p, f".dot-{key} {{ background-color: #{key}; }}")
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), p, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        _dot_providers[key] = p
    old = getattr(dot, "_dot_cls", None)
    if old:
        dot.remove_css_class(old)
    dot._dot_cls = f"dot-{key}"
    dot.add_css_class(dot._dot_cls)


def make_dot(color, size=10):
    d = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
    d.set_size_request(size, size)
    d.add_css_class("dot")
    set_dot_color(d, color)
    return d


_pb_providers = {}


def set_pbar_color(pb, color):
    key = _norm_hex(color)
    if key not in _pb_providers:
        p = Gtk.CssProvider()
        load_css(p, f"progressbar.pb-{key} progress {{ background-color: #{key}; }}")
        # above the theme provider (USER = 800) so subject colours win over the accent
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), p, 900)
        _pb_providers[key] = p
    old = getattr(pb, "_pb_cls", None)
    if old:
        pb.remove_css_class(old)
    pb._pb_cls = f"pb-{key}"
    pb.add_css_class(pb._pb_cls)


def make_pbar(color, fraction=0.0):
    """Thick horizontal bar filled with a subject colour."""
    pb = Gtk.ProgressBar(hexpand=True, valign=Gtk.Align.CENTER)
    pb.add_css_class("slim")
    pb.add_css_class("thick")
    pb.set_fraction(max(0.0, min(1.0, fraction)))
    set_pbar_color(pb, color)
    return pb


def colored_box(color, width=-1, height=-1):
    b = Gtk.Box()
    b.set_size_request(width, height)
    b.add_css_class("seg")
    set_dot_color(b, color)
    return b


# ------------------------------------------------------------- time entry
class TimeEntry(Gtk.Box):
    """Two zero-padded spin buttons: HH : MM."""

    def __init__(self, hh=9, mm=0, minute_step=5):
        super().__init__(orientation=HORIZONTAL, spacing=4)
        self.h = Gtk.SpinButton.new_with_range(0, 23, 1)
        self.m = Gtk.SpinButton.new_with_range(0, 59, minute_step)
        for sb in (self.h, self.m):
            sb.set_wrap(True)
            sb.set_numeric(True)
            sb.connect("output", self._pad)
            sb.add_css_class("tnum")
        self.append(self.h)
        self.append(lbl(":", "muted"))
        self.append(self.m)
        self.set_hhmm(f"{hh:02d}:{mm:02d}")

    @staticmethod
    def _pad(sb):
        sb.set_text(f"{sb.get_value_as_int():02d}")
        return True

    def set_hhmm(self, s):
        h, m = s.split(":")
        self.h.set_value(int(h))
        self.m.set_value(int(m))

    def get_hhmm(self):
        return f"{self.h.get_value_as_int():02d}:{self.m.get_value_as_int():02d}"

    def get_minutes(self):
        return self.h.get_value_as_int() * 60 + self.m.get_value_as_int()


# ----------------------------------------------------------------- dialogs
def make_dialog(parent, title, width=480, height=520):
    win = Adw.Window(title=title, transient_for=parent, modal=True,
                     default_width=width, default_height=height)
    win.add_css_class("studyhud-dialog")
    outer = vbox(0)
    outer.append(Adw.HeaderBar())
    body = vbox(12, vexpand=True)
    body.set_margin_top(12)
    body.set_margin_bottom(18)
    body.set_margin_start(18)
    body.set_margin_end(18)
    outer.append(body)
    win.set_content(outer)
    return win, body


# ------------------------------------------------------------------ chime
_SOUND_FILES = ("/usr/share/sounds/freedesktop/stereo/message.oga",
                "/usr/share/sounds/freedesktop/stereo/complete.oga")


def _run_quiet(argv):
    try:
        p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Thread(target=p.wait, daemon=True).start()
        return True
    except OSError:
        return False


def play_chime():
    """Soft chime. canberra-gtk-play (gnome-session-canberra) first, then
    paplay/pw-play with the freedesktop sound theme, then a plain display beep."""
    if shutil.which("canberra-gtk-play") and _run_quiet(["canberra-gtk-play", "-i", "message"]):
        return
    sound = next((f for f in _SOUND_FILES if os.path.exists(f)), None)
    if sound:
        for player in ("paplay", "pw-play", "aplay"):
            if shutil.which(player) and _run_quiet([player, sound]):
                return
    try:
        d = Gdk.Display.get_default()
        if d:
            d.beep()
    except Exception:
        pass


# ---------------------------------------------------------- notifications
class Notifier:
    """Desktop notifications with action buttons via the freedesktop
    org.freedesktop.Notifications D-Bus API (what GNOME Shell implements).

    Using the raw API (instead of Gio.Notification) lets the notification be
    attributed to ``studyhud.desktop`` through the ``desktop-entry`` hint, so
    the .desktop file name does not have to equal the GApplication id.
    ``on_action(tag, action_key)`` is called on the GLib main loop.
    """
    NAME = "org.freedesktop.Notifications"
    PATH = "/org/freedesktop/Notifications"

    def __init__(self, on_action):
        self.on_action = on_action
        self._ids = {}
        self.bus = None
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self.bus.signal_subscribe(
                self.NAME, self.NAME, "ActionInvoked", self.PATH, None,
                Gio.DBusSignalFlags.NONE, self._on_signal, None)
        except GLib.Error as exc:
            print("studyhud: notifications unavailable:", exc)
            self.bus = None

    def send(self, tag, title, body="", actions=None, urgent=False, timeout_ms=-1):
        if not self.bus:
            return
        flat = []
        for key, label in (actions or []):
            flat += [key, label]
        hints = {
            "urgency": GLib.Variant("y", 2 if urgent else 1),
            "desktop-entry": GLib.Variant("s", DESKTOP_ENTRY),
            "category": GLib.Variant("s", "reminder"),
        }
        params = GLib.Variant("(susssasa{sv}i)", (
            "StudyHUD", self._ids.get(tag, 0), "studyhud", title, body,
            flat, hints, timeout_ms))
        self.bus.call(self.NAME, self.PATH, self.NAME, "Notify", params,
                      GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, 3000, None,
                      self._sent, tag)

    def _sent(self, bus, res, tag):
        try:
            self._ids[tag] = bus.call_finish(res).unpack()[0]
        except GLib.Error as exc:
            print("studyhud: notify failed:", exc)

    def close(self, tag):
        nid = self._ids.pop(tag, None)
        if nid and self.bus:
            self.bus.call(self.NAME, self.PATH, self.NAME, "CloseNotification",
                          GLib.Variant("(u)", (nid,)), None, Gio.DBusCallFlags.NONE,
                          2000, None, None, None)

    def _on_signal(self, conn, sender, path, iface, name, params, user_data):
        try:
            nid, key = params.unpack()
        except Exception:
            return
        for tag, known in list(self._ids.items()):
            if known == nid:
                GLib.idle_add(self.on_action, tag, key)
                break
