"""Appearance studio: presets, background, transparency and font colours - all live."""
import os

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, GLib, Gtk, Pango  # noqa: E402

from .common import (eyebrow, hbox, hex_to_rgba, lbl, make_dot, rgba_to_hex, vbox)  # noqa: E402
from . import db as dbmod  # noqa: E402
from .theme_engine import AMBIENTS, PRESETS  # noqa: E402


class AppearanceView(Gtk.ScrolledWindow):
    def __init__(self, ctx):
        super().__init__()
        self.ctx, self.theme = ctx, ctx.theme
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._syncing = False

        clamp = Adw.Clamp(maximum_size=760, tightening_threshold=620)
        page = vbox(16)
        clamp.set_child(page)
        self.set_child(clamp)

        page.append(lbl("Appearance", "title-lg"))

        # ---- presets
        card = vbox(12, "glass")
        card.append(eyebrow("Theme presets"))
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=3,
                           min_children_per_line=1, column_spacing=10, row_spacing=10,
                           homogeneous=True)
        self.preset_btns, first = {}, None
        for key, p in PRESETS.items():
            b = Gtk.ToggleButton()
            b.add_css_class("preset-btn")
            if first is None:
                first = b
            else:
                b.set_group(first)
            inner = vbox(6)
            inner.set_margin_top(10)
            inner.set_margin_bottom(10)
            inner.set_margin_start(12)
            inner.set_margin_end(12)
            sw = hbox(6)
            for c in (p["bg"], p["accent"], p["primary"]):
                sw.append(make_dot(c, 14))
            inner.append(sw)
            inner.append(lbl(p["name"]))
            inner.append(lbl(p["blurb"], "caption", wrap=True, max_width_chars=22))
            b.set_child(inner)
            b.connect("toggled", self._on_preset, key)
            self.preset_btns[key] = b
            flow.append(b)
        card.append(flow)
        page.append(card)

        # ---- background
        card = vbox(12, "glass")
        card.append(eyebrow("Background"))
        mode_row = hbox(4)
        self.mode_btns, first = {}, None
        for key, label in (("ambient", "Ambient"), ("image", "Image"), ("solid", "Solid")):
            b = Gtk.ToggleButton(label=label)
            b.add_css_class("mode-btn")
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._on_bg_mode, key)
            self.mode_btns[key] = b
            mode_row.append(b)
        card.append(mode_row)

        amb_row = hbox(10)
        amb_row.append(lbl("Ambient gradient", hexpand=True))
        self.amb_keys = list(AMBIENTS)
        self.amb_dd = Gtk.DropDown.new(Gtk.StringList.new(list(AMBIENTS.values())), None)
        self.amb_dd.connect("notify::selected", self._on_ambient)
        amb_row.append(self.amb_dd)
        card.append(amb_row)

        img_row = hbox(10)
        self.img_lbl = lbl("No image selected", "muted", hexpand=True,
                           ellipsize=Pango.EllipsizeMode.END)
        choose = Gtk.Button(label="Choose image…")
        choose.add_css_class("ghost-btn")
        choose.connect("clicked", self._choose_image)
        img_row.append(self.img_lbl)
        img_row.append(choose)
        card.append(img_row)
        page.append(card)

        # ---- transparency
        card = vbox(12, "glass")
        card.append(eyebrow("Transparency"))
        self.win_scale, self.win_val = self._slider(card, "Window backdrop opacity", 0, 100,
                                                    self._on_window_opacity)
        self.glass_scale, self.glass_val = self._slider(card, "Glass surface opacity", 10, 100,
                                                        self._on_glass_opacity)
        page.append(card)

        # ---- font colours
        card = vbox(12, "glass")
        card.append(eyebrow("Font colours"))
        self.primary_btn = self._color_row(card, "Primary text", self._on_primary)
        self.muted_btn = self._color_row(card, "Secondary / muted text", self._on_muted)
        page.append(card)

        # ---- behaviour
        card = vbox(12, "glass")
        card.append(eyebrow("Behaviour"))
        self._switch_row(card, "Keep screen and computer awake while StudyHUD is open",
                         "keep_awake", "1", self._on_keep_awake)
        self._switch_row(card, "Reduce flashing (soft pulse instead of strobe in reminders)",
                         "alerts.reduce_flash", "0", None)
        card.append(lbl("Reminder alerts flash at 2 flashes per second. Turn on Reduce "
                        "flashing if flashing lights bother you or you are sensitive to them.",
                        "caption", "muted", wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR))
        page.append(card)

        # ---- data
        card = vbox(10, "glass")
        card.append(eyebrow("Your data"))
        card.append(lbl("Everything is stored on this computer only, in "
                        + dbmod.db_path() + ". Deleting removes all study logs, the timetable, "
                        "subjects, to-dos, water and medicine records and your appearance "
                        "settings. It cannot be undone.", "muted", wrap=True,
                        wrap_mode=Pango.WrapMode.WORD_CHAR))
        wipe = Gtk.Button(label="Delete all data…", halign=Gtk.Align.START)
        wipe.add_css_class("danger-btn")
        wipe.connect("clicked", self._confirm_wipe)
        card.append(wipe)
        page.append(card)

        # ---- footer
        foot = hbox(10)
        self.timing = lbl("", "caption", "tnum", hexpand=True)
        reset = Gtk.Button(label="Reset appearance")
        reset.add_css_class("ghost-btn")
        reset.connect("clicked", self._reset)
        foot.append(self.timing)
        foot.append(reset)
        foot.set_margin_bottom(12)
        page.append(foot)

        self._sync()

    def _switch_row(self, parent, title, key, default, extra):
        row = hbox(10)
        row.append(lbl(title, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR))
        sw = Gtk.Switch(valign=Gtk.Align.CENTER,
                        active=self.ctx.db.get_setting(key, default) == "1")

        def changed(s, _p):
            self.ctx.db.set_setting(key, "1" if s.get_active() else "0")
            if extra:
                extra(s.get_active())
        sw.connect("notify::active", changed)
        row.append(sw)
        parent.append(row)

    def _on_keep_awake(self, on):
        self.ctx.set_keep_awake(on)

    # -------------------------------------------------------------- build
    def _slider(self, parent, title, lo, hi, handler):
        row = vbox(4)
        head = hbox(8)
        head.append(lbl(title, hexpand=True))
        val = lbl("", "muted", "tnum")
        head.append(val)
        row.append(head)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, 1)
        scale.set_draw_value(False)
        scale.set_hexpand(True)
        scale.connect("value-changed", handler)
        row.append(scale)
        parent.append(row)
        return scale, val

    def _color_row(self, parent, title, handler):
        row = hbox(10)
        row.append(lbl(title, hexpand=True))
        btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        btn.connect("notify::rgba", handler)
        row.append(btn)
        parent.append(row)
        return btn

    # --------------------------------------------------------------- sync
    def _sync(self):
        s = self.theme.settings()
        self._syncing = True
        self.preset_btns[s["preset"]].set_active(True)
        self.mode_btns[s["bg_mode"] if s["bg_mode"] in self.mode_btns else "ambient"].set_active(True)
        if s["ambient"] in self.amb_keys:
            self.amb_dd.set_selected(self.amb_keys.index(s["ambient"]))
        self.img_lbl.set_text(os.path.basename(s["bg_image"]) if s["bg_image"] else
                              "No image selected")
        self.win_scale.set_value(int(s["window_opacity"]))
        self.glass_scale.set_value(int(s["glass_opacity"]))
        self.win_val.set_text(f"{int(s['window_opacity'])}%")
        self.glass_val.set_text(f"{int(s['glass_opacity'])}%")
        primary, muted = self.theme.effective_colors()
        self.primary_btn.set_rgba(hex_to_rgba(primary))
        self.muted_btn.set_rgba(hex_to_rgba(muted))
        self._syncing = False
        self._timing()

    def _timing(self):
        self.timing.set_text(f"Last live reload: {self.theme.last_ms:.1f} ms")

    # ----------------------------------------------------------- handlers
    def _on_preset(self, btn, key):
        if self._syncing or not btn.get_active():
            return
        self.theme.apply_preset(key)
        self._sync()

    def _on_bg_mode(self, btn, key):
        if self._syncing or not btn.get_active():
            return
        self.theme.set(bg_mode=key)
        self._timing()

    def _on_ambient(self, dd, _p):
        if self._syncing:
            return
        self.theme.set(ambient=self.amb_keys[dd.get_selected()], bg_mode="ambient")
        self._syncing = True
        self.mode_btns["ambient"].set_active(True)
        self._syncing = False
        self._timing()

    def _on_window_opacity(self, scale):
        v = int(scale.get_value())
        self.win_val.set_text(f"{v}%")
        if not self._syncing:
            self.theme.set(window_opacity=v)
            self._timing()

    def _on_glass_opacity(self, scale):
        v = int(scale.get_value())
        self.glass_val.set_text(f"{v}%")
        if not self._syncing:
            self.theme.set(glass_opacity=v)
            self._timing()

    def _on_primary(self, btn, _p):
        if not self._syncing:
            self.theme.set(font_primary=rgba_to_hex(btn.get_rgba()))
            self._timing()

    def _on_muted(self, btn, _p):
        if not self._syncing:
            self.theme.set(font_muted=rgba_to_hex(btn.get_rgba()))
            self._timing()

    def _confirm_wipe(self, *_):
        dlg = Adw.MessageDialog(transient_for=self.ctx.window, heading="Delete all data?",
                                body="This permanently erases every study log, your timetable, "
                                     "subjects, to-dos, water and medicine records and all "
                                     "settings. Type DELETE to confirm.")
        entry = Gtk.Entry(placeholder_text="DELETE", halign=Gtk.Align.CENTER)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("delete", "Delete everything")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.set_response_enabled("delete", False)
        entry.connect("changed", lambda e: dlg.set_response_enabled(
            "delete", e.get_text().strip() == "DELETE"))
        dlg.connect("response", lambda d, r: self.ctx.window.wipe_and_restart() if r == "delete" else None)
        dlg.present()

    def _reset(self, *_):
        self.theme.reset_all()
        self._sync()

    def _choose_image(self, *_):
        dialog = Gtk.FileDialog(title="Choose a background image")
        flt = Gtk.FileFilter()
        flt.set_name("Images (PNG, JPG, WEBP)")
        for mime in ("image/png", "image/jpeg", "image/webp"):
            flt.add_mime_type(mime)
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(flt)
        dialog.set_filters(store)
        dialog.set_default_filter(flt)
        dialog.open(self.ctx.window, None, self._image_chosen)

    def _image_chosen(self, dialog, result):
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return                                        # cancelled
        path = gfile.get_path()
        if not path:
            return
        try:
            dest = self.theme.import_wallpaper(path)
        except OSError as exc:
            self.ctx.toast(f"Could not use that image: {exc.strerror or exc}")
            return
        self.theme.set(bg_image=dest, bg_mode="image")
        self._sync()
