"""The app's logo: a white globe on the blue square of XAAS's Browser connection (lucide `Globe`, drawn with Pillow)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

#: The colour of the Browser connection in XAAS (`lib/connections/providers/browser/info.ts`).
BLUE = "#1a73e8"


def app_logo(size: int = 64) -> Image.Image:
    """The logo at `size` pixels, drawn four times larger and scaled down for smooth edges."""
    big = size * 4
    unit = big / 24  # lucide icons are drawn on a 24 x 24 grid
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, big - 1, big - 1), radius=round(5 * unit), fill=BLUE)

    # The globe fills 15 / 24 of the square, centred; strokes as thick as lucide's at that scale.
    scale = 15 / 24
    width = max(2, round(2 * unit * scale * 1.1))

    def at(x: float, y: float) -> tuple[float, float]:
        return (12 + (x - 12) * scale) * unit, (12 + (y - 12) * scale) * unit

    draw.ellipse((*at(2, 2), *at(22, 22)), outline="white", width=width)  # the globe
    draw.ellipse((*at(7.2, 2), *at(16.8, 22)), outline="white", width=width)  # the meridians
    draw.line((at(2, 12), at(22, 12)), fill="white", width=width)  # the equator
    return image.resize((size, size), Image.Resampling.LANCZOS)


def write_icon(path: Path) -> None:
    """The app's icon for the build, by the file's extension: a Windows .ico with the sizes Explorer and the taskbar
    use, a macOS .icns, or a 256 px .png (Linux)."""
    if path.suffix == ".icns":
        app_logo(1024).save(path, format="ICNS")
        return
    if path.suffix == ".png":
        app_logo(256).save(path, format="PNG")
        return
    app_logo(256).save(path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
