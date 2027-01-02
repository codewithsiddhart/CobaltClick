"""Main GTK4 + Libadwaita UI for CobaltClick (standard Adw rows, matte charcoal + single blue accent)."""

from __future__ import annotations

import copy
import datetime
import json
import os
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import __app_id__, __app_name__, __version__
from .audio import AudioCuePlayer
from .config import ConfigStore, Profile
from .diagnostics import run_all_diagnostics
from .engine import AutoclickerEngine
from .hotkeys import COMMON_KEYS, GlobalHotkeyListener, key_display_name
from .macro import MacroRecorder, MacroScript, MacroStep, MacroStore, get_cursor_position
from .rgb_backend import MouseRGBController, hex_to_rgb, rgb_to_hex
from .theme import ACCENT_PRESETS, build_css
from .updater import CobaltUpdater, UpdateCheckResult
from .widgets import MouseRGBPreview


# Burst trigger keys include Left click and Right click without modifying hotkeys.py
BURST_KEYS: list[tuple[str, str]] = [
    ("BTN_LEFT", "Left click"),
    ("BTN_RIGHT", "Right click"),
    ("BTN_EXTRA", "Side 1 (Front)"),
    ("BTN_SIDE", "Side 2 (Back)"),
    ("BTN_MIDDLE", "Middle click"),
] + [pair for pair in COMMON_KEYS if pair[0] not in ("BTN_EXTRA", "BTN_SIDE", "BTN_MIDDLE")]

CLICK_BUTTONS: list[tuple[str, str]] = [
    ("left", "Left"),
    ("right", "Right"),
    ("middle", "Middle"),
    ("side1", "Side 1 (Front)"),
    ("side2", "Side 2 (Back)"),
    ("scroll_up", "Scroll up"),
    ("scroll_down", "Scroll down"),
]

RGB_SWATCHES = [
    ("#246BFD", "Cobalt blue"),
    ("#1D4ED8", "Royal blue"),
    ("#3B82F6", "Steel blue"),
    ("#0284C7", "Arctic blue"),
    ("#4F46E5", "Indigo"),
    ("#0F766E", "Deep teal"),
    ("#94A3B8", "Slate"),
    ("#111214", "Charcoal"),
]

CPS_PRESETS = [1, 10, 20, 50]
BURST_PRESETS = [2, 3, 4, 5]


def _rgba_from_hex(hex_str: str) -> Gdk.RGBA:
    rgba = Gdk.RGBA()
    r, g, b = hex_to_rgb(hex_str)
    rgba.red = r / 255.0
    rgba.green = g / 255.0
    rgba.blue = b / 255.0
    rgba.alpha = 1.0
    return rgba


def _hex_from_rgba(rgba: Gdk.RGBA) -> str:
    return rgb_to_hex(int(rgba.red * 255), int(rgba.green * 255), int(rgba.blue * 255))


def _norm_button(btn: str) -> str:
    return {"extra": "side1", "side": "side2"}.get(btn, btn)


def _key_label(code_name: str) -> str:
    if code_name == "BTN_LEFT":
        return "Left click"
    if code_name == "BTN_RIGHT":
        return "Right click"
    return key_display_name(code_name)


def _combo_row(title: str, subtitle: str, items: list[str]) -> Adw.ComboRow:
    row = Adw.ComboRow(title=title)
    if subtitle:
        row.set_subtitle(subtitle)
    row.set_model(Gtk.StringList.new(items))
    return row


def _spin_row(
    title: str,
    subtitle: str,
    low: float,
    high: float,
    step: float,
    digits: int = 0,
) -> Adw.SpinRow:
    adj = Gtk.Adjustment(value=low, lower=low, upper=high, step_increment=step, page_increment=step * 5)
    row = Adw.SpinRow(title=title, adjustment=adj, digits=digits)
    if subtitle:
        row.set_subtitle(subtitle)
    return row


def _switch_row(title: str, subtitle: str = "") -> Adw.SwitchRow:
    row = Adw.SwitchRow(title=title)
    if subtitle:
        row.set_subtitle(subtitle)
    return row


def _entry_row(title: str, text: str = "") -> Adw.EntryRow:
    row = Adw.EntryRow(title=title)
    if text:
        row.set_text(text)
    return row


class EasyCPSWindow(Adw.Window):
    """Compact, no-scroll 2-column Easy CPS floating controller in matte charcoal + single blue accent."""

    def __init__(self, main_win: "CobaltMainWindow") -> None:
        super().__init__(application=main_win.app_ref, title="Easy CPS")
        self.main_win = main_win
        self._syncing = False
        self._collapsed = False

        self.set_default_size(580, -1)
        self.set_resizable(False)
        self.set_icon_name("dev.cobaltclick.app")

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Header bar
        hbar = Adw.HeaderBar()
        hbar.set_show_end_title_buttons(False)
        hbar.set_show_start_title_buttons(False)

        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_box.append(Gtk.Label(label="Easy CPS", css_classes=["cobalt-brand"]))
        self.status_pill = Gtk.Label(label="Idle", css_classes=["status-pill-idle"])
        title_box.append(self.status_pill)
        hbar.set_title_widget(title_box)

        self.collapse_btn = Gtk.Button(label="Compact", css_classes=["subtle-btn"])
        self.collapse_btn.connect("clicked", lambda *_: self._toggle_collapse())

        hide_btn = Gtk.Button(label="-", css_classes=["subtle-btn"])
        hide_btn.set_tooltip_text("Hide Easy CPS and show main window")
        hide_btn.connect("clicked", lambda *_: self._hide_to_main())

        close_btn = Gtk.Button(label="x", css_classes=["subtle-btn"])
        close_btn.set_tooltip_text("Close Easy CPS")
        close_btn.connect("clicked", lambda *_: self.close())

        hbar.pack_end(close_btn)
        hbar.pack_end(hide_btn)
        hbar.pack_end(self.collapse_btn)
        outer.append(hbar)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.set_margin_top(12)
        root.set_margin_bottom(14)
        root.set_margin_start(14)
        root.set_margin_end(14)

        # Always-visible Live Strip
        live_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        live_bar.add_css_class("hud-section")

        self.cps_live_lbl = Gtk.Label(label="0.0 clicks/s", xalign=0.0, css_classes=["cobalt-readout"])
        self.clicks_live_lbl = Gtk.Label(label="0 clicks", xalign=0.0, hexpand=True, css_classes=["cobalt-muted"])
        self.clicks_live_lbl.set_valign(Gtk.Align.CENTER)

        reset_btn = Gtk.Button(label="Reset", css_classes=["subtle-btn"], valign=Gtk.Align.CENTER)
        reset_btn.connect("clicked", lambda *_: self.main_win.engine.reset_counters())

        self.strip_toggle_btn = Gtk.Button(label="Start", css_classes=["primary-action"], valign=Gtk.Align.CENTER)
        self.strip_toggle_btn.set_visible(False)
        self.strip_toggle_btn.connect("clicked", lambda *_: self.main_win.toggle_clicking())

        for w in (self.cps_live_lbl, self.clicks_live_lbl, reset_btn, self.strip_toggle_btn):
            live_bar.append(w)
        root.append(live_bar)

        # Permission warning (hidden unless needed)
        self.perm_lbl = Gtk.Label(label="", xalign=0.0, wrap=True, css_classes=["diag-warn"])
        self.perm_lbl.set_visible(False)
        root.append(self.perm_lbl)

        # Collapsible body (compact 2-column grid — fits cleanly with zero scrolling!)
        self.detail_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)

        # 1. Speed section (shows ONLY CPS or Time interval)
        speed_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        speed_box.add_css_class("hud-section")

        speed_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        speed_hdr.append(Gtk.Label(label="Speed", xalign=0.0, hexpand=True, css_classes=["hud-heading"]))
        self.mode_cps_btn = Gtk.Button(label="Clicks per second", css_classes=["seg-btn"])
        self.mode_int_btn = Gtk.Button(label="Time interval", css_classes=["seg-btn"])
        self.mode_cps_btn.connect("clicked", lambda *_: self._set_rate_mode("cps"))
        self.mode_int_btn.connect("clicked", lambda *_: self._set_rate_mode("interval"))
        speed_hdr.append(self.mode_cps_btn)
        speed_hdr.append(self.mode_int_btn)
        speed_box.append(speed_hdr)

        # CPS row
        self.cps_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.cps_bar.append(Gtk.Label(label="Presets", css_classes=["cobalt-muted"]))
        for val in CPS_PRESETS:
            pb = Gtk.Button(label=str(val), css_classes=["subtle-btn"])
            pb.connect("clicked", lambda _b, v=float(val): self.cps_spin.set_value(v))
            self.cps_bar.append(pb)
        self.cps_bar.append(Gtk.Box(hexpand=True))
        self.cps_bar.append(Gtk.Label(label="Clicks per second", css_classes=["cobalt-muted"]))
        self.cps_spin = Gtk.SpinButton.new_with_range(0.1, 500.0, 1.0)
        self.cps_spin.set_digits(1)
        self.cps_spin.connect("value-changed", self._on_cps_changed)
        self.cps_bar.append(self.cps_spin)
        speed_box.append(self.cps_bar)

        # Time interval row (shown only when Time interval is active)
        self.interval_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.interval_bar.set_homogeneous(True)
        self.h_spin = Gtk.SpinButton.new_with_range(0, 24, 1)
        self.m_spin = Gtk.SpinButton.new_with_range(0, 59, 1)
        self.s_spin = Gtk.SpinButton.new_with_range(0, 59, 1)
        self.ms_spin = Gtk.SpinButton.new_with_range(0, 999, 5)
        for lbl_t, sp in [("Hours", self.h_spin), ("Minutes", self.m_spin), ("Seconds", self.s_spin), ("Milliseconds", self.ms_spin)]:
            sp.connect("value-changed", self._on_interval_changed)
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            col.append(sp)
            col.append(Gtk.Label(label=lbl_t, xalign=0.5, css_classes=["cobalt-muted"]))
            self.interval_bar.append(col)
        speed_box.append(self.interval_bar)
        self.detail_body.append(speed_box)

        # 2. Compact 2-Column Options Grid
        cols = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        cols.set_homogeneous(True)

        def _row(label_text: str, widget: Gtk.Widget) -> Gtk.Box:
            r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            r.append(Gtk.Label(label=label_text, xalign=0.0, hexpand=True))
            widget.set_valign(Gtk.Align.CENTER)
            r.append(widget)
            return r

        # Left column: Click options
        left_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        left_box.add_css_class("hud-section")
        left_box.append(Gtk.Label(label="Click options", xalign=0.0, css_classes=["hud-heading"]))

        self.btn_dd = Gtk.DropDown.new_from_strings([lbl for _, lbl in CLICK_BUTTONS])
        self.btn_dd.connect("notify::selected", self._on_button_changed)
        left_box.append(_row("Click button", self.btn_dd))

        self.type_dd = Gtk.DropDown.new_from_strings(["Single", "Double", "Triple", "Hold"])
        self.type_dd.connect("notify::selected", self._on_type_changed)
        left_box.append(_row("Click type", self.type_dd))

        self.act_dd = Gtk.DropDown.new_from_strings(["Toggle", "Hold key"])
        self.act_dd.connect("notify::selected", self._on_act_changed)
        left_box.append(_row("Key mode", self.act_dd))

        rep_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.rep_chk = Gtk.CheckButton(label="Click limit")
        self.rep_chk.set_hexpand(True)
        self.rep_chk.connect("toggled", self._on_rep_toggle)
        self.rep_spin = Gtk.SpinButton.new_with_range(1, 1000000, 10)
        self.rep_spin.connect("value-changed", self._on_rep_count_changed)
        rep_row.append(self.rep_chk)
        rep_row.append(self.rep_spin)
        left_box.append(rep_row)

        self.dwell_spin = Gtk.SpinButton.new_with_range(1, 500, 1)
        self.dwell_spin.connect("value-changed", self._on_dwell_changed)
        left_box.append(_row("Click hold (ms)", self.dwell_spin))

        # Right column: Location, Humanize, Side button bursts
        right_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        right_box.add_css_class("hud-section")
        right_box.append(Gtk.Label(label="Location and bursts", xalign=0.0, css_classes=["hud-heading"]))

        self.loc_chk = Gtk.CheckButton(label="Fixed screen position")
        self.loc_chk.connect("toggled", self._on_loc_toggle)
        right_box.append(self.loc_chk)

        loc_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.x_spin = Gtk.SpinButton.new_with_range(0, 7680, 10)
        self.y_spin = Gtk.SpinButton.new_with_range(0, 4320, 10)
        self.x_spin.connect("value-changed", self._on_coords_changed)
        self.y_spin.connect("value-changed", self._on_coords_changed)
        pick_btn = Gtk.Button(label="Pick", css_classes=["subtle-btn"])
        pick_btn.connect("clicked", lambda *_: self.main_win._pick_cursor_into(self.x_spin, self.y_spin, pick_btn))
        loc_row.append(self.x_spin)
        loc_row.append(self.y_spin)
        loc_row.append(pick_btn)
        right_box.append(loc_row)

        hum_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.hum_chk = Gtk.CheckButton(label="Humanize (%)")
        self.hum_chk.set_hexpand(True)
        self.hum_chk.connect("toggled", self._on_hum_toggle)
        self.hum_spin = Gtk.SpinButton.new_with_range(0, 60, 1)
        self.hum_spin.connect("value-changed", self._on_hum_pct_changed)
        hum_row.append(self.hum_chk)
        hum_row.append(self.hum_spin)
        right_box.append(hum_row)

        burst_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.burst_chk = Gtk.CheckButton(label="Side button bursts")
        self.burst_chk.set_hexpand(True)
        self.burst_chk.connect("toggled", self._on_burst_toggle)
        self.burst_spin = Gtk.SpinButton.new_with_range(1, 50, 1)
        self.burst_spin.connect("value-changed", self._on_burst_count_changed)
        burst_row.append(self.burst_chk)
        burst_row.append(self.burst_spin)
        right_box.append(burst_row)

        self.burst_trig_dd = Gtk.DropDown.new_from_strings([lbl for _, lbl in BURST_KEYS])
        self.burst_trig_dd.connect("notify::selected", self._on_burst_trig_changed)
        right_box.append(_row("Burst trigger", self.burst_trig_dd))

        cols.append(left_box)
        cols.append(right_box)
        self.detail_body.append(cols)

        # 3. Bottom Action Bar
        act_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.start_btn = Gtk.Button(label="Start (F6)", css_classes=["primary-action"], hexpand=True)
        self.start_btn.connect("clicked", lambda *_: self.main_win.engine.start(self.main_win.profile.clicker))

        self.pause_btn = Gtk.Button(label="Pause", css_classes=["subtle-btn"])
        self.pause_btn.set_sensitive(False)
        self.pause_btn.connect("clicked", lambda *_: self.main_win.toggle_pause())

        self.stop_btn = Gtk.Button(label="Stop (F8)", css_classes=["stop-action"], hexpand=True)
        self.stop_btn.connect("clicked", lambda *_: self.main_win.engine.stop())

        more_btn = Gtk.Button(label="More", css_classes=["subtle-btn"])
        more_btn.connect("clicked", lambda *_: self.main_win.open_clicker_more())

        for b in (self.start_btn, self.pause_btn, self.stop_btn, more_btn):
            act_bar.append(b)
        self.detail_body.append(act_bar)

        root.append(self.detail_body)
        outer.append(root)
        self.set_content(outer)
        self.sync_from_profile()

    def _hide_to_main(self) -> None:
        self.set_visible(False)
        self.main_win.set_visible(True)
        self.main_win.present()

    def _toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        self.detail_body.set_visible(not self._collapsed)
        self.strip_toggle_btn.set_visible(self._collapsed)
        self.collapse_btn.set_label("Expand" if self._collapsed else "Compact")
        self.set_default_size(360 if self._collapsed else 580, -1)

    def _update_visibility(self) -> None:
        c = self.main_win.profile.clicker
        is_cps = c.rate_mode == "cps"
        self.cps_bar.set_visible(is_cps)
        self.interval_bar.set_visible(not is_cps)

        if is_cps:
            self.mode_cps_btn.add_css_class("active")
            self.mode_int_btn.remove_css_class("active")
        else:
            self.mode_int_btn.add_css_class("active")
            self.mode_cps_btn.remove_css_class("active")

    def sync_from_profile(self) -> None:
        self._syncing = True
        try:
            c = self.main_win.profile.clicker
            self.cps_spin.set_value(c.cps)
            self.h_spin.set_value(c.interval_hours)
            self.m_spin.set_value(c.interval_minutes)
            self.s_spin.set_value(c.interval_seconds)
            self.ms_spin.set_value(c.interval_ms)

            btn_keys = [k for k, _ in CLICK_BUTTONS]
            cur_btn = _norm_button(c.button)
            self.btn_dd.set_selected(btn_keys.index(cur_btn) if cur_btn in btn_keys else 0)

            types = ["single", "double", "triple", "hold"]
            self.type_dd.set_selected(types.index(c.click_type) if c.click_type in types else 0)
            self.act_dd.set_selected(0 if c.activation_mode == "toggle" else 1)
            self.dwell_spin.set_value(c.hold_duration_ms)

            self.rep_chk.set_active(c.repeat_mode == "count")
            self.rep_spin.set_value(c.repeat_count)

            self.loc_chk.set_active(c.position_mode == "fixed")
            self.x_spin.set_value(c.fixed_x)
            self.y_spin.set_value(c.fixed_y)

            self.hum_chk.set_active(c.randomize_enabled)
            self.hum_spin.set_value(c.jitter_percent)

            self.burst_chk.set_active(c.gaming_mode_enabled)
            self.burst_spin.set_value(c.gaming_clicks_per_press)
            bkeys = [k for k, _ in BURST_KEYS]
            self.burst_trig_dd.set_selected(bkeys.index(c.gaming_trigger_key) if c.gaming_trigger_key in bkeys else 2)

            self.start_btn.set_label(f"Start ({_key_label(c.trigger_key)})")
            self.stop_btn.set_label(f"Stop ({_key_label(c.emergency_stop_key)})")
            self._update_visibility()
        finally:
            self._syncing = False

    def _commit(self) -> None:
        self._update_visibility()
        self.main_win.engine.update_config(self.main_win.profile.clicker)
        self.main_win._sync_hotkeys()
        self.main_win.store.save_profile(self.main_win.profile)
        self.main_win._load_profile_into_ui(self.main_win.profile)

    def _set_rate_mode(self, mode: str) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.rate_mode = mode
        self._commit()

    def _on_cps_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.rate_mode = "cps"
        self.main_win.profile.clicker.cps = float(self.cps_spin.get_value())
        self._commit()

    def _on_interval_changed(self, *_args) -> None:
        if self._syncing:
            return
        c = self.main_win.profile.clicker
        c.rate_mode = "interval"
        c.interval_hours = int(self.h_spin.get_value())
        c.interval_minutes = int(self.m_spin.get_value())
        c.interval_seconds = int(self.s_spin.get_value())
        c.interval_ms = float(self.ms_spin.get_value())
        self._commit()

    def _on_button_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.button = CLICK_BUTTONS[self.btn_dd.get_selected()][0]
        self._commit()

    def _on_type_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.click_type = ["single", "double", "triple", "hold"][self.type_dd.get_selected()]
        self._commit()

    def _on_act_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.activation_mode = "toggle" if self.act_dd.get_selected() == 0 else "hold"
        self._commit()

    def _on_dwell_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.hold_duration_ms = float(self.dwell_spin.get_value())
        self._commit()

    def _on_rep_toggle(self, *_args) -> None:
        if self._syncing:
            return
        c = self.main_win.profile.clicker
        if self.rep_chk.get_active():
            c.repeat_mode = "count"
        elif c.repeat_mode == "count":
            c.repeat_mode = "infinite"
        self._commit()

    def _on_rep_count_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.repeat_count = int(self.rep_spin.get_value())
        self._commit()

    def _on_loc_toggle(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.position_mode = "fixed" if self.loc_chk.get_active() else "cursor"
        self._commit()

    def _on_coords_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.fixed_x = int(self.x_spin.get_value())
        self.main_win.profile.clicker.fixed_y = int(self.y_spin.get_value())
        self._commit()

    def _on_hum_toggle(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.randomize_enabled = self.hum_chk.get_active()
        self._commit()

    def _on_hum_pct_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.jitter_percent = float(self.hum_spin.get_value())
        self._commit()

    def _on_burst_toggle(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.gaming_mode_enabled = self.burst_chk.get_active()
        self._commit()

    def _on_burst_trig_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.gaming_trigger_key = BURST_KEYS[self.burst_trig_dd.get_selected()][0]
        self._commit()

    def _on_burst_count_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.main_win.profile.clicker.gaming_clicks_per_press = int(self.burst_spin.get_value())
        self._commit()

    def update_state(self, running: bool, paused: bool, afk: bool, cps: float, clicks: int) -> None:
        self.cps_live_lbl.set_text(f"{cps:.1f} clicks/s")
        suffix = " (Anti-AFK on)" if afk else ""
        self.clicks_live_lbl.set_text(f"{clicks:,} clicks{suffix}")

        if not self.main_win.hotkeys.available:
            self.perm_lbl.set_text("Hotkeys and bursts need input permission: sudo usermod -aG input $USER, then log out and back in.")
            self.perm_lbl.set_visible(True)
        elif "Dry-Run" in self.main_win.engine.backend_name:
            self.perm_lbl.set_text("Click permission needed: sudo modprobe uinput && sudo usermod -aG input $USER, then log out and back in.")
            self.perm_lbl.set_visible(True)
        else:
            self.perm_lbl.set_visible(False)

        if running and paused:
            self.status_pill.set_text("Paused")
        elif running:
            self.status_pill.set_text("Running")
        else:
            self.status_pill.set_text("Idle")

        self.status_pill.remove_css_class("status-pill-active" if not running else "status-pill-idle")
        self.status_pill.add_css_class("status-pill-active" if running else "status-pill-idle")
        self.pause_btn.set_sensitive(running)
        self.pause_btn.set_label("Resume" if paused else "Pause")
        self.start_btn.set_sensitive(not running)
        self.stop_btn.set_sensitive(running)
        self.strip_toggle_btn.set_label("Stop" if running else "Start")
        self.strip_toggle_btn.remove_css_class("primary-action" if running else "stop-action")
        self.strip_toggle_btn.add_css_class("stop-action" if running else "primary-action")


class CobaltMainWindow(Adw.ApplicationWindow):
    """Main Libadwaita window with Sidebar/Top bar switch, Mouse RGB, Settings, Updates, and optional tabs."""

    NAV_ITEMS = [
        ("rgb", "Mouse RGB"),
        ("settings", "Settings"),
        ("updates", "Updates"),
        ("advanced", "Advanced"),
        ("macros", "Macros"),
    ]

    def __init__(self, app: "CobaltApplication") -> None:
        super().__init__(application=app, title=__app_name__)
        self.app_ref = app
        self.store = app.store
        self.macro_store = MacroStore()
        self.profile: Profile = self.store.load_profile(self.store.active_profile_name)
        self.current_macro: MacroScript = MacroScript(name="Quick macro")
        self._syncing_ui = False
        self._sched_triggered_today: str = ""
        self._guide_step = 0

        self.set_default_size(940, 680)
        self.set_size_request(780, 540)
        self.set_icon_name("dev.cobaltclick.app")

        # Backends (untouched engine.py & hotkeys.py)
        self.updater = CobaltUpdater()
        self.audio = AudioCuePlayer()
        self.audio.enabled = self.store.theme.sound_feedback
        self.rgb_ctrl = MouseRGBController(on_preview_frame=self._on_rgb_frame_bg)
        self.engine = AutoclickerEngine(
            on_click=self._on_engine_click_bg,
            on_state_change=self._on_engine_state_bg,
        )
        self.recorder = MacroRecorder(on_step=self._on_recorded_step_bg)
        self.hotkeys = GlobalHotkeyListener(
            on_trigger_press=self._on_hotkey_trigger_press_bg,
            on_trigger_release=self._on_hotkey_trigger_release_bg,
            on_emergency_stop=self._on_hotkey_stop_bg,
            on_pause_toggle=self._on_hotkey_pause_bg,
            on_gaming_trigger=self._on_gaming_trigger_bg,
        )

        self.hud_window: EasyCPSWindow | None = None
        self.more_window: Adw.Window | None = None
        self._shutting_down = False
        self._sidebar_btns: dict[str, Gtk.Button] = {}
        self._topbar_btns: dict[str, Gtk.Button] = {}

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Header bar
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=__app_name__, subtitle=f"Version {__version__}"))

        self.header_profile_lbl = Gtk.Label(label=f"Profile: {self.profile.name}", css_classes=["status-pill-idle"])
        header.pack_start(self.header_profile_lbl)
        header.pack_start(self._build_guide_button())

        self.layout_quick_btn = Gtk.Button(label="Top bar", css_classes=["subtle-btn"])
        self.layout_quick_btn.connect("clicked", lambda *_: self._toggle_nav_layout())
        header.pack_end(self.layout_quick_btn)
        root.append(header)

        # Top bar navigation
        self.topbar_widget = self._build_topbar()
        root.append(self.topbar_widget)

        # Body
        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0, vexpand=True)
        self.sidebar_widget = self._build_sidebar()
        body.append(self.sidebar_widget)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)

        # Dedicated "More" content (opened from Easy CPS -> More)
        self.more_content = self._wrap_scroll(self._build_more_view())

        self.stack.add_named(self._wrap_scroll(self._build_rgb_view()), "rgb")
        self.stack.add_named(self._wrap_scroll(self._build_settings_view()), "settings")
        self.stack.add_named(self._wrap_scroll(self._build_updates_view()), "updates")
        self.stack.add_named(self._wrap_scroll(self._build_advanced_view()), "advanced")
        self.stack.add_named(self._wrap_scroll(self._build_macro_view()), "macros")

        body.append(self.stack)
        root.append(body)
        self.set_content(root)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_window_key_pressed)
        self.add_controller(key_ctrl)

        self._load_profile_into_ui(self.profile)
        self._apply_theme_to_window()
        self._apply_nav_layout()
        self._switch_page("rgb")

        self.engine.update_config(self.profile.clicker)
        self._sync_hotkeys()
        self.hotkeys.start()
        self.rgb_ctrl.start()
        self._rescan_rgb()
        self._refresh_diagnostics()
        self._refresh_saved_macros_list()

        self._timer_id = GLib.timeout_add(100, self._on_telemetry_tick)
        self._sched_timer_id = GLib.timeout_add(1000, self._on_scheduler_tick)
        GLib.timeout_add(3000, self._silent_startup_update_check)
        self.connect("close-request", self._on_close_request)

    def _wrap_scroll(self, child: Gtk.Widget) -> Gtk.ScrolledWindow:
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_hexpand(True)
        sw.set_vexpand(True)
        clamp = Adw.Clamp(maximum_size=760, tightening_threshold=560)
        child.set_margin_top(20)
        child.set_margin_bottom(24)
        child.set_margin_start(20)
        child.set_margin_end(20)
        clamp.set_child(child)
        sw.set_child(clamp)
        return sw

    # ------------------------------------------------------- Interactive Guide
    def _build_guide_button(self) -> Gtk.MenuButton:
        self.guide_btn = Gtk.MenuButton(label="Guide", css_classes=["subtle-btn"])
        self.guide_pop = Gtk.Popover()

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(14)
        box.set_margin_end(14)
        box.set_size_request(330, -1)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.guide_step_lbl = Gtk.Label(label="Step 1 of 4", xalign=0.0, hexpand=True, css_classes=["cobalt-muted"])
        close_b = Gtk.Button(label="Close", css_classes=["subtle-btn"])
        close_b.connect("clicked", lambda *_: self.guide_pop.popdown())
        top.append(self.guide_step_lbl)
        top.append(close_b)
        box.append(top)

        self.guide_title_lbl = Gtk.Label(xalign=0.0, wrap=True)
        box.append(self.guide_title_lbl)

        self.guide_body_lbl = Gtk.Label(xalign=0.0, wrap=True, css_classes=["cobalt-muted"])
        box.append(self.guide_body_lbl)

        self.guide_action_btn = Gtk.Button(label="Open", css_classes=["subtle-btn"])
        self.guide_action_btn.connect("clicked", self._on_guide_action)
        box.append(self.guide_action_btn)

        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.guide_prev_btn = Gtk.Button(label="Back", css_classes=["subtle-btn"])
        self.guide_prev_btn.connect("clicked", lambda *_: self._set_guide_step(self._guide_step - 1))
        self.guide_next_btn = Gtk.Button(label="Next", css_classes=["primary-action"], hexpand=True)
        self.guide_next_btn.connect("clicked", self._on_guide_next)
        nav.append(self.guide_prev_btn)
        nav.append(self.guide_next_btn)
        box.append(nav)

        self.guide_pop.set_child(box)
        self.guide_pop.connect("show", lambda *_: self._set_guide_step(0))
        self.guide_btn.set_popover(self.guide_pop)
        return self.guide_btn

    def _guide_steps(self) -> list[dict]:
        return [
            {
                "page": "rgb",
                "title": "Easy CPS controller",
                "body": "Open Easy CPS from the navigation bar to set clicks per second or time interval, then press F6 to start or stop and F8 for an instant stop.",
                "action_label": "Open Easy CPS",
                "action": self.toggle_hud,
            },
            {
                "page": "rgb",
                "title": "Side button bursts",
                "body": "Turn on bursts in Easy CPS or More so one press of Left click, Right click, or a side button fires multiple clicks automatically without pressing Start.",
                "action_label": "Open More settings",
                "action": self.open_clicker_more,
            },
            {
                "page": "rgb",
                "title": "Mouse lighting",
                "body": "Your mouse connects automatically in the background via OpenRGB. Pick a color swatch or lighting mode like Breathing or Click pulse.",
                "action_label": "Set Cobalt blue",
                "action": lambda: self._apply_swatch_color("#246BFD"),
            },
            {
                "page": "settings",
                "title": "Layout and optional tabs",
                "body": "Switch between Sidebar and Top bar layout, or enable the Advanced and Macros tabs whenever you need them in Settings.",
                "action_label": "Switch Sidebar / Top bar",
                "action": self._toggle_nav_layout,
            },
        ]

    def _set_guide_step(self, idx: int) -> None:
        steps = self._guide_steps()
        idx = max(0, min(len(steps) - 1, idx))
        self._guide_step = idx
        st = steps[idx]
        self._switch_page(st["page"])
        self.guide_step_lbl.set_text(f"Step {idx + 1} of {len(steps)}")
        self.guide_title_lbl.set_markup(f"<b>{GLib.markup_escape_text(st['title'])}</b>")
        self.guide_body_lbl.set_text(st["body"])
        self.guide_action_btn.set_label(st["action_label"])
        self.guide_prev_btn.set_sensitive(idx > 0)
        self.guide_next_btn.set_label("Done" if idx == len(steps) - 1 else "Next")

    def _on_guide_action(self, *_args) -> None:
        self._guide_steps()[self._guide_step]["action"]()

    def _on_guide_next(self, *_args) -> None:
        if self._guide_step >= len(self._guide_steps()) - 1:
            self.guide_pop.popdown()
        else:
            self._set_guide_step(self._guide_step + 1)

    # ---------------------------------------------------- Sidebar & Top Bar Nav
    def _build_sidebar(self) -> Gtk.Box:
        sb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sb.add_css_class("cobalt-sidebar")
        sb.set_size_request(192, -1)

        self.sb_easy_cps_btn = Gtk.Button(label="Easy CPS", css_classes=["easy-cps-nav-btn"])
        self.sb_easy_cps_btn.set_margin_bottom(8)
        self.sb_easy_cps_btn.connect("clicked", lambda *_: self.toggle_hud())
        sb.append(self.sb_easy_cps_btn)

        for key, label in self.NAV_ITEMS:
            btn = Gtk.Button(label=label, css_classes=["nav-btn"])
            btn.set_halign(Gtk.Align.FILL)
            btn.get_child().set_halign(Gtk.Align.START)
            btn.connect("clicked", lambda _b, k=key: self._switch_page(k))
            sb.append(btn)
            self._sidebar_btns[key] = btn

        sb.append(Gtk.Box(vexpand=True))

        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        footer.add_css_class("hud-section")
        footer.set_margin_top(8)
        self.sb_status_pill = Gtk.Label(label="Idle", css_classes=["status-pill-idle"], halign=Gtk.Align.START)
        self.sb_backend_lbl = Gtk.Label(label=self.engine.backend_name, xalign=0.0, wrap=True, css_classes=["cobalt-muted"])
        self.sb_toggle_btn = Gtk.Button(label="Start", css_classes=["primary-action"])
        self.sb_toggle_btn.connect("clicked", lambda *_: self.toggle_clicking())
        footer.append(self.sb_status_pill)
        footer.append(self.sb_backend_lbl)
        footer.append(self.sb_toggle_btn)
        sb.append(footer)
        return sb

    def _build_topbar(self) -> Gtk.Box:
        tb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        tb.add_css_class("cobalt-topbar")

        self.tb_easy_cps_btn = Gtk.Button(label="Easy CPS", css_classes=["easy-cps-nav-btn"])
        self.tb_easy_cps_btn.connect("clicked", lambda *_: self.toggle_hud())
        tb.append(self.tb_easy_cps_btn)

        for key, label in self.NAV_ITEMS:
            btn = Gtk.Button(label=label, css_classes=["nav-btn"])
            btn.connect("clicked", lambda _b, k=key: self._switch_page(k))
            tb.append(btn)
            self._topbar_btns[key] = btn

        tb.append(Gtk.Box(hexpand=True))

        self.tb_status_pill = Gtk.Label(label="Idle", css_classes=["status-pill-idle"])
        self.tb_toggle_btn = Gtk.Button(label="Start", css_classes=["primary-action"])
        self.tb_toggle_btn.connect("clicked", lambda *_: self.toggle_clicking())
        tb.append(self.tb_status_pill)
        tb.append(self.tb_toggle_btn)
        return tb

    def _apply_nav_layout(self) -> None:
        is_top = self.store.theme.nav_layout == "topbar"
        self.topbar_widget.set_visible(is_top)
        self.sidebar_widget.set_visible(not is_top)
        self.layout_quick_btn.set_label("Sidebar" if is_top else "Top bar")

        show_adv = self.store.theme.show_advanced_tab
        show_mac = self.store.theme.show_macros_tab
        for group in (self._sidebar_btns, self._topbar_btns):
            group["advanced"].set_visible(show_adv)
            group["macros"].set_visible(show_mac)
        cur = self.stack.get_visible_child_name()
        if (cur == "advanced" and not show_adv) or (cur == "macros" and not show_mac):
            self._switch_page("rgb")

    def _toggle_nav_layout(self) -> None:
        self.store.theme.nav_layout = "sidebar" if self.store.theme.nav_layout == "topbar" else "topbar"
        self.store.save_settings()
        self._apply_nav_layout()
        self._syncing_ui = True
        self.nav_layout_row.set_selected(1 if self.store.theme.nav_layout == "topbar" else 0)
        self._syncing_ui = False

    def _switch_page(self, name: str) -> None:
        self.stack.set_visible_child_name(name)
        for group in (self._sidebar_btns, self._topbar_btns):
            for k, btn in group.items():
                if k == name:
                    btn.add_css_class("active")
                else:
                    btn.remove_css_class("active")

    # ---------------------------------------------------- More Window Content
    def _build_more_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)

        self.more_warning_lbl = Gtk.Label(label="", xalign=0.0, wrap=True, css_classes=["diag-warn"])
        self.more_warning_lbl.set_visible(False)
        page.append(self.more_warning_lbl)

        # Group 1: Side button bursts
        burst_grp = Adw.PreferencesGroup(
            title="Side button bursts",
            description="Press your trigger once to fire multiple rapid clicks, even while the autoclicker is stopped.",
        )

        self.gaming_sw = _switch_row("Enable bursts")
        self.gaming_sw.connect("notify::active", self._on_clicker_ui_changed)
        burst_grp.add(self.gaming_sw)

        trig_row = Adw.ActionRow(
            title="Trigger key",
            subtitle="Supports Left click, Right click, side buttons, or keyboard keys",
        )
        tbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        tbox.set_valign(Gtk.Align.CENTER)
        self.gaming_key_dd = Gtk.DropDown.new_from_strings([lbl for _, lbl in BURST_KEYS])
        self.gaming_key_dd.connect("notify::selected", self._on_hotkey_dd_changed)
        self.bind_gaming_btn = Gtk.Button(label="Bind", css_classes=["subtle-btn"])
        self.bind_gaming_btn.connect("clicked", lambda *_: self._start_key_capture("gaming"))
        tbox.append(self.gaming_key_dd)
        tbox.append(self.bind_gaming_btn)
        trig_row.add_suffix(tbox)
        burst_grp.add(trig_row)

        cnt_row = Adw.ActionRow(title="Clicks per press")
        cbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        cbox.set_valign(Gtk.Align.CENTER)
        for n in BURST_PRESETS:
            b = Gtk.Button(label=f"{n}x", css_classes=["subtle-btn"])
            b.connect("clicked", lambda _b, val=n: self.gaming_count_spin.set_value(val))
            cbox.append(b)
        self.gaming_count_spin = Gtk.SpinButton.new_with_range(1, 50, 1)
        self.gaming_count_spin.connect("value-changed", self._on_clicker_ui_changed)
        cbox.append(self.gaming_count_spin)
        cnt_row.add_suffix(cbox)
        burst_grp.add(cnt_row)

        self.gaming_out_row = _combo_row("Output button", "", ["Left", "Right", "Middle"])
        self.gaming_out_row.connect("notify::selected", self._on_clicker_ui_changed)
        burst_grp.add(self.gaming_out_row)

        self.gaming_delay_row = _spin_row(
            "Gap between burst clicks (ms)",
            "Raise to about 40 if a game misses burst clicks",
            5,
            200,
            2,
        )
        self.gaming_delay_row.connect("notify::value", self._on_clicker_ui_changed)
        burst_grp.add(self.gaming_delay_row)
        page.append(burst_grp)

        # Group 2: Core click settings
        core_grp = Adw.PreferencesGroup(title="Core click settings")

        self.cps_row = _spin_row("Clicks per second", "", 0.1, 500.0, 1.0, digits=1)
        self.cps_row.connect("notify::value", self._on_clicker_ui_changed)
        core_grp.add(self.cps_row)

        self.button_row = _combo_row("Click button", "", [lbl for _, lbl in CLICK_BUTTONS])
        self.button_row.connect("notify::selected", self._on_clicker_ui_changed)
        core_grp.add(self.button_row)

        self.click_type_row = _combo_row("Click type", "", ["Single", "Double", "Triple", "Hold"])
        self.click_type_row.connect("notify::selected", self._on_clicker_ui_changed)
        core_grp.add(self.click_type_row)

        self.activation_row = _combo_row("Key mode", "", ["Toggle", "Hold key"])
        self.activation_row.connect("notify::selected", self._on_clicker_ui_changed)
        core_grp.add(self.activation_row)

        hk_row = Adw.ActionRow(title="Start and stop key")
        hk_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        hk_box.set_valign(Gtk.Align.CENTER)
        self.trigger_key_dd = Gtk.DropDown.new_from_strings([lbl for _, lbl in COMMON_KEYS])
        self.trigger_key_dd.connect("notify::selected", self._on_hotkey_dd_changed)
        self.bind_trigger_btn = Gtk.Button(label="Bind", css_classes=["subtle-btn"])
        self.bind_trigger_btn.connect("clicked", lambda *_: self._start_key_capture("trigger"))
        hk_box.append(self.trigger_key_dd)
        hk_box.append(self.bind_trigger_btn)
        hk_row.add_suffix(hk_box)
        core_grp.add(hk_row)

        page.append(core_grp)
        return page

    # --------------------------------------------------------- 1. Mouse RGB
    def _build_rgb_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        t_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        t_col.append(Gtk.Label(label="Mouse RGB", xalign=0.0, css_classes=["cobalt-page-title"]))
        self.rgb_status_lbl = Gtk.Label(label="Connecting to mouse lighting...", xalign=0.0, wrap=True, css_classes=["cobalt-muted"])
        t_col.append(self.rgb_status_lbl)
        rescan_btn = Gtk.Button(label="Rescan", css_classes=["subtle-btn"], valign=Gtk.Align.CENTER)
        rescan_btn.connect("clicked", lambda *_: self._rescan_rgb())
        head.append(t_col)
        head.append(rescan_btn)
        page.append(head)

        # Preview + Swatches side-by-side
        preview_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        preview_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, halign=Gtk.Align.CENTER)
        self.mouse_preview = MouseRGBPreview()
        preview_col.append(self.mouse_preview)
        self.rgb_hex_live_lbl = Gtk.Label(label="#246BFD", halign=Gtk.Align.CENTER, css_classes=["code-chip"])
        preview_col.append(self.rgb_hex_live_lbl)
        preview_row.append(preview_col)

        controls_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, hexpand=True)

        # Presets
        swatch_grp = Adw.PreferencesGroup(title="Quick colors")
        swatch_row = Adw.ActionRow(title="Palette")
        sw_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sw_box.set_valign(Gtk.Align.CENTER)
        for hx, tooltip in RGB_SWATCHES:
            sb = Gtk.Button(css_classes=["swatch-btn"])
            sb.set_tooltip_text(tooltip)
            prov = Gtk.CssProvider()
            prov.load_from_data(f"button {{ background-color: {hx}; background-image: none; }}".encode("utf-8"))
            sb.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
            sb.connect("clicked", lambda _b, c=hx: self._apply_swatch_color(c))
            sw_box.append(sb)
        swatch_row.add_suffix(sw_box)
        swatch_grp.add(swatch_row)
        controls_col.append(swatch_grp)

        # Device & Effect
        fx_grp = Adw.PreferencesGroup(title="Lighting")

        self.rgb_enable_sw = _switch_row("Enable lighting")
        self.rgb_enable_sw.connect("notify::active", self._on_rgb_ui_changed)
        fx_grp.add(self.rgb_enable_sw)

        self.rgb_device_row = _combo_row("Device", "", ["Connecting..."])
        self.rgb_device_row.connect("notify::selected", self._on_rgb_device_selected)
        fx_grp.add(self.rgb_device_row)

        self.rgb_mode_row = _combo_row(
            "Effect mode",
            "",
            ["Static", "Breathing", "Spectrum cycle", "Reactive state", "Click pulse", "Off"],
        )
        self.rgb_mode_row.connect("notify::selected", self._on_rgb_ui_changed)
        fx_grp.add(self.rgb_mode_row)

        self.rgb_sync_sw = _switch_row("Sync with clicker", "Use active color while clicking")
        self.rgb_sync_sw.connect("notify::active", self._on_rgb_ui_changed)
        fx_grp.add(self.rgb_sync_sw)

        colors_row = Adw.ActionRow(title="Colors", subtitle="Primary, active, and breathing low point")
        cbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cbox.set_valign(Gtk.Align.CENTER)
        self.rgb_primary_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.rgb_primary_btn.connect("notify::rgba", self._on_rgb_ui_changed)
        self.rgb_active_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.rgb_active_btn.connect("notify::rgba", self._on_rgb_ui_changed)
        self.rgb_secondary_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.rgb_secondary_btn.connect("notify::rgba", self._on_rgb_ui_changed)
        for btn_c in (self.rgb_primary_btn, self.rgb_active_btn, self.rgb_secondary_btn):
            cbox.append(btn_c)
        colors_row.add_suffix(cbox)
        fx_grp.add(colors_row)

        self.rgb_bright_row = _spin_row("Brightness (%)", "", 0, 100, 5)
        self.rgb_bright_row.connect("notify::value", self._on_rgb_ui_changed)
        fx_grp.add(self.rgb_bright_row)

        self.rgb_speed_row = _spin_row("Effect speed", "", 1, 100, 5)
        self.rgb_speed_row.connect("notify::value", self._on_rgb_ui_changed)
        fx_grp.add(self.rgb_speed_row)

        controls_col.append(fx_grp)
        preview_row.append(controls_col)
        page.append(preview_row)
        return page

    # ---------------------------------------------------------- 2. Settings
    def _build_settings_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        page.append(Gtk.Label(label="Settings", xalign=0.0, css_classes=["cobalt-page-title"]))

        # Layout & Appearance
        ui_grp = Adw.PreferencesGroup(title="Appearance and layout")

        self.nav_layout_row = _combo_row("Navigation bar", "", ["Sidebar", "Top bar"])
        self.nav_layout_row.connect("notify::selected", self._on_theme_ui_changed)
        ui_grp.add(self.nav_layout_row)

        self.show_adv_tab_sw = _switch_row("Show Advanced tab", "Timing limits, keyboard integration, schedules, and Anti-AFK")
        self.show_adv_tab_sw.connect("notify::active", self._on_theme_ui_changed)
        ui_grp.add(self.show_adv_tab_sw)

        self.show_macros_tab_sw = _switch_row("Show Macros tab", "Record and edit multi-step mouse and keyboard scripts")
        self.show_macros_tab_sw.connect("notify::active", self._on_theme_ui_changed)
        ui_grp.add(self.show_macros_tab_sw)

        self.accent_row = _combo_row("Accent color", "", [v["label"] for v in ACCENT_PRESETS.values()])
        self.accent_row.connect("notify::selected", self._on_theme_ui_changed)
        ui_grp.add(self.accent_row)

        custom_row = Adw.ActionRow(title="Custom accent override")
        cbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        self.use_custom_accent_sw = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.use_custom_accent_sw.connect("notify::active", self._on_theme_ui_changed)
        self.custom_accent_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.custom_accent_btn.connect("notify::rgba", self._on_theme_ui_changed)
        cbox.append(self.use_custom_accent_sw)
        cbox.append(self.custom_accent_btn)
        custom_row.add_suffix(cbox)
        ui_grp.add(custom_row)

        self.density_row = _combo_row("Density", "", ["Comfortable", "Compact"])
        self.density_row.connect("notify::selected", self._on_theme_ui_changed)
        ui_grp.add(self.density_row)

        self.radius_row = _spin_row("Corner radius (px)", "", 6, 16, 1)
        self.radius_row.connect("notify::value", self._on_theme_ui_changed)
        ui_grp.add(self.radius_row)

        self.opacity_row = _spin_row("Window opacity", "", 0.75, 1.0, 0.05, digits=2)
        self.opacity_row.connect("notify::value", self._on_theme_ui_changed)
        ui_grp.add(self.opacity_row)

        audio_row = Adw.ActionRow(title="Audio cues", subtitle="Soft chime on start, pause, and stop")
        abox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        self.audio_sw = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.audio_sw.connect("notify::active", self._on_theme_ui_changed)
        test_b = Gtk.Button(label="Test", css_classes=["subtle-btn"])
        test_b.connect("clicked", lambda *_: self._test_audio())
        abox.append(self.audio_sw)
        abox.append(test_b)
        audio_row.add_suffix(abox)
        ui_grp.add(audio_row)
        page.append(ui_grp)

        # Profiles
        prof_grp = Adw.PreferencesGroup(title="Profiles")
        self.prof_name_row = _entry_row("Profile name")
        prof_grp.add(self.prof_name_row)
        self.prof_desc_row = _entry_row("Description")
        prof_grp.add(self.prof_desc_row)

        p_act = Adw.ActionRow(title="Manage profiles")
        pbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        save_p = Gtk.Button(label="Save", css_classes=["primary-action"])
        save_p.connect("clicked", self._on_save_profile)
        exp_p = Gtk.Button(label="Export", css_classes=["subtle-btn"])
        exp_p.connect("clicked", self._on_export_profile)
        imp_p = Gtk.Button(label="Import", css_classes=["subtle-btn"])
        imp_p.connect("clicked", self._on_import_profile)
        for b in (save_p, exp_p, imp_p):
            pbox.append(b)
        p_act.add_suffix(pbox)
        prof_grp.add(p_act)
        page.append(prof_grp)

        self.profiles_grp = Adw.PreferencesGroup(title="Saved profiles")
        self._profile_rows: list[Adw.ActionRow] = []
        page.append(self.profiles_grp)

        # System & Diagnostics
        sys_grp = Adw.PreferencesGroup(title="Arch Linux system")
        self.backend_row = _combo_row(
            "Input backend",
            "Auto uses native uinput on Wayland and X11",
            ["Auto", "uinput", "ydotool", "xdotool", "Simulation"],
        )
        self.backend_row.connect("notify::selected", self._on_clicker_ui_changed)
        sys_grp.add(self.backend_row)

        self.hk_status_row = Adw.ActionRow(title="Global hotkeys", subtitle="Starting...")
        recheck_b = Gtk.Button(label="Recheck", css_classes=["subtle-btn"], valign=Gtk.Align.CENTER)
        recheck_b.connect("clicked", lambda *_: self._refresh_diagnostics())
        self.hk_status_row.add_suffix(recheck_b)
        sys_grp.add(self.hk_status_row)
        page.append(sys_grp)

        self.diag_grp = Adw.PreferencesGroup(title="Diagnostics")
        self._diag_rows: list[Adw.ActionRow] = []
        page.append(self.diag_grp)

        self._refresh_profiles_list()
        return page

    # ----------------------------------------------------------- 3. Updates
    def _build_updates_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        t_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        t_col.append(Gtk.Label(label="Updates", xalign=0.0, css_classes=["cobalt-page-title"]))
        self.upd_status_lbl = Gtk.Label(
            label=f"Installed version {__version__} ({self.updater.detect_install_mode()})",
            xalign=0.0,
            css_classes=["cobalt-muted"],
        )
        t_col.append(self.upd_status_lbl)

        self.upd_check_btn = Gtk.Button(label="Check", css_classes=["subtle-btn"], valign=Gtk.Align.CENTER)
        self.upd_check_btn.connect("clicked", lambda *_: self._check_for_updates(silent=False))

        self.upd_now_btn = Gtk.Button(label="Update now", css_classes=["primary-action"], valign=Gtk.Align.CENTER)
        self.upd_now_btn.connect("clicked", lambda *_: self._run_auto_update())

        self.upd_restart_btn = Gtk.Button(label="Restart app", css_classes=["primary-action"], valign=Gtk.Align.CENTER)
        self.upd_restart_btn.set_visible(False)
        self.upd_restart_btn.connect("clicked", lambda *_: self._restart_app())

        for w in (t_col, self.upd_check_btn, self.upd_now_btn, self.upd_restart_btn):
            head.append(w)
        page.append(head)

        status_grp = Adw.PreferencesGroup(title="Status")
        self.upd_banner_row = Adw.ActionRow(
            title=f"CobaltClick {__version__}",
            subtitle="Click Check to look for newer versions on GitHub.",
        )
        status_grp.add(self.upd_banner_row)
        page.append(status_grp)

        cl_grp = Adw.PreferencesGroup(title="Changelog")
        self.changelog_lbl = Gtk.Label(
            label=self.updater.local_changelog(),
            xalign=0.0,
            wrap=True,
            selectable=True,
            css_classes=["cobalt-muted"],
        )
        self.changelog_lbl.set_margin_top(6)
        cl_grp.add(self.changelog_lbl)
        page.append(cl_grp)

        self.commits_grp = Adw.PreferencesGroup(title="Recent GitHub changes")
        self._commit_rows: list[Adw.ActionRow] = []
        page.append(self.commits_grp)
        return page

    # ---------------------------------------------------------- 4. Advanced
    def _build_advanced_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        page.append(Gtk.Label(label="Advanced", xalign=0.0, css_classes=["cobalt-page-title"]))

        # Timing & Limits
        lim_grp = Adw.PreferencesGroup(title="Timing and stop limits")

        self.rate_mode_row = _combo_row("Speed mode", "", ["Clicks per second", "Time interval"])
        self.rate_mode_row.connect("notify::selected", self._on_clicker_ui_changed)
        lim_grp.add(self.rate_mode_row)

        self.adv_interval_row = Adw.ActionRow(title="Time interval")
        ibox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        self.int_h = Gtk.SpinButton.new_with_range(0, 24, 1)
        self.int_m = Gtk.SpinButton.new_with_range(0, 59, 1)
        self.int_s = Gtk.SpinButton.new_with_range(0, 59, 1)
        self.int_ms = Gtk.SpinButton.new_with_range(0, 999, 5)
        for lbl_t, sp in [("h", self.int_h), ("m", self.int_m), ("s", self.int_s), ("ms", self.int_ms)]:
            sp.set_width_chars(3)
            sp.connect("value-changed", self._on_clicker_ui_changed)
            ibox.append(sp)
            ibox.append(Gtk.Label(label=lbl_t, css_classes=["cobalt-muted"]))
        self.adv_interval_row.add_suffix(ibox)
        lim_grp.add(self.adv_interval_row)

        self.hold_dur_row = _spin_row("Click hold time (ms)", "How long the button stays pressed per click", 1, 500, 1)
        self.hold_dur_row.connect("notify::value", self._on_clicker_ui_changed)
        lim_grp.add(self.hold_dur_row)

        self.start_delay_row = _spin_row("Start delay (sec)", "Wait before clicking begins", 0.0, 60.0, 0.5, digits=1)
        self.start_delay_row.connect("notify::value", self._on_clicker_ui_changed)
        lim_grp.add(self.start_delay_row)

        self.repeat_mode_row = _combo_row("Auto-stop rule", "", ["Run until stopped", "Stop after click count", "Stop after duration"])
        self.repeat_mode_row.connect("notify::selected", self._on_clicker_ui_changed)
        lim_grp.add(self.repeat_mode_row)

        self.repeat_count_row = _spin_row("Maximum clicks", "", 1, 1000000, 10)
        self.repeat_count_row.connect("notify::value", self._on_clicker_ui_changed)
        lim_grp.add(self.repeat_count_row)

        self.repeat_dur_row = _spin_row("Maximum duration (sec)", "", 1.0, 86400.0, 5.0, digits=1)
        self.repeat_dur_row.connect("notify::value", self._on_clicker_ui_changed)
        lim_grp.add(self.repeat_dur_row)

        key_labels = [lbl for _, lbl in COMMON_KEYS]
        pause_row = Adw.ActionRow(title="Pause and resume key")
        pbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        self.pause_key_dd = Gtk.DropDown.new_from_strings(key_labels)
        self.pause_key_dd.connect("notify::selected", self._on_hotkey_dd_changed)
        self.bind_pause_btn = Gtk.Button(label="Bind", css_classes=["subtle-btn"])
        self.bind_pause_btn.connect("clicked", lambda *_: self._start_key_capture("pause"))
        pbox.append(self.pause_key_dd)
        pbox.append(self.bind_pause_btn)
        pause_row.add_suffix(pbox)
        lim_grp.add(pause_row)

        kill_row = Adw.ActionRow(title="Emergency stop key")
        kbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        self.stop_key_dd = Gtk.DropDown.new_from_strings(key_labels)
        self.stop_key_dd.connect("notify::selected", self._on_hotkey_dd_changed)
        self.bind_stop_btn = Gtk.Button(label="Bind", css_classes=["subtle-btn"])
        self.bind_stop_btn.connect("clicked", lambda *_: self._start_key_capture("stop"))
        kbox.append(self.stop_key_dd)
        kbox.append(self.bind_stop_btn)
        kill_row.add_suffix(kbox)
        lim_grp.add(kill_row)

        self.failsafe_sw = _switch_row("Top-left corner failsafe", "Move cursor to top-left corner to stop immediately")
        self.failsafe_sw.connect("notify::active", self._on_clicker_ui_changed)
        lim_grp.add(self.failsafe_sw)
        page.append(lim_grp)

        # Keyboard integration
        kb_grp = Adw.PreferencesGroup(title="Keyboard integration")
        self.kb_mode_row = _combo_row("Keyboard mode", "", ["Mouse only", "Mouse and keystroke", "Keyboard only"])
        self.kb_mode_row.connect("notify::selected", self._on_clicker_ui_changed)
        kb_grp.add(self.kb_mode_row)

        self.kb_combo_row = _entry_row("Key or shortcut (for example Space or Ctrl+R)")
        self.kb_combo_row.connect("changed", self._on_clicker_ui_changed)
        kb_grp.add(self.kb_combo_row)

        self.kb_every_row = _spin_row("Press every N clicks", "", 1, 500, 1)
        self.kb_every_row.connect("notify::value", self._on_clicker_ui_changed)
        kb_grp.add(self.kb_every_row)
        page.append(kb_grp)

        # Humanization & Patterns
        hum_grp = Adw.PreferencesGroup(title="Humanization and patterns")
        self.rand_sw = _switch_row("Humanize speed", "Adds slight random variation to click timing")
        self.rand_sw.connect("notify::active", self._on_clicker_ui_changed)
        hum_grp.add(self.rand_sw)

        self.jitter_dist_row = _combo_row("Variation style", "", ["Gaussian (natural)", "Uniform"])
        self.jitter_dist_row.connect("notify::selected", self._on_clicker_ui_changed)
        hum_grp.add(self.jitter_dist_row)

        self.jitter_row = _spin_row("Timing variation (%)", "", 0.0, 60.0, 1.0, digits=1)
        self.jitter_row.connect("notify::value", self._on_clicker_ui_changed)
        hum_grp.add(self.jitter_row)

        self.hold_var_row = _spin_row("Hold variation (ms)", "", 0.0, 50.0, 1.0, digits=1)
        self.hold_var_row.connect("notify::value", self._on_clicker_ui_changed)
        hum_grp.add(self.hold_var_row)

        self.drift_sw = _switch_row("Micro cursor drift", "Small hand-like cursor movement between clicks")
        self.drift_sw.connect("notify::active", self._on_clicker_ui_changed)
        hum_grp.add(self.drift_sw)

        self.drift_px_row = _spin_row("Drift radius (px)", "", 1, 15, 1)
        self.drift_px_row.connect("notify::value", self._on_clicker_ui_changed)
        hum_grp.add(self.drift_px_row)

        self.coord_jitter_row = _spin_row("Fixed target spread (px)", "Random offset around fixed coordinates", 0, 50, 1)
        self.coord_jitter_row.connect("notify::value", self._on_clicker_ui_changed)
        hum_grp.add(self.coord_jitter_row)

        self.pattern_row = _combo_row("Click pattern", "", ["Steady", "Burst stream", "Butterfly rhythm", "Multi-point sequence"])
        self.pattern_row.connect("notify::selected", self._on_clicker_ui_changed)
        hum_grp.add(self.pattern_row)

        self.burst_clicks_row = _spin_row("Clicks per stream burst", "", 2, 100, 1)
        self.burst_clicks_row.connect("notify::value", self._on_clicker_ui_changed)
        hum_grp.add(self.burst_clicks_row)

        self.burst_pause_row = _spin_row("Pause between bursts (ms)", "", 20, 10000, 25)
        self.burst_pause_row.connect("notify::value", self._on_clicker_ui_changed)
        hum_grp.add(self.burst_pause_row)

        self.pos_mode_row = _combo_row("Target location", "", ["Follow cursor", "Fixed coordinates"])
        self.pos_mode_row.connect("notify::selected", self._on_clicker_ui_changed)
        hum_grp.add(self.pos_mode_row)

        self.adv_coords_row = Adw.ActionRow(title="Fixed position")
        fc = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        self.fixed_x_spin = Gtk.SpinButton.new_with_range(0, 7680, 10)
        self.fixed_y_spin = Gtk.SpinButton.new_with_range(0, 4320, 10)
        self.fixed_x_spin.connect("value-changed", self._on_clicker_ui_changed)
        self.fixed_y_spin.connect("value-changed", self._on_clicker_ui_changed)
        pick_b = Gtk.Button(label="Pick", css_classes=["subtle-btn"])
        pick_b.connect("clicked", lambda *_: self._pick_cursor_into(self.fixed_x_spin, self.fixed_y_spin, pick_b))
        fc.append(Gtk.Label(label="X", css_classes=["cobalt-muted"]))
        fc.append(self.fixed_x_spin)
        fc.append(Gtk.Label(label="Y", css_classes=["cobalt-muted"]))
        fc.append(self.fixed_y_spin)
        fc.append(pick_b)
        self.adv_coords_row.add_suffix(fc)
        hum_grp.add(self.adv_coords_row)
        page.append(hum_grp)

        # Sequence targets
        self.seq_grp = Adw.PreferencesGroup(title="Multi-point sequence targets")
        seq_add = Adw.ActionRow(title="Add target")
        sbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        self.seq_x = Gtk.SpinButton.new_with_range(0, 7680, 10)
        self.seq_x.set_value(960)
        self.seq_y = Gtk.SpinButton.new_with_range(0, 4320, 10)
        self.seq_y.set_value(540)
        self.seq_delay = Gtk.SpinButton.new_with_range(10, 30000, 25)
        self.seq_delay.set_value(150)
        self.seq_btn_dd = Gtk.DropDown.new_from_strings(["left", "right", "middle"])
        add_pt = Gtk.Button(label="Add", css_classes=["subtle-btn"])
        add_pt.connect("clicked", self._on_add_sequence_point)
        clr_pt = Gtk.Button(label="Clear", css_classes=["subtle-btn"])
        clr_pt.connect("clicked", self._on_clear_sequence_points)
        for w in (self.seq_x, self.seq_y, self.seq_delay, self.seq_btn_dd, add_pt, clr_pt):
            sbox.append(w)
        seq_add.add_suffix(sbox)
        self.seq_grp.add(seq_add)
        self._seq_rows: list[Adw.ActionRow] = []
        page.append(self.seq_grp)

        # Schedule & Anti-AFK
        sched_grp = Adw.PreferencesGroup(title="Schedule")
        self.sched_sw = _switch_row("Enable schedule", "Start and stop automatically at set times")
        self.sched_sw.connect("notify::active", self._on_clicker_ui_changed)
        sched_grp.add(self.sched_sw)

        self.sched_start_row = _entry_row("Start time (HH:MM)", "09:00")
        self.sched_start_row.connect("changed", self._on_clicker_ui_changed)
        sched_grp.add(self.sched_start_row)

        self.sched_stop_row = _entry_row("Stop time (HH:MM)", "10:00")
        self.sched_stop_row.connect("changed", self._on_clicker_ui_changed)
        sched_grp.add(self.sched_stop_row)

        self.sched_daily_sw = _switch_row("Repeat daily", "When off, schedule runs once and turns off")
        self.sched_daily_sw.connect("notify::active", self._on_clicker_ui_changed)
        sched_grp.add(self.sched_daily_sw)

        self.sched_status_row = Adw.ActionRow(title="Schedule status", subtitle="Inactive")
        sched_grp.add(self.sched_status_row)
        page.append(sched_grp)

        afk_grp = Adw.PreferencesGroup(title="Anti-AFK")
        self.afk_sw = _switch_row("Enable Anti-AFK", "Prevents idle timeouts in the background")
        self.afk_sw.connect("notify::active", self._on_clicker_ui_changed)
        afk_grp.add(self.afk_sw)

        self.afk_int_row = _spin_row("Interval (seconds)", "", 5, 600, 5)
        self.afk_int_row.connect("notify::value", self._on_clicker_ui_changed)
        afk_grp.add(self.afk_int_row)

        self.afk_wiggle_sw = _switch_row("Micro cursor wiggle")
        self.afk_wiggle_sw.connect("notify::active", self._on_clicker_ui_changed)
        afk_grp.add(self.afk_wiggle_sw)

        self.afk_key_sw = _switch_row("Tap key")
        self.afk_key_sw.connect("notify::active", self._on_clicker_ui_changed)
        afk_grp.add(self.afk_key_sw)

        self.afk_key_row = _entry_row("Key name", "KEY_LEFTSHIFT")
        self.afk_key_row.connect("changed", self._on_clicker_ui_changed)
        afk_grp.add(self.afk_key_row)
        page.append(afk_grp)
        return page

    # ------------------------------------------------------------ 5. Macros
    def _build_macro_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        t_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        t_col.append(Gtk.Label(label="Macros", xalign=0.0, css_classes=["cobalt-page-title"]))
        self.macro_status_lbl = Gtk.Label(label="Record live actions or add steps manually.", xalign=0.0, css_classes=["cobalt-muted"])
        t_col.append(self.macro_status_lbl)

        self.rec_btn = Gtk.Button(label="Record", css_classes=["subtle-btn"], valign=Gtk.Align.CENTER)
        self.rec_btn.connect("clicked", self._on_toggle_record_macro)

        self.play_macro_btn = Gtk.Button(label="Play", css_classes=["primary-action"], valign=Gtk.Align.CENTER)
        self.play_macro_btn.connect("clicked", self._on_play_macro)

        for w in (t_col, self.rec_btn, self.play_macro_btn):
            head.append(w)
        page.append(head)

        m_grp = Adw.PreferencesGroup(title="Macro settings")
        self.macro_name_row = _entry_row("Macro name", "Quick macro")
        m_grp.add(self.macro_name_row)

        self.macro_speed_row = _spin_row("Playback speed", "", 0.25, 4.0, 0.25, digits=2)
        self.macro_speed_row.set_value(1.0)
        m_grp.add(self.macro_speed_row)

        self.macro_loops_row = _spin_row("Loops (0 for infinite)", "", 0, 10000, 1)
        self.macro_loops_row.set_value(1)
        m_grp.add(self.macro_loops_row)

        self.rec_moves_sw = _switch_row("Record cursor movement")
        self.rec_moves_sw.set_active(True)
        m_grp.add(self.rec_moves_sw)

        io_row = Adw.ActionRow(title="File actions")
        iobox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        for lbl, cb in [
            ("Save", self._on_save_macro),
            ("Export", self._on_export_macro),
            ("Import", self._on_import_macro),
            ("Clear", self._on_clear_macro),
        ]:
            b = Gtk.Button(label=lbl, css_classes=["subtle-btn"])
            b.connect("clicked", cb)
            iobox.append(b)
        io_row.add_suffix(iobox)
        m_grp.add(io_row)
        page.append(m_grp)

        add_grp = Adw.PreferencesGroup(title="Insert step")
        add_row = Adw.ActionRow(title="Step")
        sbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        self.m_action_dd = Gtk.DropDown.new_from_strings(["click", "move_abs", "move_rel", "scroll", "key", "combo", "delay"])
        self.m_btn_dd = Gtk.DropDown.new_from_strings(["left", "right", "middle", "side1", "side2"])
        self.m_key_entry = Gtk.Entry(text="Space")
        self.m_key_entry.set_width_chars(8)
        self.m_x_spin = Gtk.SpinButton.new_with_range(-4000, 7680, 10)
        self.m_y_spin = Gtk.SpinButton.new_with_range(-4000, 4320, 10)
        self.m_delay_spin = Gtk.SpinButton.new_with_range(5, 60000, 25)
        self.m_delay_spin.set_value(100)
        add_st = Gtk.Button(label="Add", css_classes=["primary-action"])
        add_st.connect("clicked", self._on_add_macro_step)
        for w in (self.m_action_dd, self.m_btn_dd, self.m_key_entry, self.m_delay_spin, add_st):
            sbox.append(w)
        add_row.add_suffix(sbox)
        add_grp.add(add_row)
        page.append(add_grp)

        self.macro_steps_grp = Adw.PreferencesGroup(title="Timeline")
        self._macro_step_rows: list[Adw.ActionRow] = []
        page.append(self.macro_steps_grp)

        self.saved_macros_grp = Adw.PreferencesGroup(title="Saved macros")
        self._saved_macro_rows: list[Adw.ActionRow] = []
        page.append(self.saved_macros_grp)

        self._refresh_macro_steps_ui()
        return page

    # -------------------------------------------------------- UI <-> Model Sync
    def _load_profile_into_ui(self, prof: Profile) -> None:
        self._syncing_ui = True
        try:
            c = prof.clicker
            r = prof.rgb
            t = self.store.theme

            self.header_profile_lbl.set_text(f"Profile: {prof.name}")
            self.prof_name_row.set_text(prof.name)
            self.prof_desc_row.set_text(prof.description)

            # More window controls
            self.gaming_sw.set_active(c.gaming_mode_enabled)
            bkeys = [k for k, _ in BURST_KEYS]
            self.gaming_key_dd.set_selected(bkeys.index(c.gaming_trigger_key) if c.gaming_trigger_key in bkeys else 2)
            self.gaming_count_spin.set_value(c.gaming_clicks_per_press)
            gout = ["left", "right", "middle"]
            self.gaming_out_row.set_selected(gout.index(c.gaming_output_button) if c.gaming_output_button in gout else 0)
            self.gaming_delay_row.set_value(c.gaming_delay_ms)

            self.cps_row.set_value(c.cps)
            btn_keys = [k for k, _ in CLICK_BUTTONS]
            cur_btn = _norm_button(c.button)
            self.button_row.set_selected(btn_keys.index(cur_btn) if cur_btn in btn_keys else 0)
            ct = ["single", "double", "triple", "hold"]
            self.click_type_row.set_selected(ct.index(c.click_type) if c.click_type in ct else 0)
            self.activation_row.set_selected(0 if c.activation_mode == "toggle" else 1)

            ckeys = [k for k, _ in COMMON_KEYS]
            self.trigger_key_dd.set_selected(ckeys.index(c.trigger_key) if c.trigger_key in ckeys else 5)
            self.pause_key_dd.set_selected(ckeys.index(c.pause_key) if c.pause_key in ckeys else 6)
            self.stop_key_dd.set_selected(ckeys.index(c.emergency_stop_key) if c.emergency_stop_key in ckeys else 7)

            # Advanced
            self.rate_mode_row.set_selected(0 if c.rate_mode == "cps" else 1)
            self.int_h.set_value(c.interval_hours)
            self.int_m.set_value(c.interval_minutes)
            self.int_s.set_value(c.interval_seconds)
            self.int_ms.set_value(c.interval_ms)
            self.hold_dur_row.set_value(c.hold_duration_ms)
            self.start_delay_row.set_value(c.start_delay_sec)

            rep = ["infinite", "count", "duration"]
            self.repeat_mode_row.set_selected(rep.index(c.repeat_mode) if c.repeat_mode in rep else 0)
            self.repeat_count_row.set_value(c.repeat_count)
            self.repeat_dur_row.set_value(c.repeat_duration_sec)
            self.failsafe_sw.set_active(c.corner_failsafe)

            kb = ["none", "with_click", "key_only"]
            self.kb_mode_row.set_selected(kb.index(c.keyboard_mode) if c.keyboard_mode in kb else 0)
            self.kb_combo_row.set_text(c.keyboard_combo)
            self.kb_every_row.set_value(c.keyboard_every_n)

            self.rand_sw.set_active(c.randomize_enabled)
            self.jitter_dist_row.set_selected(0 if c.jitter_distribution == "gaussian" else 1)
            self.jitter_row.set_value(c.jitter_percent)
            self.hold_var_row.set_value(c.hold_variance_ms)
            self.drift_sw.set_active(c.micro_drift_enabled)
            self.drift_px_row.set_value(c.micro_drift_px)
            self.coord_jitter_row.set_value(c.coord_jitter_px)

            pat = ["steady", "burst", "butterfly", "sequence"]
            self.pattern_row.set_selected(pat.index(c.pattern_mode) if c.pattern_mode in pat else 0)
            self.burst_clicks_row.set_value(c.burst_clicks)
            self.burst_pause_row.set_value(c.burst_pause_ms)
            self.pos_mode_row.set_selected(0 if c.position_mode == "cursor" else 1)
            self.fixed_x_spin.set_value(c.fixed_x)
            self.fixed_y_spin.set_value(c.fixed_y)

            self.sched_sw.set_active(c.schedule_enabled)
            self.sched_start_row.set_text(c.schedule_start)
            self.sched_stop_row.set_text(c.schedule_stop)
            self.sched_daily_sw.set_active(c.schedule_daily)

            self.afk_sw.set_active(c.afk_enabled)
            self.afk_int_row.set_value(c.afk_interval_sec)
            self.afk_wiggle_sw.set_active(c.afk_wiggle)
            self.afk_key_sw.set_active(c.afk_key_enabled)
            self.afk_key_row.set_text(c.afk_key)

            be = ["auto", "uinput", "ydotool", "xdotool", "dryrun"]
            self.backend_row.set_selected(be.index(c.backend) if c.backend in be else 0)

            # RGB
            self.rgb_enable_sw.set_active(r.enabled)
            rm = ["static", "breathing", "cycle", "reactive_state", "click_pulse", "off"]
            self.rgb_mode_row.set_selected(rm.index(r.mode) if r.mode in rm else 0)
            self.rgb_sync_sw.set_active(r.sync_with_clicker)
            self.rgb_primary_btn.set_rgba(_rgba_from_hex(r.primary_color))
            self.rgb_active_btn.set_rgba(_rgba_from_hex(r.active_color))
            self.rgb_secondary_btn.set_rgba(_rgba_from_hex(r.secondary_color))
            self.rgb_bright_row.set_value(r.brightness)
            self.rgb_speed_row.set_value(r.speed)

            # Theme
            self.nav_layout_row.set_selected(1 if t.nav_layout == "topbar" else 0)
            self.show_adv_tab_sw.set_active(t.show_advanced_tab)
            self.show_macros_tab_sw.set_active(t.show_macros_tab)
            pkeys = list(ACCENT_PRESETS.keys())
            self.accent_row.set_selected(pkeys.index(t.accent_preset) if t.accent_preset in pkeys else 0)
            self.use_custom_accent_sw.set_active(t.use_custom_accent)
            self.custom_accent_btn.set_rgba(_rgba_from_hex(t.custom_accent))
            self.density_row.set_selected(0 if t.density == "comfortable" else 1)
            self.radius_row.set_value(t.corner_radius)
            self.opacity_row.set_value(t.window_opacity)
            self.audio_sw.set_active(t.sound_feedback)

            self._refresh_sequence_list()
            self._update_conditional_visibility()
        finally:
            self._syncing_ui = False

    def _update_conditional_visibility(self) -> None:
        is_cps = self.rate_mode_row.get_selected() == 0
        self.cps_row.set_visible(is_cps)
        self.adv_interval_row.set_visible(not is_cps)

        rep = self.repeat_mode_row.get_selected()
        self.repeat_count_row.set_visible(rep == 1)
        self.repeat_dur_row.set_visible(rep == 2)

        kb = self.kb_mode_row.get_selected()
        self.kb_combo_row.set_visible(kb > 0)
        self.kb_every_row.set_visible(kb == 1)

        is_burst = self.pattern_row.get_selected() == 1
        self.burst_clicks_row.set_visible(is_burst)
        self.burst_pause_row.set_visible(is_burst)
        self.adv_coords_row.set_visible(self.pos_mode_row.get_selected() == 1)

    def _on_clicker_ui_changed(self, *_args) -> None:
        if self._syncing_ui:
            return
        c = self.profile.clicker
        c.gaming_mode_enabled = self.gaming_sw.get_active()
        c.gaming_clicks_per_press = int(self.gaming_count_spin.get_value())
        c.gaming_output_button = ["left", "right", "middle"][self.gaming_out_row.get_selected()]
        c.gaming_delay_ms = float(self.gaming_delay_row.get_value())

        c.rate_mode = "cps" if self.rate_mode_row.get_selected() == 0 else "interval"
        c.cps = float(self.cps_row.get_value())
        c.interval_hours = int(self.int_h.get_value())
        c.interval_minutes = int(self.int_m.get_value())
        c.interval_seconds = int(self.int_s.get_value())
        c.interval_ms = float(self.int_ms.get_value())

        c.button = CLICK_BUTTONS[self.button_row.get_selected()][0]
        c.click_type = ["single", "double", "triple", "hold"][self.click_type_row.get_selected()]
        c.hold_duration_ms = float(self.hold_dur_row.get_value())
        c.start_delay_sec = float(self.start_delay_row.get_value())
        c.activation_mode = "toggle" if self.activation_row.get_selected() == 0 else "hold"

        c.repeat_mode = ["infinite", "count", "duration"][self.repeat_mode_row.get_selected()]
        c.repeat_count = int(self.repeat_count_row.get_value())
        c.repeat_duration_sec = float(self.repeat_dur_row.get_value())
        c.corner_failsafe = self.failsafe_sw.get_active()

        c.keyboard_mode = ["none", "with_click", "key_only"][self.kb_mode_row.get_selected()]
        c.keyboard_combo = self.kb_combo_row.get_text().strip()
        c.keyboard_every_n = int(self.kb_every_row.get_value())

        c.randomize_enabled = self.rand_sw.get_active()
        c.jitter_distribution = "gaussian" if self.jitter_dist_row.get_selected() == 0 else "uniform"
        c.jitter_percent = float(self.jitter_row.get_value())
        c.hold_variance_ms = float(self.hold_var_row.get_value())
        c.micro_drift_enabled = self.drift_sw.get_active()
        c.micro_drift_px = int(self.drift_px_row.get_value())
        c.coord_jitter_px = int(self.coord_jitter_row.get_value())

        c.pattern_mode = ["steady", "burst", "butterfly", "sequence"][self.pattern_row.get_selected()]
        c.burst_clicks = int(self.burst_clicks_row.get_value())
        c.burst_pause_ms = float(self.burst_pause_row.get_value())
        c.position_mode = "cursor" if self.pos_mode_row.get_selected() == 0 else "fixed"
        c.fixed_x = int(self.fixed_x_spin.get_value())
        c.fixed_y = int(self.fixed_y_spin.get_value())

        c.schedule_enabled = self.sched_sw.get_active()
        c.schedule_start = self.sched_start_row.get_text().strip()
        c.schedule_stop = self.sched_stop_row.get_text().strip()
        c.schedule_daily = self.sched_daily_sw.get_active()

        c.afk_enabled = self.afk_sw.get_active()
        c.afk_interval_sec = int(self.afk_int_row.get_value())
        c.afk_wiggle = self.afk_wiggle_sw.get_active()
        c.afk_key_enabled = self.afk_key_sw.get_active()
        c.afk_key = self.afk_key_row.get_text().strip()

        c.backend = ["auto", "uinput", "ydotool", "xdotool", "dryrun"][self.backend_row.get_selected()]

        self._update_conditional_visibility()
        self.engine.update_config(c)
        self._sync_hotkeys()
        self.sb_backend_lbl.set_text(self.engine.backend_name)
        self.store.save_profile(self.profile)
        if self.hud_window is not None:
            self.hud_window.sync_from_profile()

    def _sync_hotkeys(self) -> None:
        c = self.profile.clicker
        self.hotkeys.set_hotkeys(
            c.trigger_key,
            c.emergency_stop_key,
            c.pause_key,
            c.gaming_trigger_key,
            gaming_enabled=c.gaming_mode_enabled,
        )

    def _on_hotkey_dd_changed(self, *_args) -> None:
        if self._syncing_ui:
            return
        self.profile.clicker.trigger_key = COMMON_KEYS[self.trigger_key_dd.get_selected()][0]
        self.profile.clicker.pause_key = COMMON_KEYS[self.pause_key_dd.get_selected()][0]
        self.profile.clicker.emergency_stop_key = COMMON_KEYS[self.stop_key_dd.get_selected()][0]
        self.profile.clicker.gaming_trigger_key = BURST_KEYS[self.gaming_key_dd.get_selected()][0]
        self._sync_hotkeys()
        self.store.save_profile(self.profile)
        if self.hud_window is not None:
            self.hud_window.sync_from_profile()

    def _start_key_capture(self, which: str) -> None:
        if not self.hotkeys.available:
            return
        btn = {
            "trigger": self.bind_trigger_btn,
            "pause": self.bind_pause_btn,
            "stop": self.bind_stop_btn,
            "gaming": self.bind_gaming_btn,
        }[which]
        btn.set_label("Press...")
        self.hotkeys.capture_next_key(lambda code_name: GLib.idle_add(self._finish_key_capture, which, code_name))

    def _finish_key_capture(self, which: str, code_name: str) -> bool:
        ckeys = [k for k, _ in COMMON_KEYS]
        bkeys = [k for k, _ in BURST_KEYS]
        self._syncing_ui = True
        try:
            if which == "trigger":
                self.profile.clicker.trigger_key = code_name
                self.bind_trigger_btn.set_label("Bind")
                if code_name in ckeys:
                    self.trigger_key_dd.set_selected(ckeys.index(code_name))
            elif which == "pause":
                self.profile.clicker.pause_key = code_name
                self.bind_pause_btn.set_label("Bind")
                if code_name in ckeys:
                    self.pause_key_dd.set_selected(ckeys.index(code_name))
            elif which == "gaming":
                self.profile.clicker.gaming_trigger_key = code_name
                self.bind_gaming_btn.set_label("Bind")
                if code_name in bkeys:
                    self.gaming_key_dd.set_selected(bkeys.index(code_name))
            else:
                self.profile.clicker.emergency_stop_key = code_name
                self.bind_stop_btn.set_label("Bind")
                if code_name in ckeys:
                    self.stop_key_dd.set_selected(ckeys.index(code_name))
        finally:
            self._syncing_ui = False
        self._sync_hotkeys()
        self.store.save_profile(self.profile)
        if self.hud_window is not None:
            self.hud_window.sync_from_profile()
        return False

    def _pick_cursor_into(self, x_spin: Gtk.SpinButton, y_spin: Gtk.SpinButton, btn: Gtk.Button) -> None:
        orig = btn.get_label() or "Pick"
        btn.set_sensitive(False)
        btn.set_label("2s...")

        def finish() -> bool:
            pos = get_cursor_position()
            if pos is not None:
                x_spin.set_value(pos[0])
                y_spin.set_value(pos[1])
                btn.set_label(f"{pos[0]}, {pos[1]}")
            else:
                btn.set_label("N/A")
            GLib.timeout_add(1000, lambda: (btn.set_label(orig), btn.set_sensitive(True), False)[2])
            return False

        GLib.timeout_add(2000, finish)

    # ------------------------------------------------------------ Sequences
    def _on_add_sequence_point(self, *_args) -> None:
        btns = ["left", "right", "middle"]
        self.profile.clicker.sequence_points.append({
            "x": int(self.seq_x.get_value()),
            "y": int(self.seq_y.get_value()),
            "delay_ms": float(self.seq_delay.get_value()),
            "button": btns[self.seq_btn_dd.get_selected()],
            "clicks": 1,
        })
        self._refresh_sequence_list()
        self.store.save_profile(self.profile)

    def _on_clear_sequence_points(self, *_args) -> None:
        self.profile.clicker.sequence_points.clear()
        self._refresh_sequence_list()
        self.store.save_profile(self.profile)

    def _refresh_sequence_list(self) -> None:
        for row in self._seq_rows:
            self.seq_grp.remove(row)
        self._seq_rows.clear()
        for idx, pt in enumerate(self.profile.clicker.sequence_points):
            row = Adw.ActionRow(
                title=f"Target {idx + 1}",
                subtitle=f"X {pt['x']}, Y {pt['y']}, {pt['button']}, {int(pt['delay_ms'])} ms",
            )
            rm = Gtk.Button(label="Remove", css_classes=["subtle-btn"], valign=Gtk.Align.CENTER)
            rm.connect("clicked", lambda _b, i=idx: self._remove_sequence_point(i))
            row.add_suffix(rm)
            self.seq_grp.add(row)
            self._seq_rows.append(row)

    def _remove_sequence_point(self, idx: int) -> None:
        if 0 <= idx < len(self.profile.clicker.sequence_points):
            self.profile.clicker.sequence_points.pop(idx)
            self._refresh_sequence_list()
            self.store.save_profile(self.profile)

    # --------------------------------------------------------------- Macros
    def _on_toggle_record_macro(self, *_args) -> None:
        if self.recorder.recording:
            self.recorder.stop()
            self.rec_btn.set_label("Record")
            self.macro_status_lbl.set_text(f"Recorded {len(self.current_macro.steps)} steps.")
            self.audio.play("stop")
        else:
            self.current_macro.steps.clear()
            self._refresh_macro_steps_ui()
            if self.recorder.start(record_moves=self.rec_moves_sw.get_active()):
                self.rec_btn.set_label("Stop recording")
                self.macro_status_lbl.set_text("Recording input...")
                self.audio.play("start")
            else:
                self.macro_status_lbl.set_text(self.recorder.status_message)

    def _on_recorded_step_bg(self, step: MacroStep) -> None:
        self.current_macro.steps.append(step)
        GLib.idle_add(self._refresh_macro_steps_ui)

    def _on_play_macro(self, *_args) -> None:
        if self.engine.is_running:
            self.engine.stop()
            return
        if not self.current_macro.steps:
            self.macro_status_lbl.set_text("Add or record at least one step first.")
            return
        self.current_macro.name = self.macro_name_row.get_text().strip() or "Quick macro"
        self.current_macro.speed = float(self.macro_speed_row.get_value())
        self.current_macro.loops = int(self.macro_loops_row.get_value())
        self.engine.play_macro(self.current_macro)

    def _on_add_macro_step(self, *_args) -> None:
        actions = ["click", "move_abs", "move_rel", "scroll", "key", "combo", "delay"]
        btns = ["left", "right", "middle", "side1", "side2"]
        act = actions[self.m_action_dd.get_selected()]
        self.current_macro.steps.append(
            MacroStep(
                action=act,
                button=btns[self.m_btn_dd.get_selected()],
                key=self.m_key_entry.get_text().strip() or "Space",
                x=int(self.m_x_spin.get_value()),
                y=int(self.m_y_spin.get_value()),
                scroll=1 if act == "scroll" else 0,
                delay_ms=float(self.m_delay_spin.get_value()),
            )
        )
        self._refresh_macro_steps_ui()

    def _on_clear_macro(self, *_args) -> None:
        self.current_macro.steps.clear()
        self._refresh_macro_steps_ui()

    def _move_macro_step(self, idx: int, delta: int) -> None:
        new_i = idx + delta
        steps = self.current_macro.steps
        if 0 <= idx < len(steps) and 0 <= new_i < len(steps):
            steps[idx], steps[new_i] = steps[new_i], steps[idx]
            self._refresh_macro_steps_ui()

    def _del_macro_step(self, idx: int) -> None:
        if 0 <= idx < len(self.current_macro.steps):
            self.current_macro.steps.pop(idx)
            self._refresh_macro_steps_ui()

    def _refresh_macro_steps_ui(self) -> bool:
        for row in self._macro_step_rows:
            self.macro_steps_grp.remove(row)
        self._macro_step_rows.clear()
        if not self.current_macro.steps:
            row = Adw.ActionRow(title="No steps yet", subtitle="Click Record or Add above")
            self.macro_steps_grp.add(row)
            self._macro_step_rows.append(row)
            return False
        for idx, st in enumerate(self.current_macro.steps):
            row = Adw.ActionRow(title=f"Step {idx + 1}", subtitle=st.summary().replace("  →  ", ", "))
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, valign=Gtk.Align.CENTER)
            for lbl, fn in [
                ("Up", lambda _b, i=idx: self._move_macro_step(i, -1)),
                ("Down", lambda _b, i=idx: self._move_macro_step(i, 1)),
                ("Delete", lambda _b, i=idx: self._del_macro_step(i)),
            ]:
                b = Gtk.Button(label=lbl, css_classes=["subtle-btn"])
                b.connect("clicked", fn)
                box.append(b)
            row.add_suffix(box)
            self.macro_steps_grp.add(row)
            self._macro_step_rows.append(row)
        return False

    def _on_save_macro(self, *_args) -> None:
        self.current_macro.name = self.macro_name_row.get_text().strip() or "Quick macro"
        self.current_macro.speed = float(self.macro_speed_row.get_value())
        self.current_macro.loops = int(self.macro_loops_row.get_value())
        self.macro_store.save_macro(self.current_macro)
        self.macro_status_lbl.set_text(f"Saved {self.current_macro.name}.")
        self._refresh_saved_macros_list()

    def _refresh_saved_macros_list(self) -> None:
        for row in self._saved_macro_rows:
            self.saved_macros_grp.remove(row)
        self._saved_macro_rows.clear()
        names = self.macro_store.list_macros()
        if not names:
            row = Adw.ActionRow(title="No saved macros")
            self.saved_macros_grp.add(row)
            self._saved_macro_rows.append(row)
            return
        for name in names:
            row = Adw.ActionRow(title=name)
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
            lb = Gtk.Button(label="Load", css_classes=["subtle-btn"])
            lb.connect("clicked", lambda _b, mn=name: self._load_saved_macro(mn))
            db = Gtk.Button(label="Delete", css_classes=["subtle-btn"])
            db.connect("clicked", lambda _b, mn=name: (self.macro_store.delete_macro(mn), self._refresh_saved_macros_list()))
            box.append(lb)
            box.append(db)
            row.add_suffix(box)
            self.saved_macros_grp.add(row)
            self._saved_macro_rows.append(row)

    def _load_saved_macro(self, name: str) -> None:
        self.current_macro = self.macro_store.load_macro(name)
        self.macro_name_row.set_text(self.current_macro.name)
        self.macro_speed_row.set_value(self.current_macro.speed)
        self.macro_loops_row.set_value(self.current_macro.loops)
        self._refresh_macro_steps_ui()

    def _on_export_macro(self, *_args) -> None:
        dialog = Gtk.FileDialog(title="Export macro")
        dialog.set_initial_name(f"{self.current_macro.name.replace(' ', '_').lower()}.json")

        def on_done(dlg, res):
            try:
                gf = dlg.save_finish(res)
                if gf and gf.get_path():
                    Path(gf.get_path()).write_text(json.dumps(self.current_macro.to_dict(), indent=2), encoding="utf-8")
            except Exception:
                pass

        dialog.save(self, None, on_done)

    def _on_import_macro(self, *_args) -> None:
        dialog = Gtk.FileDialog(title="Import macro")

        def on_done(dlg, res):
            try:
                gf = dlg.open_finish(res)
                if gf and gf.get_path():
                    self.current_macro = MacroScript.from_dict(json.loads(Path(gf.get_path()).read_text(encoding="utf-8")))
                    self.macro_name_row.set_text(self.current_macro.name)
                    self.macro_speed_row.set_value(self.current_macro.speed)
                    self.macro_loops_row.set_value(self.current_macro.loops)
                    self._refresh_macro_steps_ui()
            except Exception:
                pass

        dialog.open(self, None, on_done)

    # --------------------------------------------------------------- RGB Sync
    def _rescan_rgb(self) -> None:
        self.rgb_status_lbl.set_text("Connecting to mouse lighting...")
        self.store.save_profile(self.profile)

        def worker() -> None:
            self.rgb_ctrl.scan_devices(self.profile.rgb)
            GLib.idle_add(self._populate_rgb_devices)

        threading.Thread(target=worker, name="CobaltRGBScan", daemon=True).start()

    def _populate_rgb_devices(self) -> bool:
        self._syncing_ui = True
        try:
            devs = self.rgb_ctrl.devices
            labels = [d.name for d in devs] if devs else ["Preview only"]
            self.rgb_device_row.set_model(Gtk.StringList.new(labels))
            if self.rgb_ctrl.active_device and devs:
                for i, d in enumerate(devs):
                    if d.id == self.rgb_ctrl.active_device.id:
                        self.rgb_device_row.set_selected(i)
                        break
            self.rgb_status_lbl.set_text(self.rgb_ctrl.status_text)
        finally:
            self._syncing_ui = False
        return False

    def _on_rgb_device_selected(self, *_args) -> None:
        if self._syncing_ui:
            return
        idx = self.rgb_device_row.get_selected()
        devs = self.rgb_ctrl.devices
        if 0 <= idx < len(devs):
            self.rgb_ctrl.select_device(devs[idx].id)
            self.profile.rgb.device_id = devs[idx].id
            self.rgb_status_lbl.set_text(self.rgb_ctrl.status_text)
            self.store.save_profile(self.profile)

    def _apply_swatch_color(self, hex_color: str) -> None:
        self.rgb_primary_btn.set_rgba(_rgba_from_hex(hex_color))
        self._on_rgb_ui_changed()

    def _on_rgb_ui_changed(self, *_args) -> None:
        if self._syncing_ui:
            return
        r = self.profile.rgb
        r.enabled = self.rgb_enable_sw.get_active()
        r.mode = ["static", "breathing", "cycle", "reactive_state", "click_pulse", "off"][self.rgb_mode_row.get_selected()]
        r.sync_with_clicker = self.rgb_sync_sw.get_active()
        r.primary_color = _hex_from_rgba(self.rgb_primary_btn.get_rgba())
        r.active_color = _hex_from_rgba(self.rgb_active_btn.get_rgba())
        r.secondary_color = _hex_from_rgba(self.rgb_secondary_btn.get_rgba())
        r.brightness = int(self.rgb_bright_row.get_value())
        r.speed = int(self.rgb_speed_row.get_value())
        self.rgb_ctrl.update_config(r)
        self.store.save_profile(self.profile)

    def _on_rgb_frame_bg(self, rgb: tuple[int, int, int], glow: float) -> None:
        GLib.idle_add(self._update_rgb_preview_ui, rgb, glow)

    def _update_rgb_preview_ui(self, rgb: tuple[int, int, int], glow: float) -> bool:
        self.mouse_preview.set_frame(rgb, glow)
        self.rgb_hex_live_lbl.set_text(rgb_to_hex(*rgb))
        return False

    # ------------------------------------------------------------ Profiles
    def _refresh_profiles_list(self) -> None:
        for row in self._profile_rows:
            self.profiles_grp.remove(row)
        self._profile_rows.clear()
        for name in self.store.list_profiles():
            prof = self.store.load_profile(name)
            sub = f"{prof.clicker.cps:.0f} clicks/s, RGB {prof.rgb.mode}"
            if prof.name == self.profile.name:
                sub = f"Active, {sub}"
            row = Adw.ActionRow(title=prof.name, subtitle=sub)
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
            lb = Gtk.Button(label="Load", css_classes=["subtle-btn"])
            lb.connect("clicked", lambda _b, pn=prof.name: self._activate_profile(pn))
            db = Gtk.Button(label="Delete", css_classes=["subtle-btn"])
            db.set_sensitive(prof.name != "Default")
            db.connect("clicked", lambda _b, pn=prof.name: self._delete_profile(pn))
            box.append(lb)
            box.append(db)
            row.add_suffix(box)
            self.profiles_grp.add(row)
            self._profile_rows.append(row)

    def _activate_profile(self, name: str) -> None:
        self.engine.stop()
        self.profile = self.store.load_profile(name)
        self.store.active_profile_name = self.profile.name
        self.store.save_settings()
        self._load_profile_into_ui(self.profile)
        self.engine.update_config(self.profile.clicker)
        self._sync_hotkeys()
        self.rgb_ctrl.update_config(self.profile.rgb)
        if self.hud_window is not None:
            self.hud_window.sync_from_profile()
        self._refresh_profiles_list()

    def _on_save_profile(self, *_args) -> None:
        name = self.prof_name_row.get_text().strip() or "Default"
        new_prof = copy.deepcopy(self.profile)
        new_prof.name = name
        new_prof.description = self.prof_desc_row.get_text().strip()
        self.store.save_profile(new_prof)
        self.profile = new_prof
        self.store.active_profile_name = name
        self.store.save_settings()
        self.header_profile_lbl.set_text(f"Profile: {name}")
        self._refresh_profiles_list()

    def _delete_profile(self, name: str) -> None:
        self.store.delete_profile(name)
        if self.profile.name == name:
            self._activate_profile("Default")
        else:
            self._refresh_profiles_list()

    def _on_export_profile(self, *_args) -> None:
        dialog = Gtk.FileDialog(title="Export profile")
        dialog.set_initial_name(f"{self.profile.name.replace(' ', '_').lower()}.json")

        def on_done(dlg, res):
            try:
                gf = dlg.save_finish(res)
                if gf and gf.get_path():
                    self.store.export_profile(self.profile, Path(gf.get_path()))
            except Exception:
                pass

        dialog.save(self, None, on_done)

    def _on_import_profile(self, *_args) -> None:
        dialog = Gtk.FileDialog(title="Import profile")

        def on_done(dlg, res):
            try:
                gf = dlg.open_finish(res)
                if gf and gf.get_path():
                    prof = self.store.import_profile(Path(gf.get_path()))
                    self._activate_profile(prof.name)
            except Exception:
                pass

        dialog.open(self, None, on_done)

    # ---------------------------------------------------------- Theme & System
    def _test_audio(self) -> None:
        prev = self.audio.enabled
        self.audio.enabled = True
        self.audio.play("start")
        self.audio.enabled = prev

    def _on_theme_ui_changed(self, *_args) -> None:
        if self._syncing_ui:
            return
        t = self.store.theme
        t.nav_layout = "topbar" if self.nav_layout_row.get_selected() == 1 else "sidebar"
        t.show_advanced_tab = self.show_adv_tab_sw.get_active()
        t.show_macros_tab = self.show_macros_tab_sw.get_active()
        t.accent_preset = list(ACCENT_PRESETS.keys())[self.accent_row.get_selected()]
        t.use_custom_accent = self.use_custom_accent_sw.get_active()
        t.custom_accent = _hex_from_rgba(self.custom_accent_btn.get_rgba())
        t.density = "comfortable" if self.density_row.get_selected() == 0 else "compact"
        t.corner_radius = int(self.radius_row.get_value())
        t.window_opacity = float(self.opacity_row.get_value())
        t.sound_feedback = self.audio_sw.get_active()
        self.audio.enabled = t.sound_feedback
        self.store.save_settings()
        self._apply_theme_to_window()
        self._apply_nav_layout()

    def _apply_theme_to_window(self) -> None:
        self.app_ref.apply_css(self.store.theme)
        self.set_opacity(self.store.theme.window_opacity)

    def _refresh_diagnostics(self) -> None:
        self.hk_status_row.set_subtitle(self.hotkeys.status_message)
        for row in self._diag_rows:
            self.diag_grp.remove(row)
        self._diag_rows.clear()
        for item in run_all_diagnostics(self.profile.rgb.openrgb_host, self.profile.rgb.openrgb_port):
            row = Adw.ActionRow(use_markup=False)
            row.set_title(item.name)
            row.set_subtitle(item.detail)
            st = Gtk.Label(label=item.status, valign=Gtk.Align.CENTER, css_classes=["diag-ok" if item.ok else "diag-warn"])
            row.add_suffix(st)
            if item.fix_cmd:
                cb = Gtk.Button(label="Copy fix", css_classes=["subtle-btn"], valign=Gtk.Align.CENTER)
                cb.connect("clicked", lambda _b, cmd=item.fix_cmd: self._copy_text(cmd))
                row.add_suffix(cb)
            self.diag_grp.add(row)
            self._diag_rows.append(row)

    def _copy_text(self, text: str) -> None:
        display = Gdk.Display.get_default()
        if display:
            display.get_clipboard().set(text)

    # -------------------------------------------------------------- Updates
    def _silent_startup_update_check(self) -> bool:
        self._check_for_updates(silent=True)
        return False

    def _check_for_updates(self, silent: bool = False) -> None:
        if not silent:
            self.upd_check_btn.set_sensitive(False)
            self.upd_banner_row.set_subtitle("Checking GitHub for updates...")

        def worker() -> None:
            res = self.updater.check()
            GLib.idle_add(self._on_update_check_done, res, silent)

        threading.Thread(target=worker, name="CobaltUpdateCheck", daemon=True).start()

    def _on_update_check_done(self, res: UpdateCheckResult, silent: bool) -> bool:
        self.upd_check_btn.set_sensitive(True)
        if res.changelog:
            self.changelog_lbl.set_text(res.changelog)
        if not res.ok:
            if not silent:
                self.upd_banner_row.set_subtitle(res.error or "Could not check for updates.")
            return False

        self.upd_status_lbl.set_text(f"Installed {res.current_version}, latest {res.remote_version} ({res.install_mode})")
        tab_lbl = "Updates (new)" if res.update_available else "Updates"
        for group in (self._sidebar_btns, self._topbar_btns):
            group["updates"].set_label(tab_lbl)

        if res.update_available:
            self.upd_banner_row.set_title(f"Update available: {res.remote_version}")
            self.upd_banner_row.set_subtitle("Click Update now to install the latest version.")
            self.upd_now_btn.set_label("Update now")
        else:
            self.upd_banner_row.set_title(f"Up to date ({res.current_version})")
            self.upd_banner_row.set_subtitle("You are running the latest version.")
            self.upd_now_btn.set_label("Reinstall")

        for row in self._commit_rows:
            self.commits_grp.remove(row)
        self._commit_rows.clear()
        for sha, date, msg in res.commits:
            row = Adw.ActionRow(title=msg, subtitle=f"{sha} on {date}")
            self.commits_grp.add(row)
            self._commit_rows.append(row)
        return False

    def _run_auto_update(self) -> None:
        self.upd_now_btn.set_sensitive(False)
        self.upd_check_btn.set_sensitive(False)
        self.upd_banner_row.set_subtitle("Downloading and installing latest update...")

        def worker() -> None:
            ok, msg = self.updater.perform_update()
            GLib.idle_add(self._on_auto_update_done, ok, msg)

        threading.Thread(target=worker, name="CobaltAutoUpdate", daemon=True).start()

    def _on_auto_update_done(self, ok: bool, msg: str) -> bool:
        self.upd_now_btn.set_sensitive(True)
        self.upd_check_btn.set_sensitive(True)
        self.upd_banner_row.set_subtitle(msg)
        if ok:
            self.upd_restart_btn.set_visible(True)
            for group in (self._sidebar_btns, self._topbar_btns):
                group["updates"].set_label("Updates")
        return False

    def _restart_app(self) -> None:
        main_py = str(self.updater.app_root / "main.py")
        self._shutdown_all()
        os.execv(sys.executable, [sys.executable, main_py])

    # -------------------------------------------------------- Clicker & Windows
    def toggle_clicking(self) -> None:
        self.engine.toggle(self.profile.clicker)

    def toggle_pause(self) -> None:
        self.engine.toggle_pause()
        self.audio.play("pause")

    def toggle_hud(self) -> None:
        if self.hud_window is None:
            self.hud_window = EasyCPSWindow(self)
            self.hud_window.connect("close-request", self._on_hud_closed)
            self.hud_window.present()
        else:
            self.hud_window.set_visible(True)
            self.hud_window.present()

    def open_clicker_more(self) -> None:
        if self.more_window is None:
            win = Adw.Window(application=self.app_ref, title="More click settings")
            win.set_default_size(540, 640)
            win.set_size_request(500, 560)
            win.set_icon_name("dev.cobaltclick.app")
            self.more_content.set_min_content_height(500)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            hb = Adw.HeaderBar()
            hb.set_title_widget(Adw.WindowTitle(title="More click settings", subtitle=""))
            box.append(hb)
            box.append(self.more_content)
            win.set_content(box)
            win.connect("close-request", self._on_more_closed)
            self.more_window = win
            win.present()
        else:
            self.more_window.present()

    def _on_more_closed(self, win: Adw.Window) -> bool:
        box = win.get_content()
        if isinstance(box, Gtk.Box) and self.more_content.get_parent() is box:
            box.remove(self.more_content)
        self.more_window = None
        return False

    def _on_hud_closed(self, *_args) -> bool:
        self.hud_window = None
        # If the main window is still open, keep running; if both are closed, exit cleanly
        if not self.get_visible() and not self._shutting_down:
            self._shutdown_all()
            self.destroy()
        return False

    def _on_gaming_trigger_bg(self) -> None:
        if self.profile.clicker.gaming_mode_enabled:
            self.engine.fire_gaming_burst(self.profile.clicker)

    def _on_engine_click_bg(self) -> None:
        self.rgb_ctrl.notify_click()

    def _on_engine_state_bg(self, running: bool) -> None:
        self.rgb_ctrl.notify_clicker_state(running)
        self.audio.play("start" if running else "stop")
        GLib.idle_add(self._update_running_ui, running)

    def _update_running_ui(self, running: bool) -> bool:
        for pill in (self.sb_status_pill, self.tb_status_pill):
            pill.set_text("Running" if running else "Idle")
            pill.remove_css_class("status-pill-idle" if running else "status-pill-active")
            pill.add_css_class("status-pill-active" if running else "status-pill-idle")

        for btn, txt in [
            (self.sb_toggle_btn, "Stop" if running else "Start"),
            (self.tb_toggle_btn, "Stop" if running else "Start"),
            (self.play_macro_btn, "Stop" if running else "Play"),
        ]:
            btn.set_label(txt)
            btn.remove_css_class("primary-action" if running else "stop-action")
            btn.add_css_class("stop-action" if running else "primary-action")
        return False

    def _on_hotkey_trigger_press_bg(self) -> None:
        if self.profile.clicker.activation_mode == "toggle":
            self.engine.toggle(self.profile.clicker)
        else:
            self.engine.start(self.profile.clicker)

    def _on_hotkey_trigger_release_bg(self) -> None:
        if self.profile.clicker.activation_mode == "hold":
            self.engine.stop()

    def _on_hotkey_pause_bg(self) -> None:
        GLib.idle_add(self.toggle_pause)

    def _on_hotkey_stop_bg(self) -> None:
        self.audio.play("kill")
        self.engine.stop()

    def _on_window_key_pressed(self, _ctrl, keyval: int, _keycode: int, _state) -> bool:
        if self.hotkeys.available:
            return False
        name = (Gdk.keyval_name(keyval) or "").upper()
        if name == key_display_name(self.profile.clicker.emergency_stop_key).upper():
            self.audio.play("kill")
            self.engine.stop()
            return True
        if name == key_display_name(self.profile.clicker.pause_key).upper():
            self.toggle_pause()
            return True
        if name == key_display_name(self.profile.clicker.trigger_key).upper():
            self.engine.toggle(self.profile.clicker)
            return True
        return False

    # -------------------------------------------------------------- Scheduler
    def _on_scheduler_tick(self) -> bool:
        c = self.profile.clicker
        if not c.schedule_enabled:
            self.sched_status_row.set_subtitle("Inactive")
            return True
        now = datetime.datetime.now()
        now_hm = now.strftime("%H:%M")
        today = now.strftime("%Y-%m-%d")

        if now_hm == c.schedule_start and not self.engine.is_running:
            if self._sched_triggered_today != today:
                self._sched_triggered_today = today
                self.engine.start(c)
        elif now_hm == c.schedule_stop and self.engine.is_running:
            self.engine.stop()
            if not c.schedule_daily:
                # One-shot schedule finished: disarm so it never repeats tomorrow
                c.schedule_enabled = False
                self._syncing_ui = True
                self.sched_sw.set_active(False)
                self._syncing_ui = False
                self.store.save_profile(self.profile)
                self.sched_status_row.set_subtitle("Completed once (disabled)")
                return True

        mode_txt = "daily" if c.schedule_daily else "once"
        self.sched_status_row.set_subtitle(f"Armed ({mode_txt}): {c.schedule_start} to {c.schedule_stop}")
        return True

    # -------------------------------------------------------------- Telemetry
    def _on_telemetry_tick(self) -> bool:
        stats = self.engine.get_stats()
        self.sb_backend_lbl.set_text(stats.backend_name)

        if stats.running and stats.paused:
            for pill in (self.sb_status_pill, self.tb_status_pill):
                pill.set_text("Paused")

        if stats.warning and "Dry-Run" in stats.backend_name:
            self.more_warning_lbl.set_text(f"Simulation mode ({stats.warning}). Run ./install.sh to enable uinput.")
            self.more_warning_lbl.set_visible(True)
        else:
            self.more_warning_lbl.set_visible(False)

        if self.hud_window is not None:
            self.hud_window.update_state(
                stats.running, stats.paused, stats.afk_active, stats.live_cps, stats.session_clicks
            )
        return True

    def _shutdown_all(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        if self._sched_timer_id:
            GLib.source_remove(self._sched_timer_id)
            self._sched_timer_id = 0
        if self.hud_window is not None:
            hud = self.hud_window
            self.hud_window = None
            hud.close()
        if self.more_window is not None:
            mw = self.more_window
            self.more_window = None
            mw.close()
        self.recorder.stop()
        self.hotkeys.stop()
        self.engine.shutdown()
        self.rgb_ctrl.stop()
        self.store.save_profile(self.profile)
        self.store.save_settings()

    def _on_close_request(self, *_args) -> bool:
        # If Easy CPS is still open, just hide the main window so Easy CPS keeps running!
        if not self._shutting_down and self.hud_window is not None and self.hud_window.get_visible():
            self.set_visible(False)
            return True
        self._shutdown_all()
        return False


class CobaltApplication(Adw.Application):
    """Libadwaita Application wrapper managing global CSS and icon theme."""

    def __init__(self) -> None:
        super().__init__(application_id=__app_id__, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.store = ConfigStore()
        self._css_provider = Gtk.CssProvider()

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        Gtk.Window.set_default_icon_name("dev.cobaltclick.app")
        display = Gdk.Display.get_default()
        if display is not None:
            assets_dir = Path(__file__).resolve().parent.parent / "assets"
            if assets_dir.exists():
                Gtk.IconTheme.get_for_display(display).add_search_path(str(assets_dir))
            Gtk.StyleContext.add_provider_for_display(
                display,
                self._css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
        self.apply_css(self.store.theme)

    def apply_css(self, theme) -> None:
        self._css_provider.load_from_data(build_css(theme).encode("utf-8"))

    def do_activate(self) -> None:
        win = self.props.active_window
        if not win:
            win = CobaltMainWindow(self)
            win.present()
            win.toggle_hud()
        elif isinstance(win, CobaltMainWindow):
            win.present()
            if win.hud_window is not None:
                win.hud_window.set_visible(True)
                win.hud_window.present()
        else:
            win.present()


def run() -> int:
    app = CobaltApplication()
    return app.run(None)
