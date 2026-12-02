"""Keep the computer awake while StudyHUD is open.

Three independent, best-effort mechanisms are used, because desktops differ:
  1. Gtk.Application.inhibit()        GNOME, Cinnamon, MATE, and Wayland idle-inhibit
  2. org.freedesktop.ScreenSaver      KDE, Xfce, Cinnamon, MATE, others
  3. systemd-inhibit (sleep + idle)   blocks automatic suspend on any systemd distro
Every failure is swallowed: not being able to stay awake must never break the app.
Closing the lid or pressing the power button is the system's decision and is not blocked.
"""
import os
import shutil
import subprocess

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

REASON = "Study session in progress"
_SCREENSAVERS = (("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver"),
                 ("org.freedesktop.ScreenSaver", "/ScreenSaver"))


class WakeLock:
    def __init__(self, app):
        self.app = app
        self.enabled = False
        self.window = None
        self._cookie = 0
        self._bus = None
        self._ss = None          # (index, cookie) of an active ScreenSaver inhibit
        self._proc = None

    # ------------------------------------------------------------- public
    def set_enabled(self, on, window=None):
        if window is not None:
            self.window = window
        if on and not self.enabled:
            self.enabled = True
            self._acquire()
        elif not on and self.enabled:
            self.enabled = False
            self._release()

    def release(self):
        self.set_enabled(False)

    # ---------------------------------------------------------- internals
    def _acquire(self):
        flags = Gtk.ApplicationInhibitFlags.IDLE | Gtk.ApplicationInhibitFlags.SUSPEND
        try:
            self._cookie = self.app.inhibit(self.window, flags, REASON) or 0
        except Exception:
            self._cookie = 0
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self._ss_try(0)
        except Exception:
            self._bus = None
        exe = shutil.which("systemd-inhibit")
        if exe:
            watch = f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 5; done"
            try:
                self._proc = subprocess.Popen(
                    [exe, "--what=sleep:idle", "--who=StudyHUD", f"--why={REASON}",
                     "--mode=block", "sh", "-c", watch],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError:
                self._proc = None

    def _release(self):
        if self._cookie:
            try:
                self.app.uninhibit(self._cookie)
            except Exception:
                pass
            self._cookie = 0
        if self._ss:
            self._ss_uninhibit(*self._ss)
            self._ss = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:
                pass
            self._proc = None

    def _ss_try(self, idx):
        if idx >= len(_SCREENSAVERS) or self._bus is None:
            return
        name, path = _SCREENSAVERS[idx]
        self._bus.call(name, path, "org.freedesktop.ScreenSaver", "Inhibit",
                       GLib.Variant("(ss)", ("StudyHUD", REASON)),
                       GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NO_AUTO_START,
                       2000, None, self._ss_done, idx)

    def _ss_done(self, bus, res, idx):
        try:
            cookie = bus.call_finish(res).unpack()[0]
        except GLib.Error:
            self._ss_try(idx + 1)
            return
        if self.enabled:
            self._ss = (idx, cookie)
        else:                    # released while the request was in flight
            self._ss_uninhibit(idx, cookie)

    def _ss_uninhibit(self, idx, cookie):
        if self._bus is None:
            return
        name, path = _SCREENSAVERS[idx]
        try:
            self._bus.call(name, path, "org.freedesktop.ScreenSaver", "UnInhibit",
                           GLib.Variant("(u)", (cookie,)), None,
                           Gio.DBusCallFlags.NO_AUTO_START, 2000, None, None, None)
        except Exception:
            pass
