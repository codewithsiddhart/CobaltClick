"""Matte charcoal & single-accent Libadwaita CSS theme for CobaltClick."""

from __future__ import annotations

from .config import ThemeConfig


ACCENT_PRESETS: dict[str, dict[str, str]] = {
    "cobalt": {
        "label": "Cobalt blue (Default)",
        "accent": "#246BFD",
        "accent_hover": "#3B7DFF",
        "accent_muted": "rgba(36, 107, 253, 0.16)",
    },
    "midnight_steel": {
        "label": "Steel blue",
        "accent": "#2563EB",
        "accent_hover": "#3B82F6",
        "accent_muted": "rgba(37, 99, 235, 0.16)",
    },
    "deep_indigo": {
        "label": "Indigo",
        "accent": "#4F46E5",
        "accent_hover": "#6366F1",
        "accent_muted": "rgba(79, 70, 229, 0.16)",
    },
    "arctic_slate": {
        "label": "Arctic blue",
        "accent": "#0284C7",
        "accent_hover": "#0EA5E9",
        "accent_muted": "rgba(2, 132, 199, 0.16)",
    },
    "abyssal_teal": {
        "label": "Deep teal",
        "accent": "#0D9488",
        "accent_hover": "#14B8A6",
        "accent_muted": "rgba(13, 148, 136, 0.16)",
    },
}


def build_css(theme: ThemeConfig) -> str:
    preset = ACCENT_PRESETS.get(theme.accent_preset, ACCENT_PRESETS["cobalt"])
    accent = theme.custom_accent if theme.use_custom_accent else preset["accent"]
    accent_hover = theme.custom_accent if theme.use_custom_accent else preset["accent_hover"]
    accent_muted = preset["accent_muted"]

    r = max(6, min(16, int(theme.corner_radius)))
    r_sm = max(6, r - 2)
    row_pad = 2 if theme.density == "compact" else 6

    return f"""
/* CobaltClick - Matte Charcoal & Single Blue Accent (Libadwaita-native) */

@define-color accent_bg_color {accent};
@define-color accent_fg_color #FFFFFF;
@define-color accent_color {accent};
@define-color window_bg_color #111214;
@define-color window_fg_color #F5F6F8;
@define-color view_bg_color #111214;
@define-color view_fg_color #F5F6F8;
@define-color headerbar_bg_color #111214;
@define-color headerbar_fg_color #F5F6F8;
@define-color card_bg_color #1C1E22;
@define-color card_fg_color #F5F6F8;
@define-color popover_bg_color #1C1E22;
@define-color popover_fg_color #F5F6F8;

window,
.background {{
    background-color: #111214;
    color: #F5F6F8;
}}

headerbar {{
    background-color: #111214;
    border-bottom: 1px solid #22252B;
    box-shadow: none;
    min-height: 46px;
}}

/* Sidebar & Top bar (seamless with #111214 canvas) */
.cobalt-sidebar {{
    background-color: #111214;
    border-right: 1px solid #22252B;
    padding: 14px 12px;
}}

.cobalt-topbar {{
    background-color: #111214;
    border-bottom: 1px solid #22252B;
    padding: 8px 16px;
}}

.cobalt-brand {{
    font-size: 16px;
    font-weight: 700;
    color: #F5F6F8;
}}

.cobalt-muted {{
    color: #8E94A0;
    font-size: 12px;
}}

.cobalt-page-title {{
    font-size: 20px;
    font-weight: 700;
    color: #F5F6F8;
}}

.cobalt-readout {{
    font-size: 22px;
    font-weight: 700;
    color: #F5F6F8;
    font-feature-settings: "tnum";
}}

/* Navigation buttons (matched to card radius, never oversized pills) */
.nav-btn {{
    background-image: none;
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {r_sm}px;
    padding: 9px 12px;
    color: #A0A6B2;
    font-weight: 600;
}}

.nav-btn:hover {{
    background-color: #1C1E22;
    border-color: #262930;
    color: #F5F6F8;
}}

.nav-btn.active {{
    background-color: {accent};
    border-color: {accent};
    color: #FFFFFF;
}}

/* Prominent Easy CPS launcher button (matches #1C1E22 card surface) */
.easy-cps-nav-btn {{
    background-image: none;
    background-color: #1C1E22;
    border: 1px solid #262930;
    border-radius: {r_sm}px;
    padding: 10px 14px;
    color: #F5F6F8;
    font-size: 14px;
    font-weight: 700;
}}

.easy-cps-nav-btn:hover {{
    background-color: #23262C;
    border-color: {accent};
}}

/* Segmented speed mode buttons */
.seg-btn {{
    background-image: none;
    background-color: #1C1E22;
    border: 1px solid #2A2D34;
    border-radius: {r_sm}px;
    padding: 6px 12px;
    color: #A0A6B2;
    font-weight: 600;
}}

.seg-btn.active {{
    background-color: {accent};
    border-color: {accent};
    color: #FFFFFF;
}}

/* Primary Start button (single accent color, matched corner radius) */
.primary-action {{
    background-image: none;
    background-color: {accent};
    color: #FFFFFF;
    border: none;
    border-radius: {r_sm}px;
    padding: 9px 16px;
    font-size: 13px;
    font-weight: 700;
}}

.primary-action:hover {{
    background-color: {accent_hover};
}}

.stop-action {{
    background-image: none;
    background-color: #1C1E22;
    color: #F5F6F8;
    border: 1px solid #2C3038;
    border-radius: {r_sm}px;
    padding: 9px 16px;
    font-size: 13px;
    font-weight: 700;
}}

.stop-action:hover {{
    background-color: #343842;
}}

.subtle-btn {{
    background-image: none;
    background-color: #1E2025;
    color: #E2E6EE;
    border: 1px solid #2C3038;
    border-radius: {r_sm}px;
    padding: 6px 12px;
    font-weight: 600;
}}

.subtle-btn:hover {{
    background-color: #282B32;
    color: #FFFFFF;
}}

/* Status pill */
.status-pill-idle {{
    background-color: #1E2025;
    border-radius: 999px;
    padding: 3px 10px;
    color: #8E94A0;
    font-size: 12px;
    font-weight: 600;
}}

.status-pill-active {{
    background-color: {accent};
    border-radius: 999px;
    padding: 3px 10px;
    color: #FFFFFF;
    font-size: 12px;
    font-weight: 700;
}}

/* Libadwaita PreferencesGroup & boxed-list polish */
preferencesgroup > box > label.heading {{
    color: #A0A6B2;
    font-size: 13px;
    font-weight: 600;
    margin-bottom: 4px;
}}

list.boxed-list {{
    background-color: #1C1E22;
    border-radius: {r}px;
    border: 1px solid #262930;
}}

list.boxed-list > row {{
    padding-top: {row_pad}px;
    padding-bottom: {row_pad}px;
}}

/* Swatch buttons */
.swatch-btn {{
    border-radius: 999px;
    min-width: 28px;
    min-height: 28px;
    padding: 0;
    border: 2px solid #2A2D34;
}}

.swatch-btn:hover {{
    border-color: #F5F6F8;
}}

.diag-ok {{
    color: #4ADE80;
    font-weight: 600;
    font-size: 12px;
}}

.diag-warn {{
    color: #FBBF24;
    font-weight: 600;
    font-size: 12px;
}}

.code-chip {{
    background-color: #16181C;
    border: 1px solid #262930;
    border-radius: 6px;
    padding: 6px 10px;
    font-family: monospace;
    font-size: 11px;
    color: #CBD5E1;
}}

/* Compact Easy CPS surface sections (matching Libadwaita card tone) */
.hud-section {{
    background-color: #1C1E22;
    border: 1px solid #262930;
    border-radius: {r}px;
    padding: 12px;
}}

.hud-heading {{
    font-size: 13px;
    font-weight: 600;
    color: #A0A6B2;
}}

/* Switches & checkboxes strictly use the single accent color */
switch:checked {{
    background-color: {accent};
}}

checkbutton check:checked {{
    background-color: {accent};
    border-color: {accent};
    color: #FFFFFF;
}}
"""
