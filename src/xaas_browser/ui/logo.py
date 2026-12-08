"""The XAAS logo (the shapes of `xaas-workflows/app/icon.svg`, drawn with Pillow: no SVG renderer to ship)."""

from __future__ import annotations

from PIL import Image, ImageDraw

# The SVG's viewBox is 100 x 100.
_BACKGROUND = "#18181B"
_STROKE = "#FAFAFA"
_CUBES = ((27, 36), (73, 16), (73, 56))  # top corner of each cube
_CURVES = (((39.1, 50), (50, 50), (50, 30), (60.9, 30)), ((39.1, 50), (50, 50), (50, 70), (60.9, 70)))


def _bezier(points: tuple[tuple[float, float], ...], steps: int = 32) -> list[tuple[float, float]]:
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
    out = []
    for i in range(steps + 1):
        t = i / steps
        a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t**2, t**3
        out.append((a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3))
    return out


def xaas_logo(size: int = 64) -> Image.Image:
    """The logo at `size` pixels, drawn four times larger and scaled down for smooth edges."""
    scale = size * 4 / 100
    image = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def at(x: float, y: float) -> tuple[float, float]:
        return x * scale, y * scale

    draw.rounded_rectangle((*at(0.75, 0.75), *at(99.25, 99.25)), radius=22 * scale, fill=_BACKGROUND)
    width = round(4.5 * scale)
    for curve in _CURVES:
        line = [at(x, y) for x, y in _bezier(curve)]
        draw.line(line, fill=_STROKE, width=width, joint="curve")
        for end in (line[0], line[-1]):
            draw.ellipse((end[0] - width / 2, end[1] - width / 2, end[0] + width / 2, end[1] + width / 2), fill=_STROKE)
    for x, y in _CUBES:
        draw.polygon([at(x, y), at(x + 12.1, y + 7), at(x, y + 14), at(x - 12.1, y + 7)], fill="#FAFAFA")
        draw.polygon([at(x - 12.1, y + 7), at(x, y + 14), at(x, y + 28), at(x - 12.1, y + 21)], fill="#A1A1AA")
        draw.polygon([at(x, y + 14), at(x + 12.1, y + 7), at(x + 12.1, y + 21), at(x, y + 28)], fill="#52525B")
    return image.resize((size, size), Image.Resampling.LANCZOS)
