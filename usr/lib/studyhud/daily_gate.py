"""Once-a-day internet gate + ephemeral quote splash.

Flow
----
1. ``is_unlocked_today`` looks for today's local date in ``daily_unlocks``.
2. If locked, ``DailyGateView`` asks the user to connect briefly, then (in a
   worker thread) verifies connectivity with HEAD requests to 1.1.1.1 / google.com
   and does a GET to zenquotes.io (5 s timeout, built-in fallback pool).
3. Once online, today's date is written to SQLite and the quote is shown for
   5 seconds or until *Enter Focus* is pressed. The quote lives only in memory
   and is dropped afterwards - it is never written to disk.
4. Later launches on the same calendar day skip the gate and work fully offline.
"""
import json
import random
import threading
import urllib.error
import urllib.request

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from .common import eyebrow, lbl, vbox  # noqa: E402
from .db import today_str  # noqa: E402

TIMEOUT = 5
QUOTE_URL = "https://zenquotes.io/api/today"
CONNECTIVITY_URLS = ("https://1.1.1.1", "https://www.google.com")
USER_AGENT = "StudyHUD/1.0 (+local desktop app)"

FALLBACK_QUOTES = [
    ("It does not matter how slowly you go as long as you do not stop.", "Confucius"),
    ("A journey of a thousand miles begins with a single step.", "Lao Tzu"),
    ("The beginning is the most important part of the work.", "Plato"),
    ("Well done is better than well said.", "Benjamin Franklin"),
    ("Knowing is not enough; we must apply.", "Johann Wolfgang von Goethe"),
    ("Nothing great was ever achieved without enthusiasm.", "Ralph Waldo Emerson"),
    ("Learning never exhausts the mind.", "Leonardo da Vinci"),
    ("No man is free who is not master of himself.", "Epictetus"),
    ("You have power over your mind, not outside events.", "Marcus Aurelius"),
    ("What we hope ever to do with ease, we must first learn to do with diligence.",
     "Samuel Johnson"),
    ("Luck is what happens when preparation meets opportunity.", "Seneca"),
    ("We are what we repeatedly do. Excellence, then, is a habit.", "Will Durant"),
]


# ----------------------------------------------------------- pure logic
def is_unlocked_today(db):
    return db.is_unlocked(today_str())


def mark_unlocked(db):
    db.unlock(today_str())


def _open(url, method="GET", timeout=TIMEOUT):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def check_internet(timeout=TIMEOUT):
    """True if any well-known host answers (any HTTP status counts as 'online')."""
    for url in CONNECTIVITY_URLS:
        try:
            _open(url, "HEAD", timeout).close()
            return True
        except urllib.error.HTTPError:
            return True                     # server answered -> we are online
        except Exception:                   # URLError, timeout, SSL, DNS ...
            continue
    return False


def fetch_quote(timeout=TIMEOUT):
    """(text, author) from zenquotes.io, or a random fallback quote."""
    try:
        with _open(QUOTE_URL, "GET", timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        item = data[0]
        text, author = str(item["q"]).strip(), str(item.get("a", "")).strip()
        if text and author.lower() != "zenquotes.io":   # rate-limit notices come back so
            return text, author
    except Exception:
        pass
    return random.choice(FALLBACK_QUOTES)


# ------------------------------------------------------------------ UI
class DailyGateView(Gtk.Box):
    def __init__(self, ctx, on_done):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,
                         halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.ctx, self.on_done = ctx, on_done
        self._busy = False
        self._done = False
        self._retry_id = 0
        self._count_id = 0
        self._countdown = 5
        self._quote = None

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=350)
        self.append(self.stack)

        # --- "Daily Sync" page
        sync = vbox(14, halign=Gtk.Align.CENTER)
        sync.set_size_request(460, -1)
        sync.append(eyebrow("Daily sync"))
        sync.append(lbl("Connect to the internet\nfor a moment.", "title-lg", wrap=True,
                        justify=Gtk.Justification.CENTER, xalign=0.5))
        sync.append(lbl("StudyHUD unlocks once per day. After that you can go offline, "
                        "close and reopen the app freely until midnight.",
                        "muted", wrap=True, justify=Gtk.Justification.CENTER, xalign=0.5))
        self.spinner = Gtk.Spinner(halign=Gtk.Align.CENTER)
        self.spinner.set_size_request(22, 22)
        sync.append(self.spinner)
        self.status = lbl("", "muted", xalign=0.5)
        sync.append(self.status)
        self.retry_btn = Gtk.Button(label="Check connection", halign=Gtk.Align.CENTER)
        self.retry_btn.add_css_class("ghost-btn")
        self.retry_btn.connect("clicked", lambda *_: self.start_check())
        sync.append(self.retry_btn)
        self.stack.add_named(sync, "sync")

        # --- quote page
        quote = vbox(16, halign=Gtk.Align.CENTER)
        quote.set_size_request(560, -1)
        quote.append(eyebrow("Quote of the day"))
        self.quote_lbl = lbl("", "title-lg", wrap=True, justify=Gtk.Justification.CENTER,
                             xalign=0.5, max_width_chars=44)
        quote.append(self.quote_lbl)
        self.author_lbl = lbl("", "muted", xalign=0.5)
        quote.append(self.author_lbl)
        self.enter_btn = Gtk.Button(label="Enter Focus", halign=Gtk.Align.CENTER)
        self.enter_btn.add_css_class("accent-btn")
        self.enter_btn.connect("clicked", lambda *_: self._finish())
        quote.append(self.enter_btn)
        self.count_lbl = lbl("", "muted", "tnum", xalign=0.5)
        quote.append(self.count_lbl)
        self.stack.add_named(quote, "quote")

        self.connect("map", lambda *_: self.start_check())

    # ---------------------------------------------------------- checking
    def start_check(self):
        if self._busy or self._done:
            return
        if self._retry_id:
            GLib.source_remove(self._retry_id)
            self._retry_id = 0
        self._busy = True
        self.spinner.start()
        self.status.set_text("Checking connection…")
        self.retry_btn.set_sensitive(False)
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        online = check_internet()
        quote = fetch_quote() if online else None
        GLib.idle_add(self._on_result, online, quote)

    def _on_result(self, online, quote):
        self._busy = False
        self.spinner.stop()
        self.retry_btn.set_sensitive(True)
        if self._done:
            return False
        if not online:
            self.status.set_text("No connection yet — trying again in a few seconds.")
            self._retry_id = GLib.timeout_add_seconds(4, self._auto_retry)
            return False
        mark_unlocked(self.ctx.db)                   # today is now unlocked
        self._quote = quote
        self.quote_lbl.set_text("“" + quote[0] + "”")
        self.author_lbl.set_text("— " + quote[1] if quote[1] else "")
        self._countdown = 5
        self.count_lbl.set_text(f"Entering Focus in {self._countdown}s")
        self.stack.set_visible_child_name("quote")
        self._count_id = GLib.timeout_add_seconds(1, self._tick)
        return False

    def _auto_retry(self):
        self._retry_id = 0
        self.start_check()
        return False

    def _tick(self):
        self._countdown -= 1
        if self._countdown <= 0:
            self._count_id = 0
            self._finish()
            return False
        self.count_lbl.set_text(f"Entering Focus in {self._countdown}s")
        return True

    def _finish(self):
        if self._done:
            return
        self._done = True
        for sid in (self._count_id, self._retry_id):
            if sid:
                GLib.source_remove(sid)
        self._count_id = self._retry_id = 0
        # Ephemeral by design: wipe the quote from memory and widgets.
        self._quote = None
        self.quote_lbl.set_text("")
        self.author_lbl.set_text("")
        self.on_done()
