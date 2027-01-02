"""Main GTK4 + Libadwaita application for CobaltClick — clean UI, Interactive Guide, separate Advanced tab, and '?' help icons everywhere."""

from __future__ import annotations

import copy
import datetime
import json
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


RGB_SWATCHES = [
    ("#2563EB", "Deep Cobalt"),
    ("#1D4ED8", "Royal Blue"),
    ("#3B82F6", "Steel Blue"),
    ("#0284C7", "Arctic Blue"),
    ("#4F46E5", "Deep Indigo"),
    ("#0F766E", "Abyssal Teal"),
    ("#94A3B8", "Ice Slate"),
    ("#0F172A", "Midnight"),
]

CPS_PRESETS = [1, 10, 20, 50]
GAMING_PRESETS = [2, 3, 4, 5]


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


def _make_help_btn(title: str, explanation: str) -> Gtk.MenuButton:
    """Compact '?' button that explains any setting in plain, easy English."""
    btn = Gtk.MenuButton()
    btn.set_label("?")
    btn.add_css_class("info-btn")
    btn.set_tooltip_text(explanation)
    btn.set_valign(Gtk.Align.CENTER)

    pop = Gtk.Popover()
    pop.add_css_class("guide-popover")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.set_size_request(270, -1)
    t_lbl = Gtk.Label(xalign=0.0)
    t_lbl.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
    b_lbl = Gtk.Label(label=explanation, xalign=0.0)
    b_lbl.set_wrap(True)
    b_lbl.add_css_class("cobalt-muted")
    box.append(t_lbl)
    box.append(b_lbl)
    pop.set_child(box)
    btn.set_popover(pop)
    return btn


def _make_section_header(text: str, help_text: str = "") -> Gtk.Box:
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    lbl = Gtk.Label(label=text.upper(), xalign=0.0, hexpand=True)
    lbl.add_css_class("cobalt-section-title")
    row.append(lbl)
    if help_text:
        row.append(_make_help_btn(text, help_text))
    return row


def _make_card(elevated: bool = False, spacing: int = 10) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    box.add_css_class("cobalt-card-elevated" if elevated else "cobalt-card")
    return box


def _labeled_row(title: str, subtitle: str, widget: Gtk.Widget, help_text: str = "") -> Gtk.Box:
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    row.set_hexpand(True)
    left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)

    title_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    lbl = Gtk.Label(label=title, xalign=0.0)
    lbl.set_halign(Gtk.Align.START)
    title_line.append(lbl)
    if help_text:
        title_line.append(_make_help_btn(title, help_text))
    left.append(title_line)

    if subtitle:
        sub = Gtk.Label(label=subtitle, xalign=0.0)
        sub.set_halign(Gtk.Align.START)
        sub.add_css_class("cobalt-muted")
        sub.set_wrap(True)
        left.append(sub)

    widget.set_valign(Gtk.Align.CENTER)
    row.append(left)
    row.append(widget)
    return row


class EasyCPSWindow(Gtk.Window):
    """Functional, compact 'Easy CPS' floating controller with easy minimize, collapse-to-strip, and drag."""

    def __init__(self, main_win: "CobaltMainWindow") -> None:
        super().__init__(application=main_win.app_ref, title="Easy CPS — CobaltClick")
        self.main_win = main_win
        self._syncing = False
        self._collapsed = False

        self.set_default_size(560, -1)
        self.set_resizable(False)
        self.set_icon_name("dev.cobaltclick.app")
        self.add_css_class("hud-window")

        # Real GTK4 HeaderBar so dragging, minimizing, and closing work cleanly on Hyprland/Wayland
        hbar = Gtk.HeaderBar()
        hbar.set_show_title_buttons(False)
        hbar.add_css_class("hud-header")

        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        t_lbl = Gtk.Label(label="EASY CPS", xalign=0.0)
        t_lbl.add_css_class("cobalt-brand")
        self.status_pill = Gtk.Label(label="IDLE")
        self.status_pill.add_css_class("status-pill-idle")
        title_box.append(t_lbl)
        title_box.append(self.status_pill)
        hbar.set_title_widget(title_box)

        # Easy window controls: Collapse to tiny strip, Minimize, Close
        self.collapse_btn = Gtk.Button(label="▴ Compact")
        self.collapse_btn.add_css_class("subtle-btn")
        self.collapse_btn.set_tooltip_text("Collapse into a tiny 1-line bar or expand back")
        self.collapse_btn.connect("clicked", lambda *_: self._toggle_collapse())

        min_btn = Gtk.Button(label="−")
        min_btn.add_css_class("subtle-btn")
        min_btn.set_tooltip_text("Hide Easy CPS (click 'Easy CPS' in the main window to reopen)")
        min_btn.connect("clicked", lambda *_: self._minimize_or_hide())

        close_btn = Gtk.Button(label="×")
        close_btn.add_css_class("subtle-btn")
        close_btn.set_tooltip_text("Close Easy CPS")
        close_btn.connect("clicked", lambda *_: self.close())

        hbar.pack_end(close_btn)
        hbar.pack_end(min_btn)
        hbar.pack_end(self.collapse_btn)
        self.set_titlebar(hbar)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_margin_top(10)
        root.set_margin_bottom(12)
        root.set_margin_start(12)
        root.set_margin_end(12)

        # ---- Always-visible Live Strip (visible even when collapsed!) ----
        live_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        live_bar.add_css_class("hud-box")

        self.cps_live_lbl = Gtk.Label(label="0.0 CPS", xalign=0.0)
        self.cps_live_lbl.add_css_class("stat-value-accent")
        self.clicks_live_lbl = Gtk.Label(label="0 clicks", xalign=0.0, hexpand=True)
        self.clicks_live_lbl.add_css_class("cobalt-muted")

        self.strip_start_btn = Gtk.Button(label="Start")
        self.strip_start_btn.add_css_class("primary-action")
        self.strip_start_btn.connect("clicked", lambda *_: self.main_win.toggle_clicking())
        self.strip_start_btn.set_visible(False)

        reset_b = Gtk.Button(label="Reset")
        reset_b.add_css_class("subtle-btn")
        reset_b.connect("clicked", lambda *_: self.main_win.engine.reset_counters())

        live_bar.append(self.cps_live_lbl)
        live_bar.append(self.clicks_live_lbl)
        live_bar.append(reset_b)
        live_bar.append(self.strip_start_btn)
        root.append(live_bar)

        # Permission notice inside Easy CPS (shown only if /dev/input or /dev/uinput needs setup)
        self.perm_lbl = Gtk.Label(label="", xalign=0.0, wrap=True, css_classes=["diag-warn"])
        self.perm_lbl.set_visible(False)
        root.append(self.perm_lbl)

        # ---- Collapsible Detailed Body ----
        self.detail_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        # 1. Click Speed & Interval Box
        int_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        int_box.add_css_class("hud-box")

        speed_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        speed_top.append(Gtk.Label(label="CLICK SPEED", xalign=0.0, css_classes=["cobalt-section-title"], hexpand=True))
        for val in (1, 10, 20, 50):
            pb = Gtk.Button(label=f"{val}")
            pb.add_css_class("subtle-btn")
            pb.set_tooltip_text(f"Set {val} CPS")
            pb.connect("clicked", lambda _b, v=float(val): self._set_cps(v))
            speed_top.append(pb)
        self.cps_spin = Gtk.SpinButton.new_with_range(0.1, 500.0, 1.0)
        self.cps_spin.set_digits(1)
        self.cps_spin.connect("value-changed", self._on_cps_changed)
        speed_top.append(Gtk.Label(label="CPS:", css_classes=["cobalt-muted"]))
        speed_top.append(self.cps_spin)
        int_box.append(speed_top)

        # Exact H / M / S / MS row (functional like classic autoclicker)
        hms_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hms_row.set_homogeneous(True)
        self.h_spin = Gtk.SpinButton.new_with_range(0, 24, 1)
        self.m_spin = Gtk.SpinButton.new_with_range(0, 59, 1)
        self.s_spin = Gtk.SpinButton.new_with_range(0, 59, 1)
        self.ms_spin = Gtk.SpinButton.new_with_range(0, 999, 5)
        for lbl_t, sp in [("Hours", self.h_spin), ("Minutes", self.m_spin), ("Seconds", self.s_spin), ("Milliseconds", self.ms_spin)]:
            sp.connect("value-changed", self._on_interval_changed)
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            col.append(sp)
            col.append(Gtk.Label(label=lbl_t, xalign=0.5, css_classes=["cobalt-muted"]))
            hms_row.append(col)
        int_box.append(hms_row)
        self.detail_body.append(int_box)

        # 2. Functional 2-Column Options Grid
        cols = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        cols.set_homogeneous(True)

        # Left column: Click Options
        left_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        left_box.add_css_class("hud-box")
        left_box.append(Gtk.Label(label="OPTIONS", xalign=0.0, css_classes=["cobalt-section-title"]))

        self.btn_dd = Gtk.DropDown.new_from_strings(["Left", "Right", "Middle", "Side 1 (Front)", "Side 2 (Back)"])
        self.btn_dd.connect("notify::selected", self._on_changed)
        left_box.append(_labeled_row("Click Button", "", self.btn_dd))

        self.type_dd = Gtk.DropDown.new_from_strings(["Single", "Double", "Triple", "Hold"])
        self.type_dd.connect("notify::selected", self._on_changed)
        left_box.append(_labeled_row("Click Type", "", self.type_dd))

        self.act_dd = Gtk.DropDown.new_from_strings(["Toggle", "Hold Key"])
        self.act_dd.connect("notify::selected", self._on_changed)
        left_box.append(_labeled_row("Key Mode", "", self.act_dd))

        rep_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.rep_chk = Gtk.CheckButton(label="Repeat")
        self.rep_chk.connect("toggled", self._on_changed)
        self.rep_spin = Gtk.SpinButton.new_with_range(1, 1000000, 10)
        self.rep_spin.set_hexpand(True)
        self.rep_spin.connect("value-changed", self._on_changed)
        rep_row.append(self.rep_chk)
        rep_row.append(self.rep_spin)
        left_box.append(rep_row)

        # Right column: Location, Randomize, Gaming Burst, Dwell
        right_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        right_box.add_css_class("hud-box")
        right_box.append(Gtk.Label(label="MORE OPTIONS", xalign=0.0, css_classes=["cobalt-section-title"]))

        self.loc_chk = Gtk.CheckButton(label="Fixed Spot (X, Y)")
        self.loc_chk.connect("toggled", self._on_changed)
        right_box.append(self.loc_chk)

        loc_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.x_spin = Gtk.SpinButton.new_with_range(0, 7680, 10)
        self.y_spin = Gtk.SpinButton.new_with_range(0, 4320, 10)
        self.x_spin.connect("value-changed", self._on_changed)
        self.y_spin.connect("value-changed", self._on_changed)
        get_btn = Gtk.Button(label="Get")
        get_btn.add_css_class("subtle-btn")
        get_btn.set_tooltip_text("Pick cursor X/Y after 2 seconds")
        get_btn.connect("clicked", lambda *_: self.main_win._pick_cursor_into(self.x_spin, self.y_spin, get_btn))
        loc_row.append(self.x_spin)
        loc_row.append(self.y_spin)
        loc_row.append(get_btn)
        right_box.append(loc_row)

        rnd_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.rnd_chk = Gtk.CheckButton(label="Humanize (%)")
        self.rnd_chk.connect("toggled", self._on_changed)
        self.rnd_spin = Gtk.SpinButton.new_with_range(0, 60, 1)
        self.rnd_spin.set_hexpand(True)
        self.rnd_spin.connect("value-changed", self._on_changed)
        rnd_row.append(self.rnd_chk)
        rnd_row.append(self.rnd_spin)
        rnd_row.append(
            _make_help_btn(
                "Humanize (%)",
                "Slightly speeds up or slows down each click randomly (e.g. 12 = ±12% variation) so it feels like a real human finger instead of a robot.",
            )
        )
        right_box.append(rnd_row)

        game_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.game_chk = Gtk.CheckButton(label="Burst Clicks")
        self.game_chk.connect("toggled", self._on_changed)
        self.game_spin = Gtk.SpinButton.new_with_range(1, 50, 1)
        self.game_spin.connect("value-changed", self._on_changed)
        self.game_trig_dd = Gtk.DropDown.new_from_strings([lbl for _, lbl in COMMON_KEYS])
        self.game_trig_dd.set_tooltip_text("Button/key that triggers Burst Clicks (works even without pressing Start)")
        self.game_trig_dd.connect("notify::selected", self._on_changed)
        game_row.append(self.game_chk)
        game_row.append(self.game_spin)
        game_row.append(self.game_trig_dd)
        right_box.append(game_row)

        dwell_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dwell_row.append(Gtk.Label(label="Click Hold (ms):", xalign=0.0, hexpand=True, css_classes=["cobalt-muted"]))
        self.dwell_spin = Gtk.SpinButton.new_with_range(1, 500, 1)
        self.dwell_spin.connect("value-changed", self._on_changed)
        dwell_row.append(self.dwell_spin)
        right_box.append(dwell_row)

        cols.append(left_box)
        cols.append(right_box)
        self.detail_body.append(cols)

        # 3. Bottom Action Bar (with compact 'More' corner button)
        act_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.start_btn = Gtk.Button(label="Start (F6)")
        self.start_btn.add_css_class("primary-action")
        self.start_btn.set_hexpand(True)
        self.start_btn.connect("clicked", lambda *_: self.main_win.engine.start(self.main_win.profile.clicker))

        self.pause_btn = Gtk.Button(label="Pause (F7)")
        self.pause_btn.add_css_class("subtle-btn")
        self.pause_btn.set_sensitive(False)
        self.pause_btn.connect("clicked", lambda *_: self.main_win.toggle_pause())

        self.stop_btn = Gtk.Button(label="Stop (F8)")
        self.stop_btn.add_css_class("stop-action")
        self.stop_btn.set_hexpand(True)
        self.stop_btn.connect("clicked", lambda *_: self.main_win.engine.stop())

        more_btn = Gtk.Button(label="More")
        more_btn.add_css_class("subtle-btn")
        more_btn.set_tooltip_text("Open Gaming Mode & Core Click Settings")
        more_btn.connect("clicked", lambda *_: self.main_win.open_clicker_more())

        for b in (self.start_btn, self.pause_btn, self.stop_btn, more_btn):
            act_bar.append(b)
        self.detail_body.append(act_bar)

        root.append(self.detail_body)
        self.set_child(root)
        self.sync_from_profile()

    def _minimize_or_hide(self) -> None:
        """Hides Easy CPS and reveals the main window (Mouse RGB, Settings, etc.)."""
        self.set_visible(False)
        self.main_win.set_visible(True)
        self.main_win.present()

    def _toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        self.detail_body.set_visible(not self._collapsed)
        self.strip_start_btn.set_visible(self._collapsed)
        self.collapse_btn.set_label("▾ Expand" if self._collapsed else "▴ Compact")
        self.set_default_size(340 if self._collapsed else 560, -1)

    def sync_from_profile(self) -> None:
        self._syncing = True
        try:
            c = self.main_win.profile.clicker
            self.cps_spin.set_value(c.cps)
            self.h_spin.set_value(c.interval_hours)
            self.m_spin.set_value(c.interval_minutes)
            self.s_spin.set_value(c.interval_seconds)
            self.ms_spin.set_value(c.interval_ms)

            btns = ["left", "right", "middle", "side1", "side2"]
            # Map legacy "extra"/"side" names consistently: side1 = Front (extra), side2 = Back (side)
            cur_btn = {"extra": "side1", "side": "side2"}.get(c.button, c.button)
            self.btn_dd.set_selected(btns.index(cur_btn) if cur_btn in btns else 0)
            types = ["single", "double", "triple", "hold"]
            self.type_dd.set_selected(types.index(c.click_type) if c.click_type in types else 0)
            self.act_dd.set_selected(0 if c.activation_mode == "toggle" else 1)

            self.rep_chk.set_active(c.repeat_mode == "count")
            self.rep_spin.set_value(c.repeat_count)
            self.loc_chk.set_active(c.position_mode == "fixed")
            self.x_spin.set_value(c.fixed_x)
            self.y_spin.set_value(c.fixed_y)
            self.rnd_chk.set_active(c.randomize_enabled)
            self.rnd_spin.set_value(c.jitter_percent)
            self.game_chk.set_active(c.gaming_mode_enabled)
            self.game_spin.set_value(c.gaming_clicks_per_press)
            key_codes = [k for k, _ in COMMON_KEYS]
            self.game_trig_dd.set_selected(key_codes.index(c.gaming_trigger_key) if c.gaming_trigger_key in key_codes else 21)
            self.dwell_spin.set_value(c.hold_duration_ms)

            t_lbl = key_display_name(c.trigger_key)
            p_lbl = key_display_name(c.pause_key)
            s_lbl = key_display_name(c.emergency_stop_key)
            self.start_btn.set_label(f"Start ({t_lbl})")
            self.pause_btn.set_label(f"Pause ({p_lbl})")
            self.stop_btn.set_label(f"Stop ({s_lbl})")
        finally:
            self._syncing = False

    def _set_cps(self, val: float) -> None:
        self.cps_spin.set_value(val)

    def _on_cps_changed(self, *_args) -> None:
        if self._syncing:
            return
        c = self.main_win.profile.clicker
        c.rate_mode = "cps"
        c.cps = float(self.cps_spin.get_value())
        self._push_to_main()

    def _on_interval_changed(self, *_args) -> None:
        if self._syncing:
            return
        c = self.main_win.profile.clicker
        c.rate_mode = "interval"
        c.interval_hours = int(self.h_spin.get_value())
        c.interval_minutes = int(self.m_spin.get_value())
        c.interval_seconds = int(self.s_spin.get_value())
        c.interval_ms = float(self.ms_spin.get_value())
        self._push_to_main()

    def _on_changed(self, *_args) -> None:
        if self._syncing:
            return
        c = self.main_win.profile.clicker
        c.button = ["left", "right", "middle", "side1", "side2"][self.btn_dd.get_selected()]
        c.click_type = ["single", "double", "triple", "hold"][self.type_dd.get_selected()]
        c.activation_mode = "toggle" if self.act_dd.get_selected() == 0 else "hold"
        c.repeat_mode = "count" if self.rep_chk.get_active() else "infinite"
        c.repeat_count = int(self.rep_spin.get_value())
        c.position_mode = "fixed" if self.loc_chk.get_active() else "cursor"
        c.fixed_x = int(self.x_spin.get_value())
        c.fixed_y = int(self.y_spin.get_value())
        c.randomize_enabled = self.rnd_chk.get_active()
        c.jitter_percent = float(self.rnd_spin.get_value())
        c.gaming_mode_enabled = self.game_chk.get_active()
        c.gaming_clicks_per_press = int(self.game_spin.get_value())
        c.gaming_trigger_key = COMMON_KEYS[self.game_trig_dd.get_selected()][0]
        c.hold_duration_ms = float(self.dwell_spin.get_value())
        self._push_to_main()

    def _push_to_main(self) -> None:
        self.main_win.engine.update_config(self.main_win.profile.clicker)
        self.main_win._sync_hotkeys()
        self.main_win.store.save_profile(self.main_win.profile)
        self.main_win._load_profile_into_ui(self.main_win.profile)

    def update_state(self, running: bool, paused: bool, afk: bool, cps: float, clicks: int) -> None:
        self.cps_live_lbl.set_text(f"{cps:.1f} CPS")
        self.clicks_live_lbl.set_text(f"{clicks:,} clicks" + ("  •  AFK" if afk else ""))
        if not self.main_win.hotkeys.available:
            self.perm_lbl.set_text("Hotkeys & Burst need input permission: run  sudo usermod -aG input $USER  then log out & back in.")
            self.perm_lbl.set_visible(True)
        elif "Dry-Run" in self.main_win.engine.backend_name:
            self.perm_lbl.set_text("Click permission needed: run  sudo modprobe uinput && sudo usermod -aG input $USER  then log out & back in.")
            self.perm_lbl.set_visible(True)
        else:
            self.perm_lbl.set_visible(False)
        if running and paused:
            self.status_pill.set_text("PAUSED")
        elif running:
            self.status_pill.set_text("ACTIVE")
        else:
            self.status_pill.set_text("IDLE")
        self.status_pill.remove_css_class("status-pill-active" if not running else "status-pill-idle")
        self.status_pill.add_css_class("status-pill-active" if running else "status-pill-idle")
        self.pause_btn.set_sensitive(running)
        self.start_btn.set_sensitive(not running)
        self.stop_btn.set_sensitive(running)
        self.strip_start_btn.set_label("Stop" if running else "Start")
        self.strip_start_btn.remove_css_class("primary-action" if running else "stop-action")
        self.strip_start_btn.add_css_class("stop-action" if running else "primary-action")


class CobaltMainWindow(Adw.ApplicationWindow):
    """CobaltClick main window with Interactive Guide, separate Advanced tab, Sidebar/Top Bar, and '?' help icons."""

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
        self.current_macro: MacroScript = MacroScript(name="Quick Macro")
        self._syncing_ui = False
        self._sched_triggered_today: str = ""
        self._guide_step = 0

        self.set_default_size(1000, 710)
        self.set_size_request(840, 580)
        self.set_icon_name("dev.cobaltclick.app")

        # Backends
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
        self.more_window: Gtk.Window | None = None
        self._sidebar_btns: dict[str, Gtk.Button] = {}
        self._topbar_btns: dict[str, Gtk.Button] = {}

        # Root layout
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Header Bar
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=__app_name__, subtitle=f"Arch Linux v{__version__}"))

        self.header_profile_lbl = Gtk.Label(label=f"Profile: {self.profile.name}")
        self.header_profile_lbl.add_css_class("status-pill-idle")
        header.pack_start(self.header_profile_lbl)
        header.pack_start(self._build_interactive_guide_button())

        self.layout_quick_btn = Gtk.Button(label="Top Bar")
        self.layout_quick_btn.add_css_class("subtle-btn")
        self.layout_quick_btn.set_tooltip_text("Switch between Left Sidebar and Top Bar navigation")
        self.layout_quick_btn.connect("clicked", lambda *_: self._toggle_nav_layout())
        header.pack_end(self.layout_quick_btn)
        root.append(header)

        # Top Bar navigation
        self.topbar_widget = self._build_topbar()
        root.append(self.topbar_widget)

        # Body (Sidebar + Main Stack)
        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        body.set_vexpand(True)

        self.sidebar_widget = self._build_sidebar()
        body.append(self.sidebar_widget)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)

        # Build Clicker More content (Gaming Mode + Core Settings only, opened via Easy CPS -> More)
        self.clicker_more_content = self._wrap_scroll(self._build_clicker_view())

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

        # Start services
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
        child.set_margin_top(16)
        child.set_margin_bottom(20)
        child.set_margin_start(20)
        child.set_margin_end(20)
        sw.set_child(child)
        return sw

    # ------------------------------------------------------- Interactive Guide
    def _build_interactive_guide_button(self) -> Gtk.MenuButton:
        self.guide_btn = Gtk.MenuButton()
        self.guide_btn.set_label("? Guide")
        self.guide_btn.add_css_class("subtle-btn")
        self.guide_btn.set_tooltip_text("Interactive 4-step walkthrough")

        self.guide_pop = Gtk.Popover()
        self.guide_pop.add_css_class("guide-popover")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_size_request(360, -1)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.guide_step_lbl = Gtk.Label(label="STEP 1 OF 4", xalign=0.0, hexpand=True)
        self.guide_step_lbl.add_css_class("cobalt-section-title")
        skip_btn = Gtk.Button(label="Close")
        skip_btn.add_css_class("subtle-btn")
        skip_btn.connect("clicked", lambda *_: self.guide_pop.popdown())
        top.append(self.guide_step_lbl)
        top.append(skip_btn)
        box.append(top)

        self.guide_title_lbl = Gtk.Label(xalign=0.0, wrap=True)
        box.append(self.guide_title_lbl)

        self.guide_body_lbl = Gtk.Label(xalign=0.0, wrap=True)
        self.guide_body_lbl.add_css_class("cobalt-muted")
        box.append(self.guide_body_lbl)

        self.guide_action_btn = Gtk.Button(label="Try It")
        self.guide_action_btn.add_css_class("subtle-btn")
        self.guide_action_btn.connect("clicked", self._on_guide_try_action)
        box.append(self.guide_action_btn)

        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.guide_prev_btn = Gtk.Button(label="← Back")
        self.guide_prev_btn.add_css_class("subtle-btn")
        self.guide_prev_btn.connect("clicked", lambda *_: self._set_guide_step(self._guide_step - 1))
        self.guide_next_btn = Gtk.Button(label="Next →")
        self.guide_next_btn.add_css_class("primary-action")
        self.guide_next_btn.set_hexpand(True)
        self.guide_next_btn.connect("clicked", self._on_guide_next)
        nav.append(self.guide_prev_btn)
        nav.append(self.guide_next_btn)
        box.append(nav)

        self.guide_pop.set_child(box)
        self.guide_pop.connect("show", lambda *_: self._set_guide_step(0))
        self.guide_btn.set_popover(self.guide_pop)
        return self.guide_btn

    def _guide_steps_data(self) -> list[dict]:
        return [
            {
                "page": "rgb",
                "title": "1. Open Easy CPS",
                "body": "Click 'Easy CPS' in the Sidebar or Top Bar to open the main autoclicker controller. Set your speed or interval, and press F6 to start/stop (F8 for Emergency Kill).",
                "action_label": "Open Easy CPS Now",
                "action": self.toggle_hud,
            },
            {
                "page": "rgb",
                "title": "2. Gaming Mode & More Settings",
                "body": "Click 'More' in the corner of Easy CPS to configure Gaming Mode — press a mouse side button ONCE to fire 3, 4, or any number of clicks automatically.",
                "action_label": "Open Gaming Mode & Core Settings",
                "action": self.open_clicker_more,
            },
            {
                "page": "rgb",
                "title": "3. Mouse RGB Lighting",
                "body": "Your mouse lights connect automatically in the background — no extra windows or setup needed. Just pick a blue-black swatch, Breathing, or Click Pulse!",
                "action_label": "Apply Deep Cobalt Pulse",
                "action": lambda: (self._apply_swatch_color("#2563EB"), self.rgb_mode_dd.set_selected(4)),
            },
            {
                "page": "settings",
                "title": "4. Customize & Optional Tabs",
                "body": "Switch between Sidebar and Top Bar layout, customize your blue-black palette, or turn on the hidden Advanced / Macros tabs anytime in Settings. Click any '?' icon for plain-English help!",
                "action_label": "Switch Top Bar / Sidebar Layout",
                "action": self._toggle_nav_layout,
            },
        ]

    def _guide_enable_gaming(self) -> None:
        self.gaming_sw.set_active(True)
        self.gaming_count_spin.set_value(3)
        self.guide_action_btn.set_label("✓ Gaming Mode Enabled (3x)")

    def _set_guide_step(self, idx: int) -> None:
        steps = self._guide_steps_data()
        idx = max(0, min(len(steps) - 1, idx))
        self._guide_step = idx
        st = steps[idx]

        # Live-navigate the app to the tab being explained!
        self._switch_page(st["page"])

        self.guide_step_lbl.set_text(f"STEP {idx + 1} OF {len(steps)}")
        self.guide_title_lbl.set_markup(f"<b>{GLib.markup_escape_text(st['title'])}</b>")
        self.guide_body_lbl.set_text(st["body"])
        self.guide_action_btn.set_label(st["action_label"])
        self.guide_prev_btn.set_sensitive(idx > 0)
        self.guide_next_btn.set_label("Done ✓" if idx == len(steps) - 1 else "Next →")

    def _on_guide_try_action(self, *_args) -> None:
        steps = self._guide_steps_data()
        steps[self._guide_step]["action"]()

    def _on_guide_next(self, *_args) -> None:
        steps = self._guide_steps_data()
        if self._guide_step >= len(steps) - 1:
            self.guide_pop.popdown()
        else:
            self._set_guide_step(self._guide_step + 1)

    # ---------------------------------------------------- Sidebar & Top Bar Nav
    def _build_sidebar(self) -> Gtk.Box:
        sb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sb.add_css_class("cobalt-sidebar")
        sb.set_size_request(196, -1)

        brand_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        brand_box.set_margin_top(4)
        brand_box.set_margin_bottom(12)
        brand_box.set_margin_start(6)
        brand_box.append(Gtk.Label(label="COBALTCLICK", xalign=0.0, css_classes=["cobalt-brand"]))
        brand_box.append(Gtk.Label(label="ARCH • WAYLAND", xalign=0.0, css_classes=["cobalt-subbrand"]))
        sb.append(brand_box)

        # Prominent Easy CPS launcher button right at the top of the Sidebar
        self.sb_easy_cps_btn = Gtk.Button(label="Easy CPS")
        self.sb_easy_cps_btn.set_halign(Gtk.Align.FILL)
        self.sb_easy_cps_btn.get_child().set_halign(Gtk.Align.START)
        self.sb_easy_cps_btn.add_css_class("easy-cps-nav-btn")
        self.sb_easy_cps_btn.set_tooltip_text("Open the Easy CPS autoclicker controller")
        self.sb_easy_cps_btn.connect("clicked", lambda *_: self.toggle_hud())
        sb.append(self.sb_easy_cps_btn)

        for key, label in self.NAV_ITEMS:
            btn = Gtk.Button(label=label)
            btn.set_halign(Gtk.Align.FILL)
            btn.get_child().set_halign(Gtk.Align.START)
            btn.add_css_class("nav-btn")
            btn.connect("clicked", lambda _b, k=key: self._switch_page(k))
            sb.append(btn)
            self._sidebar_btns[key] = btn

        sb.append(Gtk.Box(vexpand=True))

        footer = _make_card(elevated=True, spacing=8)
        self.sb_status_pill = Gtk.Label(label="IDLE")
        self.sb_status_pill.add_css_class("status-pill-idle")
        self.sb_gaming_lbl = Gtk.Label(label="Gaming Mode: Off", xalign=0.0)
        self.sb_gaming_lbl.add_css_class("cobalt-muted")
        self.sb_backend_lbl = Gtk.Label(label=f"Backend: {self.engine.backend_name}", xalign=0.0)
        self.sb_backend_lbl.add_css_class("cobalt-muted")
        self.sb_backend_lbl.set_wrap(True)

        self.sb_toggle_btn = Gtk.Button(label="Start")
        self.sb_toggle_btn.add_css_class("primary-action")
        self.sb_toggle_btn.connect("clicked", lambda *_: self.toggle_clicking())

        footer.append(self.sb_status_pill)
        footer.append(self.sb_gaming_lbl)
        footer.append(self.sb_backend_lbl)
        footer.append(self.sb_toggle_btn)
        sb.append(footer)
        return sb

    def _build_topbar(self) -> Gtk.Box:
        tb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        tb.add_css_class("cobalt-topbar")

        # Prominent Easy CPS launcher button right at the start of the Top Bar
        self.tb_easy_cps_btn = Gtk.Button(label="Easy CPS")
        self.tb_easy_cps_btn.add_css_class("easy-cps-nav-btn")
        self.tb_easy_cps_btn.set_tooltip_text("Open the Easy CPS autoclicker controller")
        self.tb_easy_cps_btn.connect("clicked", lambda *_: self.toggle_hud())
        tb.append(self.tb_easy_cps_btn)

        for key, label in self.NAV_ITEMS:
            btn = Gtk.Button(label=label)
            btn.add_css_class("nav-btn")
            btn.connect("clicked", lambda _b, k=key: self._switch_page(k))
            tb.append(btn)
            self._topbar_btns[key] = btn

        tb.append(Gtk.Box(hexpand=True))

        self.tb_status_pill = Gtk.Label(label="IDLE")
        self.tb_status_pill.add_css_class("status-pill-idle")
        self.tb_toggle_btn = Gtk.Button(label="Start")
        self.tb_toggle_btn.add_css_class("primary-action")
        self.tb_toggle_btn.connect("clicked", lambda *_: self.toggle_clicking())
        tb.append(self.tb_status_pill)
        tb.append(self.tb_toggle_btn)
        return tb

    def _apply_nav_layout(self) -> None:
        is_top = self.store.theme.nav_layout == "topbar"
        self.topbar_widget.set_visible(is_top)
        self.sidebar_widget.set_visible(not is_top)
        self.layout_quick_btn.set_label("Sidebar" if is_top else "Top Bar")

        # Hide Advanced and Macros tabs unless enabled in Settings
        show_adv = self.store.theme.show_advanced_tab
        show_mac = self.store.theme.show_macros_tab
        for group in (self._sidebar_btns, self._topbar_btns):
            if "advanced" in group:
                group["advanced"].set_visible(show_adv)
            if "macros" in group:
                group["macros"].set_visible(show_mac)
        cur = self.stack.get_visible_child_name()
        if (cur == "advanced" and not show_adv) or (cur == "macros" and not show_mac):
            self._switch_page("rgb")

    def _toggle_nav_layout(self) -> None:
        self.store.theme.nav_layout = "sidebar" if self.store.theme.nav_layout == "topbar" else "topbar"
        self.store.save_settings()
        self._apply_nav_layout()
        self._syncing_ui = True
        self.nav_layout_dd.set_selected(1 if self.store.theme.nav_layout == "topbar" else 0)
        self._syncing_ui = False

    def _switch_page(self, name: str) -> None:
        self.stack.set_visible_child_name(name)
        for group in (self._sidebar_btns, self._topbar_btns):
            for k, btn in group.items():
                if k == name:
                    btn.add_css_class("active")
                else:
                    btn.remove_css_class("active")

    # ------------------------------------------------- Clicker 'More' Panel
    def _build_clicker_view(self) -> Gtk.Box:
        """Contains ONLY Gaming Mode + Core Click Settings (opened from Easy CPS -> More)."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)

        self.hotkey_hint_lbl = Gtk.Label(label="Trigger: F6  •  Pause: F7  •  Kill: F8", xalign=0.0, css_classes=["cobalt-muted"])
        page.append(self.hotkey_hint_lbl)

        self.warning_card = _make_card(elevated=True, spacing=4)
        self.warning_lbl = Gtk.Label(label="", xalign=0.0, wrap=True, css_classes=["diag-warn"])
        self.warning_card.append(self.warning_lbl)
        self.warning_card.set_visible(False)
        page.append(self.warning_card)

        # ---- GAMING MODE CARD ----
        game_card = _make_card(elevated=True, spacing=10)
        game_card.append(
            _make_section_header(
                "Gaming Mode — Multi-Click Trigger",
                "Press one mouse side button (or any key) ONCE and it automatically clicks 3, 4, or as many times as you set. Works in games without holding down a hotkey.",
            )
        )

        self.gaming_sw = Gtk.Switch()
        self.gaming_sw.connect("notify::active", self._on_clicker_ui_changed)
        game_card.append(
            _labeled_row(
                "Enable Gaming Mode",
                "1 press = instant rapid burst of clicks",
                self.gaming_sw,
                "Turns on the multi-click trigger. When off, your side button behaves normally.",
            )
        )

        key_labels = [lbl for _, lbl in COMMON_KEYS]
        self.gaming_key_dd = Gtk.DropDown.new_from_strings(key_labels)
        self.gaming_key_dd.connect("notify::selected", self._on_hotkey_dd_changed)
        self.bind_gaming_btn = Gtk.Button(label="Bind")
        self.bind_gaming_btn.add_css_class("subtle-btn")
        self.bind_gaming_btn.connect("clicked", lambda *_: self._start_key_capture("gaming"))
        gkey_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        gkey_box.append(self.gaming_key_dd)
        gkey_box.append(self.bind_gaming_btn)
        game_card.append(
            _labeled_row(
                "Trigger Button / Key",
                "",
                gkey_box,
                "Pick which mouse side button or keyboard key triggers the burst. Click 'Bind' and press any button on your mouse or keyboard.",
            )
        )

        gcnt_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for n in GAMING_PRESETS:
            b = Gtk.Button(label=f"{n}x")
            b.add_css_class("subtle-btn")
            b.connect("clicked", lambda _b, val=n: self.gaming_count_spin.set_value(val))
            gcnt_box.append(b)
        self.gaming_count_spin = Gtk.SpinButton.new_with_range(1, 50, 1)
        self.gaming_count_spin.connect("value-changed", self._on_clicker_ui_changed)
        gcnt_box.append(self.gaming_count_spin)
        game_card.append(
            _labeled_row(
                "Clicks Per Press",
                "",
                gcnt_box,
                "How many clicks happen every time you press your trigger button once (e.g., 3x means 1 press = 3 clicks).",
            )
        )

        gout_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.gaming_out_dd = Gtk.DropDown.new_from_strings(["Left Click", "Right Click", "Middle Click"])
        self.gaming_out_dd.connect("notify::selected", self._on_clicker_ui_changed)
        self.gaming_delay_spin = Gtk.SpinButton.new_with_range(5, 200, 2)
        self.gaming_delay_spin.connect("value-changed", self._on_clicker_ui_changed)
        gout_box.append(self.gaming_out_dd)
        gout_box.append(Gtk.Label(label="Gap (ms):", css_classes=["cobalt-muted"]))
        gout_box.append(self.gaming_delay_spin)
        game_card.append(
            _labeled_row(
                "Output Click & Gap",
                "",
                gout_box,
                "Choose which mouse button gets clicked (usually Left Click) and the millisecond pause between each click in the burst.",
            )
        )
        page.append(game_card)

        # ---- CORE CLICK SETTINGS CARD ----
        core_card = _make_card(spacing=10)
        core_card.append(
            _make_section_header(
                "Core Click Settings",
                "Basic continuous autoclicker settings. Need jitter, schedules, or keyboard combos? Check the 'Advanced' tab.",
            )
        )

        self.cps_presets_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.cps_presets_box.append(Gtk.Label(label="Quick Speed:", css_classes=["cobalt-muted"]))
        for val in CPS_PRESETS:
            pb = Gtk.Button(label=f"{val} CPS")
            pb.add_css_class("subtle-btn")
            pb.connect("clicked", lambda _b, v=float(val): self._set_cps_preset(v))
            self.cps_presets_box.append(pb)
        self.cps_presets_box.append(
            _make_help_btn("CPS (Clicks Per Second)", "How many times your mouse clicks every second. 10–15 CPS feels fast for games; 1 CPS is great for slow tasks.")
        )
        core_card.append(self.cps_presets_box)

        self.cps_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.cps_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1.0, 100.0, 0.5)
        self.cps_scale.set_hexpand(True)
        self.cps_scale.set_draw_value(False)
        self.cps_scale.connect("value-changed", self._on_cps_scale_changed)
        self.cps_spin = Gtk.SpinButton.new_with_range(0.1, 500.0, 0.5)
        self.cps_spin.set_digits(1)
        self.cps_spin.connect("value-changed", self._on_cps_spin_changed)
        self.cps_box.append(Gtk.Label(label="CPS:"))
        self.cps_box.append(self.cps_scale)
        self.cps_box.append(self.cps_spin)
        core_card.append(self.cps_box)

        ess_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        ess_row.set_homogeneous(True)

        left_e = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.button_dd = Gtk.DropDown.new_from_strings([
            "Left Button", "Right Button", "Middle Button",
            "Side 1 (Front)", "Side 2 (Back)", "Scroll Up", "Scroll Down",
        ])
        self.button_dd.connect("notify::selected", self._on_clicker_ui_changed)
        left_e.append(_labeled_row("Mouse Action", "", self.button_dd, "Which mouse button (or scroll wheel direction) gets clicked automatically."))

        self.click_type_dd = Gtk.DropDown.new_from_strings(["Single", "Double", "Triple", "Hold"])
        self.click_type_dd.connect("notify::selected", self._on_clicker_ui_changed)
        left_e.append(_labeled_row("Click Type", "", self.click_type_dd, "Single clicks once per cycle, Double/Triple taps rapidly, and Hold keeps the mouse button pressed down."))

        right_e = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.activation_dd = Gtk.DropDown.new_from_strings(["Toggle (Press)", "Hold Key"])
        self.activation_dd.connect("notify::selected", self._on_clicker_ui_changed)
        right_e.append(_labeled_row("Activation", "", self.activation_dd, "Toggle starts on one press and stops on the next. Hold Key only clicks while you hold the hotkey down."))

        self.trigger_key_dd = Gtk.DropDown.new_from_strings(key_labels)
        self.trigger_key_dd.connect("notify::selected", self._on_hotkey_dd_changed)
        self.bind_trigger_btn = Gtk.Button(label="Bind")
        self.bind_trigger_btn.add_css_class("subtle-btn")
        self.bind_trigger_btn.connect("clicked", lambda *_: self._start_key_capture("trigger"))
        tb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        tb.append(self.trigger_key_dd)
        tb.append(self.bind_trigger_btn)
        right_e.append(_labeled_row("Start / Stop Key", "", tb, "The keyboard or mouse shortcut that starts and stops clicking anywhere on your PC."))

        ess_row.append(left_e)
        ess_row.append(right_e)
        core_card.append(ess_row)
        page.append(core_card)
        return page

    # -------------------------------------------------------- 2. Advanced View
    def _build_advanced_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        key_labels = [lbl for _, lbl in COMMON_KEYS]

        t_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        t_row.append(Gtk.Label(label="Advanced", xalign=0.0, css_classes=["cobalt-page-title"]))
        t_row.append(
            _make_help_btn(
                "Advanced Features",
                "Optional power tools for human-like randomness, keyboard shortcuts, click patterns, schedules, and Anti-AFK. Click any '?' to learn what it does in plain English.",
            )
        )
        page.append(t_row)

        # 1. Exact Timing, Stop Limits & Safety
        lim_card = _make_card(spacing=10)
        lim_card.append(
            _make_section_header(
                "Exact Timing, Stop Limits & Safety",
                "Use exact Hours/Minutes/Seconds/Milliseconds instead of CPS, set auto-stop limits, and configure Pause / Emergency Kill safety controls.",
            )
        )
        self.rate_mode_dd = Gtk.DropDown.new_from_strings(["CPS Mode", "Exact Interval (H / M / S / MS)"])
        self.rate_mode_dd.connect("notify::selected", self._on_clicker_ui_changed)
        lim_card.append(_labeled_row("Rate Mode", "", self.rate_mode_dd, "Switch from Clicks Per Second (CPS) to an exact delay like 'once every 5 seconds'."))

        self.interval_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.interval_box.set_homogeneous(True)
        self.int_h = Gtk.SpinButton.new_with_range(0, 24, 1)
        self.int_m = Gtk.SpinButton.new_with_range(0, 59, 1)
        self.int_s = Gtk.SpinButton.new_with_range(0, 59, 1)
        self.int_ms = Gtk.SpinButton.new_with_range(0, 999, 5)
        for lbl_t, sp in [("Hours", self.int_h), ("Min", self.int_m), ("Sec", self.int_s), ("ms", self.int_ms)]:
            sp.connect("value-changed", self._on_clicker_ui_changed)
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            col.append(Gtk.Label(label=lbl_t, xalign=0.0, css_classes=["cobalt-muted"]))
            col.append(sp)
            self.interval_box.append(col)
        lim_card.append(self.interval_box)

        self.hold_dur_spin = Gtk.SpinButton.new_with_range(1, 500, 1)
        self.hold_dur_spin.connect("value-changed", self._on_clicker_ui_changed)
        lim_card.append(_labeled_row("Press Dwell Time (ms)", "", self.hold_dur_spin, "How long the mouse button stays held down on each click. Around 20–30ms feels like a real finger."))

        self.start_delay_spin = Gtk.SpinButton.new_with_range(0.0, 60.0, 0.5)
        self.start_delay_spin.set_digits(1)
        self.start_delay_spin.connect("value-changed", self._on_clicker_ui_changed)
        lim_card.append(_labeled_row("Start Delay (sec)", "", self.start_delay_spin, "Waits this many seconds after you press Start so you have time to move your mouse into place."))

        self.repeat_mode_dd = Gtk.DropDown.new_from_strings(["Infinite", "Max Click Count", "Max Duration (sec)"])
        self.repeat_mode_dd.connect("notify::selected", self._on_clicker_ui_changed)
        lim_card.append(_labeled_row("Auto-Stop Rule", "", self.repeat_mode_dd, "Choose whether clicking runs forever, stops after a set number of clicks, or stops after a timer."))

        self.repeat_count_spin = Gtk.SpinButton.new_with_range(1, 1000000, 10)
        self.repeat_count_spin.connect("value-changed", self._on_clicker_ui_changed)
        self.repeat_count_row = _labeled_row("Max Clicks", "", self.repeat_count_spin, "Automatically stops after reaching this exact click count.")
        lim_card.append(self.repeat_count_row)

        self.repeat_dur_spin = Gtk.SpinButton.new_with_range(1.0, 86400.0, 5.0)
        self.repeat_dur_spin.set_digits(1)
        self.repeat_dur_spin.connect("value-changed", self._on_clicker_ui_changed)
        self.repeat_dur_row = _labeled_row("Max Duration (sec)", "", self.repeat_dur_spin, "Automatically stops after running for this many seconds.")
        lim_card.append(self.repeat_dur_row)

        self.pause_key_dd = Gtk.DropDown.new_from_strings(key_labels)
        self.pause_key_dd.connect("notify::selected", self._on_hotkey_dd_changed)
        self.bind_pause_btn = Gtk.Button(label="Bind")
        self.bind_pause_btn.add_css_class("subtle-btn")
        self.bind_pause_btn.connect("clicked", lambda *_: self._start_key_capture("pause"))
        pb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        pb.append(self.pause_key_dd)
        pb.append(self.bind_pause_btn)
        lim_card.append(_labeled_row("Pause / Resume Key", "", pb, "Temporarily pauses clicking without resetting your click counter."))

        self.stop_key_dd = Gtk.DropDown.new_from_strings(key_labels)
        self.stop_key_dd.connect("notify::selected", self._on_hotkey_dd_changed)
        self.bind_stop_btn = Gtk.Button(label="Bind")
        self.bind_stop_btn.add_css_class("subtle-btn")
        self.bind_stop_btn.connect("clicked", lambda *_: self._start_key_capture("stop"))
        sb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        sb.append(self.stop_key_dd)
        sb.append(self.bind_stop_btn)
        lim_card.append(_labeled_row("Emergency Kill Key", "", sb, "Panic button — immediately halts any clicker or macro if it's clicking too fast to hit Stop."))

        self.failsafe_switch = Gtk.Switch()
        self.failsafe_switch.connect("notify::active", self._on_clicker_ui_changed)
        lim_card.append(_labeled_row("Top-Left Corner Failsafe", "", self.failsafe_switch, "If you shove your mouse into the very top-left corner of your screen, clicking stops immediately."))
        page.append(lim_card)

        # 2. Keyboard Integration
        kb_card = _make_card(spacing=10)
        kb_card.append(
            _make_section_header(
                "Keyboard Integration",
                "Press keyboard keys or shortcuts (like Space, E, or Ctrl+R) together with your mouse clicks, or automate keyboard keys by themselves.",
            )
        )
        self.kb_mode_dd = Gtk.DropDown.new_from_strings(["Mouse Only", "Combine Mouse + Keystroke", "Keyboard Only"])
        self.kb_mode_dd.connect("notify::selected", self._on_clicker_ui_changed)
        kb_card.append(_labeled_row("Keyboard Mode", "", self.kb_mode_dd, "Choose whether to click only, press a key alongside clicking, or only press keyboard keys."))

        self.kb_combo_entry = Gtk.Entry(placeholder_text="e.g. Space, E, Ctrl+R")
        self.kb_combo_entry.connect("changed", self._on_clicker_ui_changed)
        self.kb_combo_row = _labeled_row("Key / Shortcut", "", self.kb_combo_entry, "Type any key like Space or E, or join keys with '+' for shortcuts like Ctrl+R or Shift+F.")
        kb_card.append(self.kb_combo_row)

        self.kb_every_spin = Gtk.SpinButton.new_with_range(1, 500, 1)
        self.kb_every_spin.connect("value-changed", self._on_clicker_ui_changed)
        self.kb_every_row = _labeled_row("Press Every N Clicks", "", self.kb_every_spin, "Example: set to 5 to press your keyboard shortcut once after every 5 mouse clicks.")
        kb_card.append(self.kb_every_row)
        page.append(kb_card)

        # 3. Humanization, Patterns & Targeting
        hum_card = _make_card(spacing=10)
        hum_card.append(
            _make_section_header(
                "Human-Like Mode, Patterns & Targeting",
                "Makes clicks look natural instead of robotic by adding tiny random delays and small cursor movements, or lets you click exact screen spots.",
            )
        )
        self.rand_switch = Gtk.Switch()
        self.rand_switch.connect("notify::active", self._on_clicker_ui_changed)
        hum_card.append(_labeled_row("Human-Like Randomization", "", self.rand_switch, "Varies the gap between clicks slightly so games and websites see natural human timing."))

        self.jitter_dist_dd = Gtk.DropDown.new_from_strings(["Gaussian (Most Natural)", "Uniform (Flat Random)"])
        self.jitter_dist_dd.connect("notify::selected", self._on_clicker_ui_changed)
        hum_card.append(_labeled_row("Randomness Style", "", self.jitter_dist_dd, "Gaussian keeps most clicks close to your target speed with occasional slight variations — just like a real hand."))

        self.jitter_spin = Gtk.SpinButton.new_with_range(0.0, 60.0, 1.0)
        self.jitter_spin.set_digits(1)
        self.jitter_spin.connect("value-changed", self._on_clicker_ui_changed)
        hum_card.append(_labeled_row("Timing Jitter (± %)", "", self.jitter_spin, "How much the delay can randomly speed up or slow down. 10–15% is a good natural sweet spot."))

        self.hold_var_spin = Gtk.SpinButton.new_with_range(0.0, 50.0, 1.0)
        self.hold_var_spin.set_digits(1)
        self.hold_var_spin.connect("value-changed", self._on_clicker_ui_changed)
        hum_card.append(_labeled_row("Dwell Variance (± ms)", "", self.hold_var_spin, "Randomly tweaks how long each click is held down by a few milliseconds."))

        self.drift_switch = Gtk.Switch()
        self.drift_switch.connect("notify::active", self._on_clicker_ui_changed)
        hum_card.append(_labeled_row("Micro Cursor Drift", "", self.drift_switch, "Adds tiny 1–2 pixel hand movements between clicks so the cursor isn't frozen on one exact pixel."))

        self.drift_px_spin = Gtk.SpinButton.new_with_range(1, 15, 1)
        self.drift_px_spin.connect("value-changed", self._on_clicker_ui_changed)
        hum_card.append(_labeled_row("Drift Radius (px)", "", self.drift_px_spin, "Maximum number of pixels the cursor can subtly drift per click."))

        self.coord_jitter_spin = Gtk.SpinButton.new_with_range(0, 50, 1)
        self.coord_jitter_spin.connect("value-changed", self._on_clicker_ui_changed)
        hum_card.append(_labeled_row("Target Spread (± px)", "", self.coord_jitter_spin, "When clicking a Fixed Position or Sequence, randomly spreads clicks within this pixel radius."))

        self.pattern_dd = Gtk.DropDown.new_from_strings(["Steady Stream", "Burst Mode", "Butterfly Rhythm", "Multi-Point Sequence"])
        self.pattern_dd.connect("notify::selected", self._on_clicker_ui_changed)
        hum_card.append(_labeled_row("Click Pattern", "", self.pattern_dd, "Steady clicks evenly. Burst fires N clicks then rests. Butterfly mimics two-finger rhythm. Multi-Point clicks a list of spots in order."))

        self.burst_clicks_spin = Gtk.SpinButton.new_with_range(2, 100, 1)
        self.burst_clicks_spin.connect("value-changed", self._on_clicker_ui_changed)
        self.burst_row1 = _labeled_row("Clicks Per Burst", "", self.burst_clicks_spin, "How many rapid clicks fire before taking a short pause.")
        hum_card.append(self.burst_row1)

        self.burst_pause_spin = Gtk.SpinButton.new_with_range(20, 10000, 25)
        self.burst_pause_spin.connect("value-changed", self._on_clicker_ui_changed)
        self.burst_row2 = _labeled_row("Pause Between Bursts (ms)", "", self.burst_pause_spin, "How long to rest (in milliseconds) after each burst.")
        hum_card.append(self.burst_row2)

        self.pos_mode_dd = Gtk.DropDown.new_from_strings(["Follow Cursor", "Fixed Coordinates (X, Y)"])
        self.pos_mode_dd.connect("notify::selected", self._on_clicker_ui_changed)
        hum_card.append(_labeled_row("Targeting Mode", "", self.pos_mode_dd, "Follow Cursor clicks wherever your mouse is. Fixed Coordinates always jumps to one exact X/Y spot on screen."))

        coords_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.fixed_x_spin = Gtk.SpinButton.new_with_range(0, 7680, 10)
        self.fixed_y_spin = Gtk.SpinButton.new_with_range(0, 4320, 10)
        self.fixed_x_spin.connect("value-changed", self._on_clicker_ui_changed)
        self.fixed_y_spin.connect("value-changed", self._on_clicker_ui_changed)
        pick_fixed_btn = Gtk.Button(label="Pick (2s)")
        pick_fixed_btn.add_css_class("subtle-btn")
        pick_fixed_btn.connect("clicked", lambda *_: self._pick_cursor_into(self.fixed_x_spin, self.fixed_y_spin, pick_fixed_btn))
        coords_box.append(Gtk.Label(label="X:"))
        coords_box.append(self.fixed_x_spin)
        coords_box.append(Gtk.Label(label="Y:"))
        coords_box.append(self.fixed_y_spin)
        coords_box.append(pick_fixed_btn)
        self.fixed_coords_row = _labeled_row("Fixed Position", "", coords_box, "Click 'Pick (2s)' and hover your mouse over the spot you want to click — it grabs X and Y automatically.")
        hum_card.append(self.fixed_coords_row)

        # Multi-point sequence
        hum_card.append(_make_section_header("Multi-Point Sequence Targets", "Add multiple screen locations to click one after another when Click Pattern is set to Multi-Point Sequence."))
        add_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.seq_x = Gtk.SpinButton.new_with_range(0, 7680, 10)
        self.seq_x.set_value(960)
        self.seq_y = Gtk.SpinButton.new_with_range(0, 4320, 10)
        self.seq_y.set_value(540)
        self.seq_delay = Gtk.SpinButton.new_with_range(10, 30000, 25)
        self.seq_delay.set_value(150)
        self.seq_btn_dd = Gtk.DropDown.new_from_strings(["left", "right", "middle"])
        pick_seq_btn = Gtk.Button(label="Pick (2s)")
        pick_seq_btn.add_css_class("subtle-btn")
        pick_seq_btn.connect("clicked", lambda *_: self._pick_cursor_into(self.seq_x, self.seq_y, pick_seq_btn))
        add_pt_btn = Gtk.Button(label="+ Target")
        add_pt_btn.add_css_class("subtle-btn")
        add_pt_btn.connect("clicked", self._on_add_sequence_point)
        clr_pt_btn = Gtk.Button(label="Clear")
        clr_pt_btn.add_css_class("subtle-btn")
        clr_pt_btn.connect("clicked", self._on_clear_sequence_points)
        for lbl_s, w in [("X", self.seq_x), ("Y", self.seq_y), ("ms", self.seq_delay), ("Btn", self.seq_btn_dd)]:
            add_bar.append(Gtk.Label(label=lbl_s, css_classes=["cobalt-muted"]))
            add_bar.append(w)
        add_bar.append(pick_seq_btn)
        add_bar.append(add_pt_btn)
        add_bar.append(clr_pt_btn)
        hum_card.append(add_bar)
        self.seq_listbox = Gtk.ListBox()
        self.seq_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        hum_card.append(self.seq_listbox)
        page.append(hum_card)

        # 4. Scheduler & Anti-AFK
        sa_cols = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        sa_cols.set_homogeneous(True)

        sched_card = _make_card(spacing=10)
        sched_card.append(_make_section_header("Scheduled Execution", "Automatically starts and stops clicking at exact times of day (24-hour clock) while you're away."))
        self.sched_sw = Gtk.Switch()
        self.sched_sw.connect("notify::active", self._on_clicker_ui_changed)
        sched_card.append(_labeled_row("Enable Schedule", "", self.sched_sw, "Arms the automatic start/stop timer."))
        self.sched_start_entry = Gtk.Entry(text="09:00")
        self.sched_start_entry.set_width_chars(7)
        self.sched_start_entry.connect("changed", self._on_clicker_ui_changed)
        sched_card.append(_labeled_row("Start Time (HH:MM)", "", self.sched_start_entry, "24-hour time to begin clicking automatically (e.g. 14:30 for 2:30 PM)."))
        self.sched_stop_entry = Gtk.Entry(text="10:00")
        self.sched_stop_entry.set_width_chars(7)
        self.sched_stop_entry.connect("changed", self._on_clicker_ui_changed)
        sched_card.append(_labeled_row("Stop Time (HH:MM)", "", self.sched_stop_entry, "24-hour time to stop clicking automatically."))
        self.sched_daily_sw = Gtk.Switch()
        self.sched_daily_sw.connect("notify::active", self._on_clicker_ui_changed)
        sched_card.append(_labeled_row("Repeat Daily", "", self.sched_daily_sw, "Keep running this schedule every day instead of just once."))
        self.sched_status_lbl = Gtk.Label(label="Schedule inactive", xalign=0.0, css_classes=["code-chip"])
        sched_card.append(self.sched_status_lbl)

        afk_card = _make_card(spacing=10)
        afk_card.append(_make_section_header("Anti-AFK Mode", "Keeps your PC awake and stops games from kicking you for being idle by doing a tiny, harmless wiggle or Shift tap."))
        self.afk_sw = Gtk.Switch()
        self.afk_sw.connect("notify::active", self._on_clicker_ui_changed)
        afk_card.append(_labeled_row("Enable Anti-AFK", "", self.afk_sw, "Runs quietly in the background even when the main clicker is stopped."))
        self.afk_int_spin = Gtk.SpinButton.new_with_range(5, 600, 5)
        self.afk_int_spin.connect("value-changed", self._on_clicker_ui_changed)
        afk_card.append(_labeled_row("Every N Seconds", "", self.afk_int_spin, "How often to do a small anti-idle action (adds slight randomness automatically)."))
        self.afk_wiggle_sw = Gtk.Switch()
        self.afk_wiggle_sw.connect("notify::active", self._on_clicker_ui_changed)
        afk_card.append(_labeled_row("Micro Wiggle", "", self.afk_wiggle_sw, "Moves the mouse 2 pixels right then 2 pixels back so your cursor stays in place."))
        self.afk_key_sw = Gtk.Switch()
        self.afk_key_sw.connect("notify::active", self._on_clicker_ui_changed)
        afk_card.append(_labeled_row("Harmless Key Tap", "", self.afk_key_sw, "Taps a safe key like Shift so your screen won't lock or time out."))
        self.afk_key_entry = Gtk.Entry(text="KEY_LEFTSHIFT")
        self.afk_key_entry.set_width_chars(12)
        self.afk_key_entry.connect("changed", self._on_clicker_ui_changed)
        afk_card.append(_labeled_row("Anti-AFK Key", "", self.afk_key_entry, "Which key to tap (e.g. Shift, F15, or Space)."))

        sa_cols.append(sched_card)
        sa_cols.append(afk_card)
        page.append(sa_cols)
        return page

    # ---------------------------------------------------------- 3. Macros View
    def _build_macro_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        t_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        t_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        t_row.append(Gtk.Label(label="Macros", xalign=0.0, css_classes=["cobalt-page-title"]))
        t_row.append(
            _make_help_btn(
                "Macro Recorder & Editor",
                "Record a sequence of real mouse clicks, movements, scrolls, and keystrokes, then replay it anytime. You can also edit or reorder steps manually.",
            )
        )
        self.macro_status_lbl = Gtk.Label(label="Record live actions or build a step-by-step macro.", xalign=0.0, css_classes=["cobalt-muted"])
        t_col.append(t_row)
        t_col.append(self.macro_status_lbl)

        self.rec_btn = Gtk.Button(label="● Record")
        self.rec_btn.add_css_class("subtle-btn")
        self.rec_btn.set_valign(Gtk.Align.CENTER)
        self.rec_btn.connect("clicked", self._on_toggle_record_macro)

        self.play_macro_btn = Gtk.Button(label="▶ Play")
        self.play_macro_btn.add_css_class("primary-action")
        self.play_macro_btn.set_valign(Gtk.Align.CENTER)
        self.play_macro_btn.connect("clicked", self._on_play_macro)

        head.append(t_col)
        head.append(self.rec_btn)
        head.append(self.play_macro_btn)
        page.append(head)

        ctrl_card = _make_card(spacing=10)
        ctrl_card.append(_make_section_header("Playback Settings", "Adjust how fast the macro plays back, how many times it repeats (0 = forever), and whether mouse movement is recorded."))
        row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.macro_name_entry = Gtk.Entry(text="Quick Macro", hexpand=True)
        self.macro_speed_spin = Gtk.SpinButton.new_with_range(0.25, 4.0, 0.25)
        self.macro_speed_spin.set_digits(2)
        self.macro_speed_spin.set_value(1.0)
        self.macro_loops_spin = Gtk.SpinButton.new_with_range(0, 10000, 1)
        self.macro_loops_spin.set_value(1)
        self.rec_moves_sw = Gtk.Switch()
        self.rec_moves_sw.set_active(True)
        for lbl_s, w in [("Name", self.macro_name_entry), ("Speed", self.macro_speed_spin), ("Loops (0=∞)", self.macro_loops_spin), ("Moves", self.rec_moves_sw)]:
            row1.append(Gtk.Label(label=lbl_s, css_classes=["cobalt-muted"]))
            row1.append(w)
        ctrl_card.append(row1)

        io_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        for lbl, cb in [
            ("Save", self._on_save_macro),
            ("Export", self._on_export_macro),
            ("Import", self._on_import_macro),
            ("Clear", self._on_clear_macro),
        ]:
            b = Gtk.Button(label=lbl)
            b.add_css_class("subtle-btn")
            b.connect("clicked", cb)
            io_row.append(b)
        ctrl_card.append(io_row)
        page.append(ctrl_card)

        add_card = _make_card(spacing=8)
        add_card.append(_make_section_header("Insert Step", "Add a single click, move, scroll, keystroke, or pause into your macro without re-recording everything."))
        step_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.m_action_dd = Gtk.DropDown.new_from_strings(["click", "move_abs", "move_rel", "scroll", "key", "combo", "delay"])
        self.m_btn_dd = Gtk.DropDown.new_from_strings(["left", "right", "middle", "side1", "side2"])
        self.m_key_entry = Gtk.Entry(text="Space")
        self.m_key_entry.set_width_chars(8)
        self.m_x_spin = Gtk.SpinButton.new_with_range(-4000, 7680, 10)
        self.m_y_spin = Gtk.SpinButton.new_with_range(-4000, 4320, 10)
        self.m_delay_spin = Gtk.SpinButton.new_with_range(5, 60000, 25)
        self.m_delay_spin.set_value(100)
        for lbl_s, w in [("Type", self.m_action_dd), ("Btn", self.m_btn_dd), ("Key", self.m_key_entry), ("X", self.m_x_spin), ("Y", self.m_y_spin), ("ms", self.m_delay_spin)]:
            step_bar.append(Gtk.Label(label=lbl_s, css_classes=["cobalt-muted"]))
            step_bar.append(w)
        add_card.append(step_bar)

        bar2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        pick_m_btn = Gtk.Button(label="Pick X/Y (2s)")
        pick_m_btn.add_css_class("subtle-btn")
        pick_m_btn.connect("clicked", lambda *_: self._pick_cursor_into(self.m_x_spin, self.m_y_spin, pick_m_btn))
        add_step_btn = Gtk.Button(label="+ Add Step")
        add_step_btn.add_css_class("primary-action")
        add_step_btn.connect("clicked", self._on_add_macro_step)
        bar2.append(pick_m_btn)
        bar2.append(add_step_btn)
        add_card.append(bar2)
        page.append(add_card)

        split = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        steps_card = _make_card(spacing=8)
        steps_card.set_hexpand(True)
        steps_card.append(_make_section_header("Timeline", "Steps run from top to bottom. Use ↑ / ↓ to reorder, Dup to copy a step, or × to remove it."))
        self.macro_steps_listbox = Gtk.ListBox()
        self.macro_steps_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        steps_card.append(self.macro_steps_listbox)

        saved_card = _make_card(spacing=8)
        saved_card.set_size_request(230, -1)
        saved_card.append(_make_section_header("Saved Macros", "Click Load to open a saved macro for editing or playback."))
        self.saved_macros_listbox = Gtk.ListBox()
        self.saved_macros_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        saved_card.append(self.saved_macros_listbox)

        split.append(steps_card)
        split.append(saved_card)
        page.append(split)

        self._refresh_macro_steps_ui()
        return page

    # ------------------------------------------------------- 4. Mouse RGB View
    def _build_rgb_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        t_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        t_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        t_row.append(Gtk.Label(label="Mouse RGB", xalign=0.0, css_classes=["cobalt-page-title"]))
        t_row.append(
            _make_help_btn(
                "Mouse RGB Control",
                "Automatically connects to your mouse RGB in the background. Pick any color swatch or lighting mode like Breathing or Click Pulse.",
            )
        )
        self.rgb_status_lbl = Gtk.Label(label="Connecting to Mouse RGB...", xalign=0.0, wrap=True, css_classes=["cobalt-muted"])
        t_col.append(t_row)
        t_col.append(self.rgb_status_lbl)

        rescan_btn = Gtk.Button(label="Rescan")
        rescan_btn.add_css_class("subtle-btn")
        rescan_btn.set_valign(Gtk.Align.CENTER)
        rescan_btn.connect("clicked", lambda *_: self._rescan_rgb())
        head.append(t_col)
        head.append(rescan_btn)
        page.append(head)

        main_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)

        preview_card = _make_card(elevated=True, spacing=10)
        preview_card.set_size_request(235, -1)
        preview_card.append(_make_section_header("Live Preview", "Shows the exact color and animation being sent to your mouse in real time."))
        self.mouse_preview = MouseRGBPreview()
        self.mouse_preview.set_halign(Gtk.Align.CENTER)
        preview_card.append(self.mouse_preview)

        self.rgb_hex_live_lbl = Gtk.Label(label="#2563EB", halign=Gtk.Align.CENTER, css_classes=["code-chip"])
        preview_card.append(self.rgb_hex_live_lbl)

        swatch_grid = Gtk.FlowBox()
        swatch_grid.set_max_children_per_line(4)
        swatch_grid.set_selection_mode(Gtk.SelectionMode.NONE)
        swatch_grid.set_row_spacing(8)
        swatch_grid.set_column_spacing(8)
        for hx, tooltip in RGB_SWATCHES:
            sb = Gtk.Button()
            sb.set_tooltip_text(f"{tooltip} ({hx})")
            sb.add_css_class("swatch-btn")
            prov = Gtk.CssProvider()
            prov.load_from_data(f"button {{ background-color: {hx}; background-image: none; }}".encode("utf-8"))
            sb.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
            sb.connect("clicked", lambda _b, c=hx: self._apply_swatch_color(c))
            swatch_grid.append(sb)
        preview_card.append(swatch_grid)
        main_row.append(preview_card)

        ctrl_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, hexpand=True)

        dev_card = _make_card(spacing=10)
        self.rgb_enable_switch = Gtk.Switch()
        self.rgb_enable_switch.connect("notify::active", self._on_rgb_ui_changed)
        dev_card.append(_labeled_row("Enable RGB", "", self.rgb_enable_switch, "Turns mouse LED lighting on or off."))

        self.rgb_device_dd = Gtk.DropDown.new_from_strings(["Connecting..."])
        self.rgb_device_dd.connect("notify::selected", self._on_rgb_device_selected)
        dev_card.append(_labeled_row("Device", "", self.rgb_device_dd, "Your mouse is detected and connected automatically in the background."))
        ctrl_col.append(dev_card)

        fx_card = _make_card(spacing=10)
        self.rgb_mode_dd = Gtk.DropDown.new_from_strings([
            "Static", "Breathing", "Spectrum Cycle", "Reactive (Idle vs. Clicking)", "Click Pulse", "Off",
        ])
        self.rgb_mode_dd.connect("notify::selected", self._on_rgb_ui_changed)
        fx_card.append(_labeled_row("Effect Mode", "", self.rgb_mode_dd, "Static = one solid color. Breathing = gentle fade. Click Pulse = flashes brighter every time you click."))

        self.rgb_sync_switch = Gtk.Switch()
        self.rgb_sync_switch.connect("notify::active", self._on_rgb_ui_changed)
        fx_card.append(_labeled_row("Sync with Clicker", "", self.rgb_sync_switch, "Automatically switches your mouse to the Active Color whenever the autoclicker is running."))

        color_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.rgb_primary_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.rgb_primary_btn.connect("notify::rgba", self._on_rgb_ui_changed)
        self.rgb_active_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.rgb_active_btn.connect("notify::rgba", self._on_rgb_ui_changed)
        self.rgb_secondary_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.rgb_secondary_btn.connect("notify::rgba", self._on_rgb_ui_changed)
        for lbl_c, btn_c in [("Primary", self.rgb_primary_btn), ("Active", self.rgb_active_btn), ("Valley", self.rgb_secondary_btn)]:
            color_row.append(Gtk.Label(label=lbl_c, css_classes=["cobalt-muted"]))
            color_row.append(btn_c)
        fx_card.append(_labeled_row("Colors", "", color_row, "Primary = normal resting color. Active = color while clicking/pulsing. Valley = low-point color for Breathing."))

        self.rgb_bright_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.rgb_bright_scale.set_size_request(180, -1)
        self.rgb_bright_scale.set_draw_value(True)
        self.rgb_bright_scale.set_value_pos(Gtk.PositionType.RIGHT)
        self.rgb_bright_scale.connect("value-changed", self._on_rgb_ui_changed)
        fx_card.append(_labeled_row("Brightness (%)", "", self.rgb_bright_scale, "Controls how bright your mouse LEDs shine (0% = off, 100% = full)."))

        self.rgb_speed_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 100, 1)
        self.rgb_speed_scale.set_size_request(180, -1)
        self.rgb_speed_scale.set_draw_value(True)
        self.rgb_speed_scale.set_value_pos(Gtk.PositionType.RIGHT)
        self.rgb_speed_scale.connect("value-changed", self._on_rgb_ui_changed)
        fx_card.append(_labeled_row("Speed", "", self.rgb_speed_scale, "How fast Breathing, Spectrum Cycle, or Click Pulse animations move."))

        ctrl_col.append(fx_card)
        main_row.append(ctrl_col)
        page.append(main_row)
        return page

    # -------------------------------------------------------- 5. Settings View
    def _build_settings_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)

        t_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        t_row.append(Gtk.Label(label="Settings & Profiles", xalign=0.0, css_classes=["cobalt-page-title"]))
        t_row.append(_make_help_btn("Settings", "Customize how CobaltClick looks (Sidebar vs Top Bar, blue-black palette, audio chimes), manage profiles, and check Arch Linux permissions."))
        page.append(t_row)

        ui_card = _make_card(spacing=10)
        ui_card.append(_make_section_header("Layout, Theme & Audio"))

        self.nav_layout_dd = Gtk.DropDown.new_from_strings(["Sidebar (Left Rail)", "Top Bar (Horizontal)"])
        self.nav_layout_dd.connect("notify::selected", self._on_theme_ui_changed)
        ui_card.append(_labeled_row("Navigation Bar", "", self.nav_layout_dd, "Put the navigation tabs on the left side (Sidebar) or across the top (Top Bar)."))

        self.show_adv_tab_sw = Gtk.Switch()
        self.show_adv_tab_sw.connect("notify::active", self._on_theme_ui_changed)
        ui_card.append(_labeled_row("Show Advanced Tab", "", self.show_adv_tab_sw, "Hidden by default to keep CobaltClick simple. Turn on to access Humanization, Keyboard Combos, Scheduler, and Anti-AFK."))

        self.show_macros_tab_sw = Gtk.Switch()
        self.show_macros_tab_sw.connect("notify::active", self._on_theme_ui_changed)
        ui_card.append(_labeled_row("Show Macros Tab", "", self.show_macros_tab_sw, "Hidden by default. Turn on to record and edit multi-step mouse & keyboard macros."))

        preset_labels = [v["label"] for v in ACCENT_PRESETS.values()]
        self.accent_dd = Gtk.DropDown.new_from_strings(preset_labels)
        self.accent_dd.connect("notify::selected", self._on_theme_ui_changed)
        ui_card.append(_labeled_row("Blue-Black Palette", "", self.accent_dd, "Pick your favorite subtle blue-black accent shade."))

        custom_accent_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.use_custom_accent_sw = Gtk.Switch()
        self.use_custom_accent_sw.connect("notify::active", self._on_theme_ui_changed)
        self.custom_accent_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.custom_accent_btn.connect("notify::rgba", self._on_theme_ui_changed)
        custom_accent_box.append(self.use_custom_accent_sw)
        custom_accent_box.append(self.custom_accent_btn)
        ui_card.append(_labeled_row("Custom Accent", "", custom_accent_box, "Override the preset with any custom highlight color you want."))

        self.density_dd = Gtk.DropDown.new_from_strings(["Comfortable", "Compact"])
        self.density_dd.connect("notify::selected", self._on_theme_ui_changed)
        ui_card.append(_labeled_row("Density", "", self.density_dd, "Compact shrinks spacing so more fits on screen at once."))

        self.radius_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 4, 18, 1)
        self.radius_scale.set_size_request(160, -1)
        self.radius_scale.set_draw_value(True)
        self.radius_scale.set_value_pos(Gtk.PositionType.RIGHT)
        self.radius_scale.connect("value-changed", self._on_theme_ui_changed)
        ui_card.append(_labeled_row("Corner Radius (px)", "", self.radius_scale, "Adjust how sharp or rounded the cards and buttons look."))

        self.opacity_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.75, 1.0, 0.01)
        self.opacity_scale.set_size_request(160, -1)
        self.opacity_scale.set_draw_value(True)
        self.opacity_scale.set_value_pos(Gtk.PositionType.RIGHT)
        self.opacity_scale.connect("value-changed", self._on_theme_ui_changed)
        ui_card.append(_labeled_row("Window Opacity", "", self.opacity_scale, "Make the window slightly see-through on Hyprland/Wayland."))

        audio_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.audio_sw = Gtk.Switch()
        self.audio_sw.connect("notify::active", self._on_theme_ui_changed)
        test_audio_btn = Gtk.Button(label="Test")
        test_audio_btn.add_css_class("subtle-btn")
        test_audio_btn.connect("clicked", lambda *_: self._test_audio())
        audio_box.append(self.audio_sw)
        audio_box.append(test_audio_btn)
        ui_card.append(_labeled_row("Audio Cues", "", audio_box, "Plays a soft beep when clicking starts, pauses, or stops so you know it's active without looking."))
        page.append(ui_card)

        prof_card = _make_card(spacing=10)
        prof_card.append(_make_section_header("Profiles", "Save different setups (like 'PvP' vs 'AFK Farm') and switch between them with one click."))
        p_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.prof_name_entry = Gtk.Entry(placeholder_text="Profile name", hexpand=True)
        self.prof_desc_entry = Gtk.Entry(placeholder_text="Short note", hexpand=True)
        save_p = Gtk.Button(label="Save")
        save_p.add_css_class("primary-action")
        save_p.connect("clicked", self._on_save_profile)
        exp_p = Gtk.Button(label="Export")
        exp_p.add_css_class("subtle-btn")
        exp_p.connect("clicked", self._on_export_profile)
        imp_p = Gtk.Button(label="Import")
        imp_p.add_css_class("subtle-btn")
        imp_p.connect("clicked", self._on_import_profile)
        for w in (self.prof_name_entry, self.prof_desc_entry, save_p, exp_p, imp_p):
            p_bar.append(w)
        prof_card.append(p_bar)
        self.profiles_listbox = Gtk.ListBox()
        self.profiles_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        prof_card.append(self.profiles_listbox)
        page.append(prof_card)

        sys_exp = Gtk.Expander(label="Arch Linux System & Diagnostics")
        sys_exp.set_expanded(False)
        sys_card = _make_card(spacing=10)
        sys_card.set_margin_top(8)

        self.backend_dd = Gtk.DropDown.new_from_strings([
            "Auto (uinput → ydotool → xdotool)",
            "uinput (Native Kernel)",
            "ydotool",
            "xdotool (X11)",
            "Simulation (Dry-Run)",
        ])
        self.backend_dd.connect("notify::selected", self._on_clicker_ui_changed)
        sys_card.append(_labeled_row("Input Backend", "", self.backend_dd, "How CobaltClick sends mouse clicks to Arch Linux. 'Auto' picks uinput, which works best on Wayland & Hyprland."))

        self.hk_status_lbl = Gtk.Label(label="", xalign=0.0, css_classes=["cobalt-muted"])
        sys_card.append(_labeled_row("Global Hotkeys", "", self.hk_status_lbl, "Shows whether hotkeys work globally even when another app or game is focused."))

        d_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        d_top.append(_make_section_header("Diagnostics", "Checks your Arch Linux permissions and gives copyable fix commands if anything is missing."))
        ref_btn = Gtk.Button(label="Re-check")
        ref_btn.add_css_class("subtle-btn")
        ref_btn.connect("clicked", lambda *_: self._refresh_diagnostics())
        d_top.append(ref_btn)
        sys_card.append(d_top)

        self.diag_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sys_card.append(self.diag_box)
        sys_exp.set_child(sys_card)
        page.append(sys_exp)

        self._refresh_profiles_list()
        return page

    # ------------------------------------------------- 6. Updates & Changelog
    def _build_updates_view(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        t_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        t_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        t_row.append(Gtk.Label(label="Updates & Changelog", xalign=0.0, css_classes=["cobalt-page-title"]))
        t_row.append(
            _make_help_btn(
                "Auto-Updater",
                "Checks GitHub for newer versions of CobaltClick and updates the app in one click without losing your saved profiles or settings.",
            )
        )
        self.upd_status_lbl = Gtk.Label(
            label=f"Installed: v{__version__}  •  Install type: {self.updater.detect_install_mode()}",
            xalign=0.0,
            wrap=True,
            css_classes=["cobalt-muted"],
        )
        t_col.append(t_row)
        t_col.append(self.upd_status_lbl)

        self.upd_check_btn = Gtk.Button(label="Check for Updates")
        self.upd_check_btn.add_css_class("subtle-btn")
        self.upd_check_btn.set_valign(Gtk.Align.CENTER)
        self.upd_check_btn.connect("clicked", lambda *_: self._check_for_updates(silent=False))

        self.upd_now_btn = Gtk.Button(label="Update Now")
        self.upd_now_btn.add_css_class("primary-action")
        self.upd_now_btn.set_valign(Gtk.Align.CENTER)
        self.upd_now_btn.connect("clicked", lambda *_: self._run_auto_update())

        self.upd_restart_btn = Gtk.Button(label="Restart App")
        self.upd_restart_btn.add_css_class("primary-action")
        self.upd_restart_btn.set_valign(Gtk.Align.CENTER)
        self.upd_restart_btn.set_visible(False)
        self.upd_restart_btn.connect("clicked", lambda *_: self._restart_app())

        head.append(t_col)
        head.append(self.upd_check_btn)
        head.append(self.upd_now_btn)
        head.append(self.upd_restart_btn)
        page.append(head)

        # Version / Status banner card
        ver_card = _make_card(elevated=True, spacing=6)
        self.upd_banner_lbl = Gtk.Label(
            label=f"You are running CobaltClick v{__version__}. Click 'Check for Updates' to check GitHub.",
            xalign=0.0,
            wrap=True,
        )
        ver_card.append(self.upd_banner_lbl)
        page.append(ver_card)

        # Changelog card
        cl_card = _make_card(spacing=8)
        cl_card.append(_make_section_header("Changelog", "What's new in each CobaltClick release."))
        self.changelog_lbl = Gtk.Label(
            label=self.updater.local_changelog(),
            xalign=0.0,
            wrap=True,
            selectable=True,
        )
        self.changelog_lbl.add_css_class("cobalt-muted")
        cl_card.append(self.changelog_lbl)
        page.append(cl_card)

        # Recent Commits card
        cm_card = _make_card(spacing=8)
        cm_card.append(_make_section_header("Recent GitHub Changes", "Latest commits published to codewithsiddhart/CobaltClick."))
        self.commits_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.commits_box.append(Gtk.Label(label="Click 'Check for Updates' to load recent commits.", xalign=0.0, css_classes=["cobalt-muted"]))
        cm_card.append(self.commits_box)
        page.append(cm_card)
        return page

    def _silent_startup_update_check(self) -> bool:
        self._check_for_updates(silent=True)
        return False

    def _check_for_updates(self, silent: bool = False) -> None:
        if not silent:
            self.upd_check_btn.set_sensitive(False)
            self.upd_banner_lbl.set_text("Checking GitHub for updates...")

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
                self.upd_banner_lbl.set_text(res.error or "Could not check for updates right now.")
            return False

        self.upd_status_lbl.set_text(
            f"Installed: v{res.current_version}  •  Latest on GitHub: v{res.remote_version}  •  Mode: {res.install_mode}"
        )

        # Update tab badge if update available
        tab_lbl = "Updates •" if res.update_available else "Updates"
        for group in (self._sidebar_btns, self._topbar_btns):
            if "updates" in group:
                group["updates"].set_label(tab_lbl)

        if res.update_available:
            self.upd_banner_lbl.set_markup(
                f"<b>Update available!</b>  Latest on GitHub is <b>v{GLib.markup_escape_text(res.remote_version)}</b>. Click <b>Update Now</b> to install automatically."
            )
            self.upd_now_btn.set_label("Update Now")
        else:
            self.upd_banner_lbl.set_text(f"CobaltClick v{res.current_version} is up to date!")
            self.upd_now_btn.set_label("Reinstall Latest")

        # Populate commits list
        while (child := self.commits_box.get_first_child()) is not None:
            self.commits_box.remove(child)
        if not res.commits:
            self.commits_box.append(Gtk.Label(label="No commit history available.", xalign=0.0, css_classes=["cobalt-muted"]))
        else:
            for sha, date, msg in res.commits:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                chip = Gtk.Label(label=sha, css_classes=["code-chip"])
                row.append(chip)
                row.append(Gtk.Label(label=f"{date}  —  {msg}", xalign=0.0, wrap=True, hexpand=True))
                self.commits_box.append(row)
        return False

    def _run_auto_update(self) -> None:
        self.upd_now_btn.set_sensitive(False)
        self.upd_check_btn.set_sensitive(False)
        self.upd_banner_lbl.set_text("Downloading and installing latest CobaltClick update...")

        def worker() -> None:
            ok, msg = self.updater.perform_update()
            GLib.idle_add(self._on_auto_update_done, ok, msg)

        threading.Thread(target=worker, name="CobaltAutoUpdate", daemon=True).start()

    def _on_auto_update_done(self, ok: bool, msg: str) -> bool:
        self.upd_now_btn.set_sensitive(True)
        self.upd_check_btn.set_sensitive(True)
        self.upd_banner_lbl.set_text(msg)
        if ok:
            self.upd_restart_btn.set_visible(True)
            for group in (self._sidebar_btns, self._topbar_btns):
                if "updates" in group:
                    group["updates"].set_label("Updates")
        return False

    def _restart_app(self) -> None:
        import os
        import sys

        main_py = str(self.updater.app_root / "main.py")
        self._on_close_request()
        os.execv(sys.executable, [sys.executable, main_py])

    # -------------------------------------------------------- UI <-> Model Sync
    def _load_profile_into_ui(self, prof: Profile) -> None:
        self._syncing_ui = True
        try:
            c = prof.clicker
            r = prof.rgb
            t = self.store.theme

            self.header_profile_lbl.set_text(f"Profile: {prof.name}")
            self.prof_name_entry.set_text(prof.name)
            self.prof_desc_entry.set_text(prof.description)

            key_codes = [k for k, _ in COMMON_KEYS]
            self.gaming_sw.set_active(c.gaming_mode_enabled)
            self.gaming_key_dd.set_selected(key_codes.index(c.gaming_trigger_key) if c.gaming_trigger_key in key_codes else 21)
            self.gaming_count_spin.set_value(c.gaming_clicks_per_press)
            gout_order = ["left", "right", "middle"]
            self.gaming_out_dd.set_selected(gout_order.index(c.gaming_output_button) if c.gaming_output_button in gout_order else 0)
            self.gaming_delay_spin.set_value(c.gaming_delay_ms)

            self.rate_mode_dd.set_selected(0 if c.rate_mode == "cps" else 1)
            self.cps_scale.set_value(min(100.0, c.cps))
            self.cps_spin.set_value(c.cps)
            self.int_h.set_value(c.interval_hours)
            self.int_m.set_value(c.interval_minutes)
            self.int_s.set_value(c.interval_seconds)
            self.int_ms.set_value(c.interval_ms)

            btn_order = ["left", "right", "middle", "side1", "side2", "scroll_up", "scroll_down"]
            cur_btn = {"extra": "side1", "side": "side2"}.get(c.button, c.button)
            self.button_dd.set_selected(btn_order.index(cur_btn) if cur_btn in btn_order else 0)
            ct_order = ["single", "double", "triple", "hold"]
            self.click_type_dd.set_selected(ct_order.index(c.click_type) if c.click_type in ct_order else 0)
            self.hold_dur_spin.set_value(c.hold_duration_ms)
            self.start_delay_spin.set_value(c.start_delay_sec)

            kb_order = ["none", "with_click", "key_only"]
            self.kb_mode_dd.set_selected(kb_order.index(c.keyboard_mode) if c.keyboard_mode in kb_order else 0)
            self.kb_combo_entry.set_text(c.keyboard_combo)
            self.kb_every_spin.set_value(c.keyboard_every_n)

            self.activation_dd.set_selected(0 if c.activation_mode == "toggle" else 1)
            rep_order = ["infinite", "count", "duration"]
            self.repeat_mode_dd.set_selected(rep_order.index(c.repeat_mode) if c.repeat_mode in rep_order else 0)
            self.repeat_count_spin.set_value(c.repeat_count)
            self.repeat_dur_spin.set_value(c.repeat_duration_sec)
            self.failsafe_switch.set_active(c.corner_failsafe)

            self.trigger_key_dd.set_selected(key_codes.index(c.trigger_key) if c.trigger_key in key_codes else 5)
            self.pause_key_dd.set_selected(key_codes.index(c.pause_key) if c.pause_key in key_codes else 6)
            self.stop_key_dd.set_selected(key_codes.index(c.emergency_stop_key) if c.emergency_stop_key in key_codes else 7)

            self.sched_sw.set_active(c.schedule_enabled)
            self.sched_start_entry.set_text(c.schedule_start)
            self.sched_stop_entry.set_text(c.schedule_stop)
            self.sched_daily_sw.set_active(c.schedule_daily)

            self.afk_sw.set_active(c.afk_enabled)
            self.afk_int_spin.set_value(c.afk_interval_sec)
            self.afk_wiggle_sw.set_active(c.afk_wiggle)
            self.afk_key_sw.set_active(c.afk_key_enabled)
            self.afk_key_entry.set_text(c.afk_key)

            self.rand_switch.set_active(c.randomize_enabled)
            self.jitter_dist_dd.set_selected(0 if c.jitter_distribution == "gaussian" else 1)
            self.jitter_spin.set_value(c.jitter_percent)
            self.hold_var_spin.set_value(c.hold_variance_ms)
            self.drift_switch.set_active(c.micro_drift_enabled)
            self.drift_px_spin.set_value(c.micro_drift_px)
            self.coord_jitter_spin.set_value(c.coord_jitter_px)

            pat_order = ["steady", "burst", "butterfly", "sequence"]
            self.pattern_dd.set_selected(pat_order.index(c.pattern_mode) if c.pattern_mode in pat_order else 0)
            self.burst_clicks_spin.set_value(c.burst_clicks)
            self.burst_pause_spin.set_value(c.burst_pause_ms)
            self.pos_mode_dd.set_selected(0 if c.position_mode == "cursor" else 1)
            self.fixed_x_spin.set_value(c.fixed_x)
            self.fixed_y_spin.set_value(c.fixed_y)

            be_order = ["auto", "uinput", "ydotool", "xdotool", "dryrun"]
            self.backend_dd.set_selected(be_order.index(c.backend) if c.backend in be_order else 0)

            self.rgb_enable_switch.set_active(r.enabled)
            rm_order = ["static", "breathing", "cycle", "reactive_state", "click_pulse", "off"]
            self.rgb_mode_dd.set_selected(rm_order.index(r.mode) if r.mode in rm_order else 0)
            self.rgb_sync_switch.set_active(r.sync_with_clicker)
            self.rgb_primary_btn.set_rgba(_rgba_from_hex(r.primary_color))
            self.rgb_active_btn.set_rgba(_rgba_from_hex(r.active_color))
            self.rgb_secondary_btn.set_rgba(_rgba_from_hex(r.secondary_color))
            self.rgb_bright_scale.set_value(r.brightness)
            self.rgb_speed_scale.set_value(r.speed)

            self.nav_layout_dd.set_selected(1 if t.nav_layout == "topbar" else 0)
            self.show_adv_tab_sw.set_active(t.show_advanced_tab)
            self.show_macros_tab_sw.set_active(t.show_macros_tab)
            preset_keys = list(ACCENT_PRESETS.keys())
            self.accent_dd.set_selected(preset_keys.index(t.accent_preset) if t.accent_preset in preset_keys else 0)
            self.use_custom_accent_sw.set_active(t.use_custom_accent)
            self.custom_accent_btn.set_rgba(_rgba_from_hex(t.custom_accent))
            self.density_dd.set_selected(0 if t.density == "comfortable" else 1)
            self.radius_scale.set_value(t.corner_radius)
            self.opacity_scale.set_value(t.window_opacity)
            self.audio_sw.set_active(t.sound_feedback)

            self._refresh_sequence_list()
            self._update_conditional_visibility()
            self._update_hotkey_labels()
        finally:
            self._syncing_ui = False

    def _update_conditional_visibility(self) -> None:
        is_cps = self.rate_mode_dd.get_selected() == 0
        self.cps_box.set_visible(is_cps)
        self.cps_presets_box.set_visible(is_cps)
        self.interval_box.set_visible(not is_cps)

        kb_idx = self.kb_mode_dd.get_selected()
        self.kb_combo_row.set_visible(kb_idx > 0)
        self.kb_every_row.set_visible(kb_idx == 1)

        rep_idx = self.repeat_mode_dd.get_selected()
        self.repeat_count_row.set_visible(rep_idx == 1)
        self.repeat_dur_row.set_visible(rep_idx == 2)

        is_burst = self.pattern_dd.get_selected() == 1
        self.burst_row1.set_visible(is_burst)
        self.burst_row2.set_visible(is_burst)

        self.fixed_coords_row.set_visible(self.pos_mode_dd.get_selected() == 1)

    def _set_cps_preset(self, val: float) -> None:
        self.rate_mode_dd.set_selected(0)
        self.cps_spin.set_value(val)
        self.cps_scale.set_value(min(100.0, val))

    def _nudge_cps(self, delta: float) -> None:
        self.cps_spin.set_value(max(1.0, min(500.0, self.profile.clicker.cps + delta)))

    def _pick_cursor_into(self, x_spin: Gtk.SpinButton, y_spin: Gtk.SpinButton, btn: Gtk.Button) -> None:
        orig = btn.get_label() or "Pick (2s)"
        btn.set_sensitive(False)
        btn.set_label("Hover (2s)...")

        def finish() -> bool:
            pos = get_cursor_position()
            if pos is not None:
                x_spin.set_value(pos[0])
                y_spin.set_value(pos[1])
                btn.set_label(f"({pos[0]}, {pos[1]})")
            else:
                btn.set_label("N/A")
            GLib.timeout_add(1200, lambda: (btn.set_label(orig), btn.set_sensitive(True), False)[2])
            return False

        GLib.timeout_add(2000, finish)

    def _on_cps_scale_changed(self, scale: Gtk.Scale) -> None:
        if self._syncing_ui:
            return
        self._syncing_ui = True
        self.cps_spin.set_value(scale.get_value())
        self._syncing_ui = False
        self._on_clicker_ui_changed()

    def _on_cps_spin_changed(self, spin: Gtk.SpinButton) -> None:
        if self._syncing_ui:
            return
        self._syncing_ui = True
        self.cps_scale.set_value(min(100.0, spin.get_value()))
        self._syncing_ui = False
        self._on_clicker_ui_changed()

    def _on_clicker_ui_changed(self, *_args) -> None:
        if self._syncing_ui:
            return
        c = self.profile.clicker
        c.gaming_mode_enabled = self.gaming_sw.get_active()
        c.gaming_clicks_per_press = int(self.gaming_count_spin.get_value())
        c.gaming_output_button = ["left", "right", "middle"][self.gaming_out_dd.get_selected()]
        c.gaming_delay_ms = float(self.gaming_delay_spin.get_value())

        c.rate_mode = "cps" if self.rate_mode_dd.get_selected() == 0 else "interval"
        c.cps = float(self.cps_spin.get_value())
        c.interval_hours = int(self.int_h.get_value())
        c.interval_minutes = int(self.int_m.get_value())
        c.interval_seconds = int(self.int_s.get_value())
        c.interval_ms = float(self.int_ms.get_value())

        c.button = ["left", "right", "middle", "side1", "side2", "scroll_up", "scroll_down"][self.button_dd.get_selected()]
        c.click_type = ["single", "double", "triple", "hold"][self.click_type_dd.get_selected()]
        c.hold_duration_ms = float(self.hold_dur_spin.get_value())
        c.start_delay_sec = float(self.start_delay_spin.get_value())

        c.keyboard_mode = ["none", "with_click", "key_only"][self.kb_mode_dd.get_selected()]
        c.keyboard_combo = self.kb_combo_entry.get_text().strip()
        c.keyboard_every_n = int(self.kb_every_spin.get_value())

        c.activation_mode = "toggle" if self.activation_dd.get_selected() == 0 else "hold"
        c.repeat_mode = ["infinite", "count", "duration"][self.repeat_mode_dd.get_selected()]
        c.repeat_count = int(self.repeat_count_spin.get_value())
        c.repeat_duration_sec = float(self.repeat_dur_spin.get_value())
        c.corner_failsafe = self.failsafe_switch.get_active()

        c.schedule_enabled = self.sched_sw.get_active()
        c.schedule_start = self.sched_start_entry.get_text().strip()
        c.schedule_stop = self.sched_stop_entry.get_text().strip()
        c.schedule_daily = self.sched_daily_sw.get_active()

        c.afk_enabled = self.afk_sw.get_active()
        c.afk_interval_sec = int(self.afk_int_spin.get_value())
        c.afk_wiggle = self.afk_wiggle_sw.get_active()
        c.afk_key_enabled = self.afk_key_sw.get_active()
        c.afk_key = self.afk_key_entry.get_text().strip()

        c.randomize_enabled = self.rand_switch.get_active()
        c.jitter_distribution = "gaussian" if self.jitter_dist_dd.get_selected() == 0 else "uniform"
        c.jitter_percent = float(self.jitter_spin.get_value())
        c.hold_variance_ms = float(self.hold_var_spin.get_value())
        c.micro_drift_enabled = self.drift_switch.get_active()
        c.micro_drift_px = int(self.drift_px_spin.get_value())
        c.coord_jitter_px = int(self.coord_jitter_spin.get_value())

        c.pattern_mode = ["steady", "burst", "butterfly", "sequence"][self.pattern_dd.get_selected()]
        c.burst_clicks = int(self.burst_clicks_spin.get_value())
        c.burst_pause_ms = float(self.burst_pause_spin.get_value())
        c.position_mode = "cursor" if self.pos_mode_dd.get_selected() == 0 else "fixed"
        c.fixed_x = int(self.fixed_x_spin.get_value())
        c.fixed_y = int(self.fixed_y_spin.get_value())
        c.backend = ["auto", "uinput", "ydotool", "xdotool", "dryrun"][self.backend_dd.get_selected()]

        self._update_conditional_visibility()
        self.engine.update_config(c)
        self._sync_hotkeys()
        self.sb_backend_lbl.set_text(f"Backend: {self.engine.backend_name}")
        self._update_hotkey_labels()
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
        self.profile.clicker.gaming_trigger_key = COMMON_KEYS[self.gaming_key_dd.get_selected()][0]
        self._sync_hotkeys()
        self._update_hotkey_labels()
        self.store.save_profile(self.profile)
        if self.hud_window is not None:
            self.hud_window.sync_from_profile()

    def _start_key_capture(self, which: str) -> None:
        if not self.hotkeys.available:
            self.hotkey_hint_lbl.set_text("Join 'input' group (./setup-arch.sh) for live capture, or pick from the dropdown.")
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
        key_codes = [k for k, _ in COMMON_KEYS]
        self._syncing_ui = True
        try:
            if which == "trigger":
                self.profile.clicker.trigger_key = code_name
                self.bind_trigger_btn.set_label("Bind")
                if code_name in key_codes:
                    self.trigger_key_dd.set_selected(key_codes.index(code_name))
            elif which == "pause":
                self.profile.clicker.pause_key = code_name
                self.bind_pause_btn.set_label("Bind")
                if code_name in key_codes:
                    self.pause_key_dd.set_selected(key_codes.index(code_name))
            elif which == "gaming":
                self.profile.clicker.gaming_trigger_key = code_name
                self.bind_gaming_btn.set_label("Bind")
                if code_name in key_codes:
                    self.gaming_key_dd.set_selected(key_codes.index(code_name))
            else:
                self.profile.clicker.emergency_stop_key = code_name
                self.bind_stop_btn.set_label("Bind")
                if code_name in key_codes:
                    self.stop_key_dd.set_selected(key_codes.index(code_name))
        finally:
            self._syncing_ui = False
        self._sync_hotkeys()
        self._update_hotkey_labels()
        self.store.save_profile(self.profile)
        if self.hud_window is not None:
            self.hud_window.sync_from_profile()
        return False

    def _update_hotkey_labels(self) -> None:
        c = self.profile.clicker
        t_lbl = key_display_name(c.trigger_key)
        p_lbl = key_display_name(c.pause_key)
        s_lbl = key_display_name(c.emergency_stop_key)
        g_lbl = key_display_name(c.gaming_trigger_key)
        extra = f"  •  Gaming: {g_lbl} ({c.gaming_clicks_per_press}x)" if c.gaming_mode_enabled else ""
        self.hotkey_hint_lbl.set_text(f"Trigger: {t_lbl}  •  Pause: {p_lbl}  •  Kill: {s_lbl}{extra}")
        self.sb_gaming_lbl.set_text(
            f"Gaming: {g_lbl} → {c.gaming_clicks_per_press}x" if c.gaming_mode_enabled else "Gaming Mode: Off"
        )

    # ------------------------------------------------------------ Macro Studio
    def _on_toggle_record_macro(self, *_args) -> None:
        if self.recorder.recording:
            self.recorder.stop()
            self.rec_btn.set_label("● Record")
            self.rec_btn.remove_css_class("stop-action")
            self.rec_btn.add_css_class("subtle-btn")
            self.macro_status_lbl.set_text(f"Captured {len(self.current_macro.steps)} steps.")
            self.audio.play("stop")
        else:
            self.current_macro.steps.clear()
            self._refresh_macro_steps_ui()
            if self.recorder.start(record_moves=self.rec_moves_sw.get_active()):
                self.rec_btn.set_label("■ Stop")
                self.rec_btn.remove_css_class("subtle-btn")
                self.rec_btn.add_css_class("stop-action")
                self.macro_status_lbl.set_text("Recording live input...")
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
        self.current_macro.name = self.macro_name_entry.get_text().strip() or "Quick Macro"
        self.current_macro.speed = float(self.macro_speed_spin.get_value())
        self.current_macro.loops = int(self.macro_loops_spin.get_value())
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

    def _dup_macro_step(self, idx: int) -> None:
        steps = self.current_macro.steps
        if 0 <= idx < len(steps):
            steps.insert(idx + 1, copy.deepcopy(steps[idx]))
            self._refresh_macro_steps_ui()

    def _del_macro_step(self, idx: int) -> None:
        if 0 <= idx < len(self.current_macro.steps):
            self.current_macro.steps.pop(idx)
            self._refresh_macro_steps_ui()

    def _refresh_macro_steps_ui(self) -> bool:
        while (child := self.macro_steps_listbox.get_first_child()) is not None:
            self.macro_steps_listbox.remove(child)
        steps = self.current_macro.steps
        if not steps:
            self.macro_steps_listbox.append(Gtk.Label(label="No steps yet. Click '● Record' or '+ Add Step'.", xalign=0.0, css_classes=["cobalt-muted"]))
            return False
        for idx, st in enumerate(steps):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            row.append(Gtk.Label(label=f"{idx + 1}. {st.summary()}", xalign=0.0, hexpand=True))
            for lbl, fn in [
                ("↑", lambda _b, i=idx: self._move_macro_step(i, -1)),
                ("↓", lambda _b, i=idx: self._move_macro_step(i, 1)),
                ("Dup", lambda _b, i=idx: self._dup_macro_step(i)),
                ("×", lambda _b, i=idx: self._del_macro_step(i)),
            ]:
                b = Gtk.Button(label=lbl)
                b.add_css_class("subtle-btn")
                b.connect("clicked", fn)
                row.append(b)
            self.macro_steps_listbox.append(row)
        return False

    def _on_save_macro(self, *_args) -> None:
        self.current_macro.name = self.macro_name_entry.get_text().strip() or "Quick Macro"
        self.current_macro.speed = float(self.macro_speed_spin.get_value())
        self.current_macro.loops = int(self.macro_loops_spin.get_value())
        self.macro_store.save_macro(self.current_macro)
        self.macro_status_lbl.set_text(f"Saved '{self.current_macro.name}'.")
        self._refresh_saved_macros_list()

    def _refresh_saved_macros_list(self) -> None:
        while (child := self.saved_macros_listbox.get_first_child()) is not None:
            self.saved_macros_listbox.remove(child)
        names = self.macro_store.list_macros()
        if not names:
            self.saved_macros_listbox.append(Gtk.Label(label="None saved yet.", xalign=0.0, css_classes=["cobalt-muted"]))
            return
        for name in names:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            row.append(Gtk.Label(label=name, xalign=0.0, hexpand=True))
            load_b = Gtk.Button(label="Load")
            load_b.add_css_class("subtle-btn")
            load_b.connect("clicked", lambda _b, mn=name: self._load_saved_macro(mn))
            del_b = Gtk.Button(label="×")
            del_b.add_css_class("subtle-btn")
            del_b.connect("clicked", lambda _b, mn=name: (self.macro_store.delete_macro(mn), self._refresh_saved_macros_list()))
            row.append(load_b)
            row.append(del_b)
            self.saved_macros_listbox.append(row)

    def _load_saved_macro(self, name: str) -> None:
        self.current_macro = self.macro_store.load_macro(name)
        self.macro_name_entry.set_text(self.current_macro.name)
        self.macro_speed_spin.set_value(self.current_macro.speed)
        self.macro_loops_spin.set_value(self.current_macro.loops)
        self._refresh_macro_steps_ui()

    def _on_export_macro(self, *_args) -> None:
        dialog = Gtk.FileDialog(title="Export Macro JSON")
        dialog.set_initial_name(f"{self.current_macro.name.replace(' ', '_').lower()}_macro.json")

        def on_done(dlg, res):
            try:
                gf = dlg.save_finish(res)
                if gf and gf.get_path():
                    Path(gf.get_path()).write_text(json.dumps(self.current_macro.to_dict(), indent=2), encoding="utf-8")
            except Exception:
                pass

        dialog.save(self, None, on_done)

    def _on_import_macro(self, *_args) -> None:
        dialog = Gtk.FileDialog(title="Import Macro JSON")

        def on_done(dlg, res):
            try:
                gf = dlg.open_finish(res)
                if gf and gf.get_path():
                    self.current_macro = MacroScript.from_dict(json.loads(Path(gf.get_path()).read_text(encoding="utf-8")))
                    self.macro_name_entry.set_text(self.current_macro.name)
                    self.macro_speed_spin.set_value(self.current_macro.speed)
                    self.macro_loops_spin.set_value(self.current_macro.loops)
                    self._refresh_macro_steps_ui()
            except Exception:
                pass

        dialog.open(self, None, on_done)

    # ------------------------------------------------------------ Sequence Ops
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
        while (child := self.seq_listbox.get_first_child()) is not None:
            self.seq_listbox.remove(child)
        pts = self.profile.clicker.sequence_points
        if not pts:
            self.seq_listbox.append(Gtk.Label(label="No sequence targets added.", xalign=0.0, css_classes=["cobalt-muted"]))
            return
        for idx, pt in enumerate(pts):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.append(Gtk.Label(label=f"#{idx + 1} ({pt['x']}, {pt['y']}) • {pt['button'].title()} • {int(pt['delay_ms'])} ms", xalign=0.0, hexpand=True))
            del_btn = Gtk.Button(label="×")
            del_btn.add_css_class("subtle-btn")
            del_btn.connect("clicked", lambda _b, i=idx: self._remove_sequence_point(i))
            row.append(del_btn)
            self.seq_listbox.append(row)

    def _remove_sequence_point(self, idx: int) -> None:
        if 0 <= idx < len(self.profile.clicker.sequence_points):
            self.profile.clicker.sequence_points.pop(idx)
            self._refresh_sequence_list()
            self.store.save_profile(self.profile)

    # --------------------------------------------------------------- RGB Sync
    def _rescan_rgb(self) -> None:
        self.rgb_status_lbl.set_text("Connecting to Mouse RGB...")
        self.store.save_profile(self.profile)

        def worker() -> None:
            self.rgb_ctrl.scan_devices(self.profile.rgb)
            GLib.idle_add(self._populate_rgb_devices)

        threading.Thread(target=worker, name="CobaltRGBScan", daemon=True).start()

    def _populate_rgb_devices(self) -> bool:
        self._syncing_ui = True
        try:
            devs = self.rgb_ctrl.devices
            labels = [f"[{d.backend.upper()}] {d.name}" for d in devs] if devs else ["Live Preview (No hardware backend)"]
            self.rgb_device_dd.set_model(Gtk.StringList.new(labels))
            if self.rgb_ctrl.active_device and devs:
                for i, d in enumerate(devs):
                    if d.id == self.rgb_ctrl.active_device.id:
                        self.rgb_device_dd.set_selected(i)
                        break
            self.rgb_status_lbl.set_text(self.rgb_ctrl.status_text)
        finally:
            self._syncing_ui = False
        return False

    def _on_rgb_device_selected(self, *_args) -> None:
        if self._syncing_ui:
            return
        idx = self.rgb_device_dd.get_selected()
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
        r.enabled = self.rgb_enable_switch.get_active()
        r.mode = ["static", "breathing", "cycle", "reactive_state", "click_pulse", "off"][self.rgb_mode_dd.get_selected()]
        r.sync_with_clicker = self.rgb_sync_switch.get_active()
        r.primary_color = _hex_from_rgba(self.rgb_primary_btn.get_rgba())
        r.active_color = _hex_from_rgba(self.rgb_active_btn.get_rgba())
        r.secondary_color = _hex_from_rgba(self.rgb_secondary_btn.get_rgba())
        r.brightness = int(self.rgb_bright_scale.get_value())
        r.speed = int(self.rgb_speed_scale.get_value())
        self.rgb_ctrl.update_config(r)
        self.store.save_profile(self.profile)

    def _on_rgb_frame_bg(self, rgb: tuple[int, int, int], glow: float) -> None:
        GLib.idle_add(self._update_rgb_preview_ui, rgb, glow)

    def _update_rgb_preview_ui(self, rgb: tuple[int, int, int], glow: float) -> bool:
        self.mouse_preview.set_frame(rgb, glow)
        self.rgb_hex_live_lbl.set_text(rgb_to_hex(*rgb))
        return False

    # ------------------------------------------------------------ Profiles Ops
    def _refresh_profiles_list(self) -> None:
        while (child := self.profiles_listbox.get_first_child()) is not None:
            self.profiles_listbox.remove(child)
        for name in self.store.list_profiles():
            prof = self.store.load_profile(name)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
            n_lbl = Gtk.Label(label=prof.name, xalign=0.0)
            if prof.name == self.profile.name:
                n_lbl.set_markup(f"<b>{GLib.markup_escape_text(prof.name)}</b> <span foreground='#60A5FA'>(Active)</span>")
            d_lbl = Gtk.Label(label=f"{prof.clicker.cps:.0f} CPS • RGB: {prof.rgb.mode}", xalign=0.0, css_classes=["cobalt-muted"])
            info.append(n_lbl)
            info.append(d_lbl)
            load_btn = Gtk.Button(label="Load")
            load_btn.add_css_class("subtle-btn")
            load_btn.connect("clicked", lambda _b, pn=prof.name: self._activate_profile(pn))
            del_btn = Gtk.Button(label="×")
            del_btn.add_css_class("subtle-btn")
            del_btn.set_sensitive(prof.name != "Default")
            del_btn.connect("clicked", lambda _b, pn=prof.name: self._delete_profile(pn))
            row.append(info)
            row.append(load_btn)
            row.append(del_btn)
            self.profiles_listbox.append(row)

    def _activate_profile(self, name: str) -> None:
        self.engine.stop()
        self.profile = self.store.load_profile(name)
        self.store.active_profile_name = self.profile.name
        self.store.save_settings()
        self._load_profile_into_ui(self.profile)
        self.engine.update_config(self.profile.clicker)
        self._sync_hotkeys()
        self.rgb_ctrl.update_config(self.profile.rgb)
        self._refresh_profiles_list()

    def _on_save_profile(self, *_args) -> None:
        name = self.prof_name_entry.get_text().strip() or "Default"
        new_prof = copy.deepcopy(self.profile)
        new_prof.name = name
        new_prof.description = self.prof_desc_entry.get_text().strip()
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
        dialog = Gtk.FileDialog(title="Export Profile JSON")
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
        dialog = Gtk.FileDialog(title="Import Profile JSON")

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
        t.nav_layout = "topbar" if self.nav_layout_dd.get_selected() == 1 else "sidebar"
        t.show_advanced_tab = self.show_adv_tab_sw.get_active()
        t.show_macros_tab = self.show_macros_tab_sw.get_active()
        t.accent_preset = list(ACCENT_PRESETS.keys())[self.accent_dd.get_selected()]
        t.use_custom_accent = self.use_custom_accent_sw.get_active()
        t.custom_accent = _hex_from_rgba(self.custom_accent_btn.get_rgba())
        t.density = "comfortable" if self.density_dd.get_selected() == 0 else "compact"
        t.corner_radius = int(self.radius_scale.get_value())
        t.window_opacity = float(self.opacity_scale.get_value())
        t.sound_feedback = self.audio_sw.get_active()
        self.audio.enabled = t.sound_feedback
        self.store.save_settings()
        self._apply_theme_to_window()
        self._apply_nav_layout()
        self._update_conditional_visibility()

    def _apply_theme_to_window(self) -> None:
        self.app_ref.apply_css(self.store.theme)
        self.set_opacity(self.store.theme.window_opacity)

    def _refresh_diagnostics(self) -> None:
        while (child := self.diag_box.get_first_child()) is not None:
            self.diag_box.remove(child)
        self.hk_status_lbl.set_text(self.hotkeys.status_message)
        for item in run_all_diagnostics(self.profile.rgb.openrgb_host, self.profile.rgb.openrgb_port):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            top.append(Gtk.Label(label=item.name, xalign=0.0, hexpand=True))
            st_l = Gtk.Label(label=item.status)
            st_l.add_css_class("diag-ok" if item.ok else "diag-warn")
            top.append(st_l)
            det = Gtk.Label(label=item.detail, xalign=0.0, wrap=True, css_classes=["cobalt-muted"])
            box.append(top)
            box.append(det)
            if item.fix_cmd:
                cmd_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                cmd_lbl = Gtk.Label(label=item.fix_cmd, xalign=0.0, selectable=True, hexpand=True, wrap=True, css_classes=["code-chip"])
                copy_btn = Gtk.Button(label="Copy")
                copy_btn.add_css_class("subtle-btn")
                copy_btn.connect("clicked", lambda _b, c=item.fix_cmd: self._copy_text(c))
                cmd_row.append(cmd_lbl)
                cmd_row.append(copy_btn)
                box.append(cmd_row)
            self.diag_box.append(box)

    def _copy_text(self, text: str) -> None:
        display = Gdk.Display.get_default()
        if display:
            display.get_clipboard().set(text)

    # -------------------------------------------------------- Clicker & Hotkeys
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
        """Opens the dedicated 'More' window showing only Gaming Mode & Core Click Settings."""
        if self.more_window is None:
            win = Gtk.Window(application=self.app_ref, title="Easy CPS — More Options")
            win.set_default_size(760, 560)
            win.set_child(self.clicker_more_content)
            win.connect("close-request", self._on_more_closed)
            self.more_window = win
            win.present()
        else:
            self.more_window.present()

    def _on_more_closed(self, win: Gtk.Window) -> bool:
        win.set_child(None)
        self.more_window = None
        return False

    def _on_hud_closed(self, *_args) -> bool:
        self.hud_window = None
        # If user closed Easy CPS directly while main window was still hidden, exit cleanly
        if not self.get_visible():
            self.close()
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
        t_lbl = key_display_name(self.profile.clicker.trigger_key)
        for pill in (self.sb_status_pill, self.tb_status_pill):
            pill.set_text("ACTIVE" if running else "IDLE")
            pill.remove_css_class("status-pill-idle" if running else "status-pill-active")
            pill.add_css_class("status-pill-active" if running else "status-pill-idle")

        for btn, txt in [
            (self.sb_toggle_btn, "Stop" if running else "Start"),
            (self.tb_toggle_btn, "Stop" if running else "Start"),
            (self.play_macro_btn, "■ Stop" if running else "▶ Play"),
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

    def _on_scheduler_tick(self) -> bool:
        c = self.profile.clicker
        if not c.schedule_enabled:
            self.sched_status_lbl.set_text("Schedule inactive")
            return True
        now = datetime.datetime.now()
        now_hm = now.strftime("%H:%M")
        today = now.strftime("%Y-%m-%d")
        if now_hm == c.schedule_start and not self.engine.is_running:
            if c.schedule_daily or self._sched_triggered_today != today:
                self._sched_triggered_today = today
                self.engine.start(c)
        elif now_hm == c.schedule_stop and self.engine.is_running:
            self.engine.stop()
        self.sched_status_lbl.set_text(f"Armed • {c.schedule_start} → {c.schedule_stop}")
        return True

    def _on_telemetry_tick(self) -> bool:
        stats = self.engine.get_stats()
        self.sb_backend_lbl.set_text(f"Backend: {stats.backend_name}")

        if stats.running and stats.paused:
            for pill in (self.sb_status_pill, self.tb_status_pill):
                pill.set_text("PAUSED")

        if stats.warning and "Dry-Run" in stats.backend_name:
            self.warning_lbl.set_text(
                f"Simulation mode ({stats.warning}). Run ./setup-arch.sh to enable /dev/uinput."
            )
            self.warning_card.set_visible(True)
        else:
            self.warning_card.set_visible(False)

        if self.hud_window is not None:
            self.hud_window.update_state(
                stats.running, stats.paused, stats.afk_active, stats.live_cps, stats.session_clicks
            )
        return True

    def _on_close_request(self, *_args) -> bool:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        if self._sched_timer_id:
            GLib.source_remove(self._sched_timer_id)
            self._sched_timer_id = 0
        if self.hud_window is not None:
            self.hud_window.close()
        if self.more_window is not None:
            self.more_window.close()
        self.recorder.stop()
        self.hotkeys.stop()
        self.engine.shutdown()
        self.rgb_ctrl.stop()
        self.store.save_profile(self.profile)
        self.store.save_settings()
        return False


class CobaltApplication(Adw.Application):
    """Libadwaita Application wrapper managing global blue-black CSS."""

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
            # Open the main app window AND auto-open Easy CPS on top of it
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
