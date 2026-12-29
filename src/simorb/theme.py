"""Frost Porcelain colors shared by the Tk controls and Pillow surfaces."""

from PIL import Image, ImageDraw

INK = "#122139"
SOFT = "#52647C"
SLATE = "#465E7D"
BLUE = "#2364DC"
BLUE_TEXT = "#1954C7"
BLUE_WASH = "#EAF2FF"
GREEN = "#04745C"
AMBER = "#CE8425"
WARN = "#994905"
ORANGE = "#BB430A"
RED = "#C12639"
LINE = "#DFE7F0"
BORDER = "#CFD9E7"
TRACK = "#E5ECF5"
BAND = "#F5F8FC"
WHITE = "#FFFFFF"


def server_icon(size: int) -> Image.Image:
    """Two server bays, for both the settings window and the detail header."""
    img = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(img)

    def u(n: float) -> int:
        return round(n * size / 31)

    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=u(8), fill=BLUE_WASH)
    for y in (8, 16.5):
        draw.rounded_rectangle(
            (u(7), u(y), u(24) - 1, u(y + 6.5) - 1),
            radius=u(2),
            outline=BLUE_TEXT,
            width=max(1, u(1.35)),
        )
        draw.ellipse((u(9.5), u(y + 2.25), u(11.5) - 1, u(y + 4.25) - 1), fill=BLUE_TEXT)
        draw.line((u(17), u(y + 3.25), u(20), u(y + 3.25)), BLUE_TEXT, max(1, u(1)))
    return img
