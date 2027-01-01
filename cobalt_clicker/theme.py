"""Blue-Black ('Obsidian & Deep Cobalt') CSS theme engine for CobaltClick."""

from __future__ import annotations

from .config import ThemeConfig


ACCENT_PRESETS: dict[str, dict[str, str]] = {
    "cobalt": {
        "label": "Deep Cobalt (Default)",
        "accent": "#2563EB",
        "accent_bright": "#3B82F6",
        "accent_soft": "#60A5FA",
        "accent_muted": "rgba(37, 99, 235, 0.16)",
        "border_focus": "#3B82F6",
    },
    "midnight_steel": {
        "label": "Midnight Steel",
        "accent": "#1D4ED8",
        "accent_bright": "#3868D6",
        "accent_soft": "#7AA2F7",
        "accent_muted": "rgba(56, 104, 214, 0.16)",
        "border_focus": "#4B7BEC",
    },
    "deep_indigo": {
        "label": "Deep Indigo",
        "accent": "#3730A3",
        "accent_bright": "#4F46E5",
        "accent_soft": "#818CF8",
        "accent_muted": "rgba(79, 70, 229, 0.16)",
        "border_focus": "#6366F1",
    },
    "arctic_slate": {
        "label": "Arctic Slate",
        "accent": "#0369A1",
        "accent_bright": "#0284C7",
        "accent_soft": "#38BDF8",
        "accent_muted": "rgba(2, 132, 199, 0.16)",
        "border_focus": "#0EA5E9",
    },
    "abyssal_teal": {
        "label": "Abyssal Blue-Teal",
        "accent": "#0F766E",
        "accent_bright": "#0D9488",
        "accent_soft": "#2DD4BF",
        "accent_muted": "rgba(13, 148, 136, 0.16)",
        "border_focus": "#14B8A6",
    },
}


def build_css(theme: ThemeConfig) -> str:
    preset = ACCENT_PRESETS.get(theme.accent_preset, ACCENT_PRESETS["cobalt"])
    accent = theme.custom_accent if theme.use_custom_accent else preset["accent"]
    accent_bright = theme.custom_accent if theme.use_custom_accent else preset["accent_bright"]
    accent_soft = preset["accent_soft"]
    accent_muted = preset["accent_muted"]
    border_focus = accent_bright

    r = max(4, min(18, int(theme.corner_radius)))
    r_sm = max(4, r - 3)
    pad = 10 if theme.density == "compact" else 16
    row_pad = 6 if theme.density == "compact" else 10

    return f"""
/* CobaltClick - Obsidian & Deep Cobalt Blue-Black Theme (Non-Neon, Refined) */

@define-color accent_bg_color {accent};
@define-color accent_fg_color #FFFFFF;
@define-color accent_color {accent_soft};

window,
.background {{
    background-color: #080B10;
    color: #E2E8F0;
}}

headerbar {{
    background-color: #0B1018;
    border-bottom: 1px solid #182232;
    box-shadow: none;
    min-height: 44px;
}}

headerbar .title {{
    color: #F1F5F9;
    font-weight: 700;
    letter-spacing: 0.4px;
}}

/* Sidebar & Top Bar navigation */
.cobalt-sidebar {{
    background-color: #0B1018;
    border-right: 1px solid #162030;
    padding: 12px 10px;
}}

.cobalt-topbar {{
    background-color: #0B1018;
    border-bottom: 1px solid #162030;
    padding: 8px 16px;
}}

.info-btn {{
    background: transparent;
    border: 1px solid #223149;
    border-radius: 999px;
    min-width: 24px;
    min-height: 24px;
    padding: 0 7px;
    color: #7C92B0;
    font-size: 12px;
    font-weight: 700;
}}

.info-btn:hover {{
    background-color: {accent_muted};
    border-color: {accent_bright};
    color: #F8FAFC;
}}

.guide-popover {{
    background-color: #0E1420;
    color: #E2E8F0;
    padding: 12px;
}}

.cobalt-brand {{
    font-size: 16px;
    font-weight: 800;
    color: #F8FAFC;
    letter-spacing: 0.6px;
}}

.cobalt-subbrand {{
    font-size: 11px;
    color: #64748B;
    letter-spacing: 0.5px;
}}

.nav-btn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {r_sm}px;
    padding: 9px 12px;
    color: #94A3B8;
    font-weight: 600;
    transition: all 140ms ease;
}}

.nav-btn:hover {{
    background-color: #111824;
    color: #E2E8F0;
}}

.nav-btn.active {{
    background-color: {accent_muted};
    border-color: {accent};
    color: #F8FAFC;
}}

/* Cards & Surfaces */
.cobalt-card {{
    background-color: #0F1520;
    border: 1px solid #1B2638;
    border-radius: {r}px;
    padding: {pad}px;
}}

.cobalt-card-elevated {{
    background-color: #131B29;
    border: 1px solid #223149;
    border-radius: {r}px;
    padding: {pad}px;
}}

.cobalt-section-title {{
    font-size: 12px;
    font-weight: 700;
    color: #7C92B0;
    letter-spacing: 0.9px;
}}

.cobalt-page-title {{
    font-size: 20px;
    font-weight: 700;
    color: #F1F5F9;
}}

.cobalt-muted {{
    color: #7C8DA6;
    font-size: 12px;
}}

/* Hero telemetry numbers */
.stat-value {{
    font-size: 28px;
    font-weight: 800;
    color: #F8FAFC;
    font-feature-settings: "tnum";
}}

.stat-value-accent {{
    font-size: 28px;
    font-weight: 800;
    color: {accent_soft};
    font-feature-settings: "tnum";
}}

.stat-label {{
    font-size: 11px;
    font-weight: 600;
    color: #64748B;
    letter-spacing: 0.7px;
}}

/* Status Pill */
.status-pill-idle {{
    background-color: #141C2B;
    border: 1px solid #25344D;
    border-radius: 999px;
    padding: 4px 12px;
    color: #94A3B8;
    font-size: 12px;
    font-weight: 700;
}}

.status-pill-active {{
    background-color: {accent_muted};
    border: 1px solid {accent_bright};
    border-radius: 999px;
    padding: 4px 12px;
    color: #E0F2FE;
    font-size: 12px;
    font-weight: 700;
}}

/* Primary Start/Stop Action Button */
.primary-action {{
    background-image: none;
    background-color: {accent};
    color: #FFFFFF;
    border: 1px solid {accent_bright};
    border-radius: {r}px;
    padding: 12px 22px;
    font-size: 14px;
    font-weight: 700;
    letter-spacing: 0.3px;
}}

.primary-action:hover {{
    background-color: {accent_bright};
}}

.stop-action {{
    background-image: none;
    background-color: #991B1B;
    color: #FEE2E2;
    border: 1px solid #DC2626;
    border-radius: {r}px;
    padding: 12px 22px;
    font-size: 14px;
    font-weight: 700;
    letter-spacing: 0.3px;
}}

.stop-action:hover {{
    background-color: #B91C1C;
}}

.subtle-btn {{
    background-image: none;
    background-color: #151E2E;
    color: #CBD5E1;
    border: 1px solid #24334B;
    border-radius: {r_sm}px;
    padding: 6px 12px;
    font-weight: 600;
}}

.subtle-btn:hover {{
    background-color: #1C283D;
    border-color: #334869;
    color: #F8FAFC;
}}

.swatch-btn {{
    border-radius: 999px;
    min-width: 28px;
    min-height: 28px;
    padding: 0;
    border: 2px solid #223149;
}}

.swatch-btn:hover {{
    border-color: #E2E8F0;
}}

/* Form controls */
entry, spinbutton, dropdown > button, combobox button {{
    background-color: #0B1018;
    color: #E2E8F0;
    border: 1px solid #223149;
    border-radius: {r_sm}px;
    min-height: 34px;
}}

entry:focus, spinbutton:focus-within {{
    border-color: {border_focus};
}}

scale trough {{
    background-color: #162032;
    border-radius: 999px;
    min-height: 6px;
}}

scale highlight {{
    background-color: {accent_bright};
    border-radius: 999px;
}}

scale slider {{
    background-color: #E2E8F0;
    border: 2px solid {accent};
    border-radius: 999px;
    min-width: 16px;
    min-height: 16px;
}}

switch {{
    background-color: #1A2436;
    border: 1px solid #27364F;
    border-radius: 999px;
}}

switch:checked {{
    background-color: {accent};
    border-color: {accent_bright};
}}

switch slider {{
    background-color: #E2E8F0;
    border-radius: 999px;
}}

checkbutton check {{
    background-color: #0B1018;
    border: 1px solid #2A3B57;
    border-radius: 4px;
}}

checkbutton check:checked {{
    background-color: {accent};
    border-color: {accent_bright};
    color: #FFFFFF;
}}

list, listbox {{
    background-color: transparent;
}}

listbox row {{
    background-color: #0F1520;
    border: 1px solid #1B2638;
    border-radius: {r_sm}px;
    padding: {row_pad}px 12px;
    margin-bottom: 6px;
}}

listbox row:selected {{
    background-color: {accent_muted};
    border-color: {accent};
}}

.diag-ok {{
    color: #34D399;
    font-weight: 700;
    font-size: 12px;
}}

.diag-warn {{
    color: #FBBF24;
    font-weight: 700;
    font-size: 12px;
}}

.code-chip {{
    background-color: #070A0F;
    border: 1px solid #1D2B40;
    border-radius: 6px;
    padding: 6px 10px;
    font-family: monospace;
    font-size: 11px;
    color: #93C5FD;
}}

/* Easy CPS prominent nav button */
.easy-cps-nav-btn {{
    background-image: none;
    background-color: {accent};
    border: 2px solid {accent_soft};
    border-radius: {r}px;
    padding: 13px 18px;
    color: #FFFFFF;
    font-size: 15px;
    font-weight: 800;
    letter-spacing: 0.4px;
    transition: all 140ms ease;
}}

.easy-cps-nav-btn:hover {{
    background-color: {accent_bright};
    border-color: #FFFFFF;
    color: #FFFFFF;
}}

/* Easy CPS Floating HUD Window */
.hud-window {{
    background-color: #090D14;
    border: 1px solid #263B5C;
    border-radius: 12px;
}}

.hud-header {{
    background-color: #0D1420;
    border-bottom: 1px solid #1C2A40;
    padding: 6px 10px;
}}

.hud-box {{
    background-color: #0F1623;
    border: 1px solid #1E2C42;
    border-radius: 8px;
    padding: 10px;
}}
"""
