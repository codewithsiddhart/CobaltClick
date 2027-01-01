"""Custom Cairo-rendered widgets for CobaltClick: Live Mouse RGB Preview & CPS Sparkline."""

from __future__ import annotations

import math
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk


class MouseRGBPreview(Gtk.DrawingArea):
    """Sleek tactical mouse silhouette with live RGB wheel, logo, and underglow preview."""

    def __init__(self) -> None:
        super().__init__()
        self._rgb: tuple[int, int, int] = (37, 99, 235)
        self._glow: float = 0.8
        self.set_size_request(210, 270)
        self.set_draw_func(self._on_draw)

    def set_frame(self, rgb: tuple[int, int, int], glow: float) -> None:
        self._rgb = rgb
        self._glow = max(0.0, min(1.0, glow))
        self.queue_draw()

    def _on_draw(self, area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        cx = width / 2.0
        cy = height / 2.0
        r = self._rgb[0] / 255.0
        g = self._rgb[1] / 255.0
        b = self._rgb[2] / 255.0
        glow = self._glow

        # Subtle ambient underglow (refined, non-neon)
        if glow > 0.02:
            for radius, alpha in [(88, 0.07 * glow), (68, 0.12 * glow), (50, 0.16 * glow)]:
                cr.set_source_rgba(r, g, b, alpha)
                cr.save()
                cr.translate(cx, cy + 6)
                cr.scale(0.75, 1.1)
                cr.arc(0, 0, radius, 0, 2 * math.pi)
                cr.fill()
                cr.restore()

        # Mouse body silhouette
        mw = 104.0
        mh = 186.0
        top = cy - mh / 2.0
        bot = cy + mh / 2.0

        def trace_body() -> None:
            cr.new_path()
            cr.move_to(cx, top)
            cr.curve_to(cx + mw * 0.54, top, cx + mw * 0.56, top + mh * 0.30, cx + mw * 0.50, cy + 12)
            cr.curve_to(cx + mw * 0.46, bot - 14, cx + mw * 0.30, bot, cx, bot)
            cr.curve_to(cx - mw * 0.30, bot, cx - mw * 0.46, bot - 14, cx - mw * 0.50, cy + 12)
            cr.curve_to(cx - mw * 0.56, top + mh * 0.30, cx - mw * 0.54, top, cx, top)
            cr.close_path()

        trace_body()
        cr.set_source_rgb(0.06, 0.08, 0.12)
        cr.fill_preserve()
        cr.set_line_width(2.0)
        cr.set_source_rgba(0.18 + r * 0.35 * glow, 0.24 + g * 0.35 * glow, 0.35 + b * 0.35 * glow, 0.95)
        cr.stroke()

        # Split line for left/right mouse buttons
        cr.set_line_width(1.2)
        cr.set_source_rgba(0.16, 0.22, 0.33, 0.9)
        cr.move_to(cx, top + 2)
        cr.line_to(cx, top + 68)
        cr.stroke()

        cr.move_to(cx - mw * 0.48, top + 68)
        cr.curve_to(cx - 18, top + 74, cx + 18, top + 74, cx + mw * 0.48, top + 68)
        cr.stroke()

        # Side buttons on left edge
        cr.set_source_rgba(0.14, 0.20, 0.30, 1.0)
        for sy in (top + 74, top + 98):
            cr.rectangle(cx - mw * 0.53, sy, 4, 18)
            cr.fill()

        # Scroll wheel with RGB trim
        wx = cx - 6.5
        wy = top + 24
        ww = 13.0
        wh = 32.0
        cr.set_source_rgb(0.09, 0.12, 0.18)
        cr.rectangle(wx, wy, ww, wh)
        cr.fill_preserve()
        cr.set_line_width(2.0)
        cr.set_source_rgba(r, g, b, 0.25 + 0.75 * glow)
        cr.stroke()

        # DPI indicator dot
        cr.arc(cx, top + 63, 2.5, 0, 2 * math.pi)
        cr.set_source_rgba(r, g, b, 0.3 + 0.7 * glow)
        cr.fill()

        # Palm emblem (minimal geometric diamond/chevron)
        emblem_y = cy + 36
        cr.new_path()
        cr.move_to(cx, emblem_y - 14)
        cr.line_to(cx + 12, emblem_y)
        cr.line_to(cx, emblem_y + 14)
        cr.line_to(cx - 12, emblem_y)
        cr.close_path()
        cr.set_source_rgba(r, g, b, 0.20 + 0.80 * glow)
        cr.fill()

        # Bottom subtle lightbar arc
        cr.set_line_width(3.2)
        cr.set_source_rgba(r, g, b, 0.25 + 0.75 * glow)
        cr.arc(cx, bot - 28, 28, 0.25 * math.pi, 0.75 * math.pi)
        cr.stroke()


class CPSSparkline(Gtk.DrawingArea):
    """Live CPS history sparkline graph in cobalt-blue palette."""

    def __init__(self) -> None:
        super().__init__()
        self._values: list[float] = [0.0] * 40
        self._accent = (59 / 255.0, 130 / 255.0, 246 / 255.0)
        self.set_size_request(-1, 68)
        self.set_draw_func(self._on_draw)

    def set_values(self, values: list[float]) -> None:
        self._values = values if values else [0.0] * 40
        self.queue_draw()

    def _on_draw(self, area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        # Background grid
        cr.set_source_rgba(0.05, 0.08, 0.12, 1.0)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        cr.set_source_rgba(0.12, 0.18, 0.28, 0.6)
        cr.set_line_width(1.0)
        for frac in (0.25, 0.5, 0.75):
            y = height * frac
            cr.move_to(0, y)
            cr.line_to(width, y)
            cr.stroke()

        vals = self._values
        if len(vals) < 2:
            return
        max_v = max(10.0, max(vals) * 1.15)
        step_x = width / float(len(vals) - 1)

        # Fill under curve
        cr.new_path()
        cr.move_to(0, height)
        for idx, v in enumerate(vals):
            x = idx * step_x
            y = height - (v / max_v) * (height - 8) - 4
            cr.line_to(x, y)
        cr.line_to(width, height)
        cr.close_path()
        r, g, b = self._accent
        cr.set_source_rgba(r, g, b, 0.18)
        cr.fill()

        # Crisp line
        cr.new_path()
        for idx, v in enumerate(vals):
            x = idx * step_x
            y = height - (v / max_v) * (height - 8) - 4
            if idx == 0:
                cr.move_to(x, y)
            else:
                cr.line_to(x, y)
        cr.set_line_width(2.0)
        cr.set_source_rgba(r, g, b, 0.95)
        cr.stroke()
