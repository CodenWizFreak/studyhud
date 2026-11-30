"""Live appearance engine: presets, backgrounds, opacity, font colours.

The whole UI is styled by ONE Gtk.CssProvider registered at
STYLE_PROVIDER_PRIORITY_USER. Changing any setting rebuilds the CSS string and
reloads the provider (typically 1-3 ms), then persists the setting in SQLite.
"""
import os
import shutil
import sys
import time
from string import Template

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402

from . import db as dbmod  # noqa: E402
from .common import load_css  # noqa: E402

PRESETS = {
    "obsidian": dict(name="Obsidian HUD", dark=True, bg="#0b0d10", surface="#14181d",
                     primary="#eef4f8", muted="#8793a0", accent="#3fd9ff",
                     window_opacity=100, glass_opacity=72, ambient="glow",
                     blurb="Matte carbon · ice white · cyan"),
    "violet": dict(name="Midnight Violet", dark=True, bg="#0f0a14", surface="#1a1223",
                   primary="#ece6ff", muted="#9a8fb8", accent="#9b7bff",
                   window_opacity=100, glass_opacity=72, ambient="glow",
                   blurb="Plum black · lavender white · violet"),
    "solaris": dict(name="Solaris Phosphor", dark=True, bg="#14110e", surface="#1f1a15",
                    primary="#f4ecdc", muted="#a39683", accent="#ffb02e",
                    window_opacity=100, glass_opacity=74, ambient="glow",
                    blurb="Warm charcoal · soft cream · amber"),
    "nordic": dict(name="Nordic Slate", dark=True, bg="#0e1519", surface="#17222a",
                   primary="#e8f4f8", muted="#8aa5b0", accent="#2dd4bf",
                   window_opacity=88, glass_opacity=52, ambient="mist",
                   blurb="Translucent slate · glacial white · teal"),
    "paper": dict(name="Paper Daylight", dark=False, bg="#f3efe7", surface="#fbf8f2",
                  primary="#1c1b1a", muted="#6b665e", accent="#2f5bea",
                  window_opacity=100, glass_opacity=82, ambient="mist",
                  blurb="Warm alabaster · ink charcoal · cobalt"),
}

AMBIENTS = {
    "glow": "Accent glow",
    "dusk": "Dusk",
    "ember": "Ember",
    "fjord": "Fjord",
    "mist": "Mist",
}

DEFAULTS = {
    "preset": "obsidian",
    "bg_mode": "ambient",        # ambient | image | solid
    "ambient": "glow",
    "bg_image": "",
    "window_opacity": "100",
    "glass_opacity": "72",
    "font_primary": "",          # "" -> use the preset's colour
    "font_muted": "",
}


# ---------------------------------------------------------------- colours
def _rgb(h):
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgba(h, a):
    r, g, b = _rgb(h)
    return f"rgba({r}, {g}, {b}, {a:.3f})"


def _lum(h):
    r, g, b = (c / 255.0 for c in _rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _clamp(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(float(v))))
    except (TypeError, ValueError):
        return default


def _ambient_css(kind, accent, dark):
    if kind == "dusk":
        a, b = "#7a5cff", "#ff5c9a"
    elif kind == "ember":
        a, b = "#ff8a3d", "#ff3d5a"
    elif kind == "fjord":
        a, b = "#2dd4bf", "#3d7aff"
    elif kind == "mist":
        tint = "255, 255, 255" if dark else "0, 0, 0"
        k = 0.07 if dark else 0.05
        return (f"background-image: linear-gradient(160deg, rgba({tint}, {k}), "
                f"rgba({tint}, 0) 60%);")
    else:  # glow
        a, b = accent, accent
    s1, s2 = (0.20, 0.10) if dark else (0.16, 0.08)
    return ("background-image: "
            f"radial-gradient(circle at 12% 0%, {rgba(a, s1)}, rgba(0, 0, 0, 0) 55%), "
            f"radial-gradient(circle at 100% 100%, {rgba(b, s2)}, rgba(0, 0, 0, 0) 55%);")


CSS_TEMPLATE = Template(r"""
window.studyhud-window, window.studyhud-window.background {
  background-color: transparent; background-image: none; color: ${primary};
}
window.studyhud-window headerbar { background: transparent; background-image: none;
  box-shadow: none; border: none; color: ${primary}; min-height: 46px; }
window.studyhud-window headerbar windowcontrols button { color: ${muted}; }
window.studyhud-window headerbar windowcontrols button:hover { color: ${primary}; }
.app-bg { ${bg_decl} opacity: ${wo}; }

window.studyhud-window label, window.studyhud-window text { color: ${primary}; }
window.studyhud-window label.muted, window.studyhud-window label.eyebrow,
window.studyhud-window label.caption { color: ${muted}; }
window.studyhud-window label.accent-text { color: ${accent}; }
window.studyhud-window label.eyebrow { font-size: 10.5px; font-weight: 600; letter-spacing: 1.6px; }
window.studyhud-window label.title-lg { font-size: 22px; font-weight: 300; }
window.studyhud-window label.value-lg { font-size: 44px; font-weight: 300; }
.tnum { font-variant-numeric: tabular-nums; font-feature-settings: "tnum"; }

.glass { background-color: ${glass}; border: 1px solid ${hair}; border-radius: 16px; padding: 18px; }
.ticker { background-color: ${glass}; border: 1px solid ${hair}; border-radius: 14px; padding: 10px 16px; }
.dock { background-color: ${glass}; border: 1px solid ${hair}; border-radius: 16px; padding: 8px 6px; }
.pill { background-color: ${glass}; border: 1px solid ${hair}; border-radius: 999px; padding: 4px 12px; }
.pill-btn { background-image: none; box-shadow: none; }
button.pill-btn:checked { background-color: ${accent_soft}; border-color: ${accent_line}; }
button.faded { opacity: 0.4; }
button.faded:hover { opacity: 1; }

.timer-giant { font-size: 120px; font-weight: 300; letter-spacing: -2px;
  font-variant-numeric: tabular-nums; font-feature-settings: "tnum"; }
window.studyhud-window label.subject-title { font-size: 20px; font-weight: 300; letter-spacing: 0.5px; }

button.dock-btn { background: transparent; background-image: none; box-shadow: none;
  border: 1px solid transparent; border-radius: 12px; min-width: 40px; min-height: 40px;
  padding: 0; color: ${muted}; }
button.dock-btn:hover { background-color: ${hover}; }
button.dock-btn:checked { background-color: ${accent_soft}; border-color: ${accent_line}; color: ${accent}; }

button.mode-btn { background: transparent; background-image: none; box-shadow: none;
  border: 1px solid transparent; border-radius: 999px; padding: 5px 16px; }
window.studyhud-window button.mode-btn label { color: ${muted}; }
button.mode-btn:hover { background-color: ${hover}; }
button.mode-btn:checked { background-color: ${accent_soft}; border-color: ${accent_line}; }
window.studyhud-window button.mode-btn:checked label { color: ${accent}; }

button.accent-btn { background-color: ${accent}; background-image: none; box-shadow: none;
  border: none; border-radius: 999px; padding: 10px 34px; font-weight: 600; }
window.studyhud-window button.accent-btn label { color: ${on_accent}; }
button.accent-btn:hover { background-color: ${accent_hover}; }
button.accent-btn:disabled { opacity: 0.4; }
button.ghost-btn { background: transparent; background-image: none; box-shadow: none;
  border: 1px solid ${hair_strong}; border-radius: 999px; padding: 10px 22px; }
button.danger-btn { background: transparent; background-image: none; box-shadow: none;
  border: 1px solid rgba(255, 90, 90, 0.55); border-radius: 999px; padding: 10px 22px; }
window.studyhud-window button.danger-btn label { color: #ff6b6b; }
button.danger-btn:hover { background-color: rgba(255, 90, 90, 0.12); }
button.ghost-btn:hover { background-color: ${hover}; }

switch:checked { background-color: ${accent}; }
switch:checked slider { background-color: ${on_accent}; }
window.studyhud-window label.value-md { font-size: 28px; font-weight: 300; }
progressbar.slim.thick { min-height: 8px; }
progressbar.slim.thick trough { min-height: 8px; border-radius: 8px; }
progressbar.slim.thick progress { min-height: 8px; border-radius: 8px; }
.seg { border-radius: 3px; min-width: 4px; }
.statbar { background-color: ${accent}; border-radius: 3px; min-width: 4px; }
.bar-empty { background-color: ${hair_strong}; border-radius: 2px; min-height: 2px; min-width: 4px; }
button.play-btn { background: transparent; background-image: none; box-shadow: none;
  border: 1px solid ${hair_strong}; border-radius: 999px; min-width: 38px; min-height: 38px; padding: 0; }
button.play-btn:hover { background-color: ${accent_soft}; border-color: ${accent_line}; }
.dot { min-width: 10px; min-height: 10px; border-radius: 999px; }
.dot-lg { min-width: 14px; min-height: 14px; }

progressbar.slim { min-height: 3px; }
progressbar.slim trough { min-height: 3px; background-color: ${hair}; border: none; border-radius: 3px; }
progressbar.slim progress { min-height: 3px; background-color: ${accent}; border: none; border-radius: 3px; }

button.cal-day { background: transparent; background-image: none; box-shadow: none;
  border: 1px solid transparent; border-radius: 12px; padding: 4px 0; min-height: 44px; }
button.cal-day:hover { background-color: ${hover}; }
button.cal-day.selected { background-color: ${accent_soft}; border-color: ${accent_line}; }
button.cal-day.today { border-color: ${hair_strong}; }
button.cal-day.disabled { opacity: 0.25; }
.cal-dot { min-width: 5px; min-height: 5px; border-radius: 999px; background-color: ${accent}; }

.tl-block { background-color: ${glass}; border: 1px solid ${hair}; border-radius: 14px; padding: 12px 14px; }
.tl-block.active { border-color: ${accent_line}; background-color: ${accent_softer}; }
.tl-block.done { opacity: 0.55; }
.tl-now { background-color: ${accent}; min-height: 2px; border-radius: 2px; }

.preset-card { background-color: ${hover}; border: 1px solid ${hair}; border-radius: 14px; padding: 10px 12px; }
button.preset-btn { background: transparent; background-image: none; box-shadow: none; padding: 0;
  border: 1px solid transparent; border-radius: 14px; }
button.preset-btn:checked { border-color: ${accent_line}; background-color: ${accent_softer}; }

.todo-list, .todo-list row { background: transparent; background-image: none; }
.todo-list row { border-radius: 10px; }
window.studyhud-window label.done { opacity: 0.45; text-decoration-line: line-through; }

window.studyhud-dialog { background-color: ${surface_solid}; color: ${primary}; }
window.studyhud-dialog label, window.studyhud-dialog text { color: ${primary}; }
window.studyhud-dialog label.muted, window.studyhud-dialog label.eyebrow { color: ${muted}; }
""")


def build_css(s):
    p = PRESETS.get(s["preset"], PRESETS["obsidian"])
    dark = p["dark"]
    primary = s["font_primary"] or p["primary"]
    muted = s["font_muted"] or p["muted"]
    accent, bg, surface = p["accent"], p["bg"], p["surface"]
    wo = _clamp(s["window_opacity"], 0, 100, 100) / 100.0
    go = _clamp(s["glass_opacity"], 10, 100, 72) / 100.0

    mode = s["bg_mode"]
    img = s["bg_image"]
    if mode == "image" and img and os.path.exists(img):
        uri = Gio.File.new_for_path(img).get_uri()
        bg_decl = (f'background-color: {bg}; background-image: url("{uri}"); '
                   "background-size: cover; background-position: center; "
                   "background-repeat: no-repeat;")
    elif mode == "solid":
        bg_decl = f"background-color: {bg}; background-image: none;"
    else:
        bg_decl = f"background-color: {bg}; " + _ambient_css(s["ambient"], accent, dark)

    white_or_black = "255, 255, 255" if dark else "0, 0, 0"
    return CSS_TEMPLATE.substitute(
        primary=primary, muted=muted, accent=accent, bg_decl=bg_decl, wo=f"{wo:.3f}",
        glass=rgba(surface, go), surface_solid=surface,
        hair=f"rgba({white_or_black}, 0.08)",
        hair_strong=f"rgba({white_or_black}, 0.22)",
        hover=f"rgba({white_or_black}, 0.06)",
        accent_soft=rgba(accent, 0.16), accent_softer=rgba(accent, 0.09),
        accent_line=rgba(accent, 0.55), accent_hover=rgba(accent, 0.85),
        on_accent="#0b0d10" if _lum(accent) > 0.45 else "#ffffff",
    )


class ThemeEngine:
    def __init__(self, db):
        self.db = db
        self.last_ms = 0.0
        self.provider = Gtk.CssProvider()
        self.provider.connect("parsing-error", self._on_error)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self.provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.parse_errors = []
        self.reload()

    def _on_error(self, provider, section, error):
        msg = f"CSS {section.get_start_location().lines + 1}: {error.message}"
        self.parse_errors.append(msg)
        print("studyhud:", msg, file=sys.stderr)

    # --------------------------------------------------------- settings
    def settings(self):
        d = dict(DEFAULTS)
        for k in d:
            v = self.db.get_setting("theme." + k)
            if v is not None:
                d[k] = v
        if d["preset"] not in PRESETS:
            d["preset"] = "obsidian"
        return d

    def effective_colors(self):
        s = self.settings()
        p = PRESETS[s["preset"]]
        return s["font_primary"] or p["primary"], s["font_muted"] or p["muted"]

    def set(self, **kw):
        for k, v in kw.items():
            self.db.set_setting("theme." + k, v)
        self.reload()

    def apply_preset(self, key):
        p = PRESETS[key]
        self.set(preset=key, ambient=p["ambient"], font_primary="", font_muted="",
                 window_opacity=p["window_opacity"], glass_opacity=p["glass_opacity"])

    def reset_all(self):
        for k, v in DEFAULTS.items():
            self.db.set_setting("theme." + k, v)
        self.apply_preset("obsidian")

    def import_wallpaper(self, path):
        ext = os.path.splitext(path)[1].lower() or ".img"
        dest = os.path.join(dbmod.data_dir(), "wallpaper" + ext)
        for old in os.listdir(dbmod.data_dir()):
            if old.startswith("wallpaper") and os.path.join(dbmod.data_dir(), old) != dest:
                try:
                    os.remove(os.path.join(dbmod.data_dir(), old))
                except OSError:
                    pass
        shutil.copyfile(path, dest)
        return dest

    # ----------------------------------------------------------- reload
    def reload(self):
        t0 = time.perf_counter()
        s = self.settings()
        load_css(self.provider, build_css(s))
        sm = Adw.StyleManager.get_default()
        want = (Adw.ColorScheme.FORCE_DARK if PRESETS[s["preset"]]["dark"]
                else Adw.ColorScheme.FORCE_LIGHT)
        if sm.get_color_scheme() != want:      # only a dark<->light flip is slow (~25 ms)
            sm.set_color_scheme(want)
        self.last_ms = (time.perf_counter() - t0) * 1000.0
