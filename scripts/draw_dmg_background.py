"""Draw the background of the Mac disk image's window, by hand after a change of text or layout.

Usage, on a Mac: uv run python scripts/draw_dmg_background.py

The arrow goes from the app to the Applications folder: packaging/macos/dmg.json
places both icons, and gives the window the size of the image.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FOLDER = Path(__file__).resolve().parent.parent / "packaging" / "macos"
FONT = "/System/Library/Fonts/SFNS.ttf"
TEXT = "Drag roomkit assistant to the Applications folder"
WIDTH, HEIGHT = 640, 400
# Light on purpose: Finder writes the icons' names in black over a picture, in Dark Mode too.
TOP, BOTTOM = (0xF4, 0xF1, 0xFD), (0xDC, 0xD4, 0xF7)
ARROW, INK = "#6652BD", "#3A3357"
_DRAWN = 4  # times the final size, then reduced


def draw() -> Image.Image:
    image = Image.new("RGB", (WIDTH * _DRAWN, HEIGHT * _DRAWN))
    pen = ImageDraw.Draw(image)
    for y in range(image.height):
        part = y / image.height
        shade = tuple(round(a + (b - a) * part) for a, b in zip(TOP, BOTTOM, strict=True))
        pen.line([(0, y), (image.width, y)], fill=shade)
    start, end, middle, head, width = (n * _DRAWN for n in (280, 360, 190, 17, 7))
    tips = [(end - head, middle - head), (end, middle), (end - head, middle + head)]
    pen.line([(start, middle), (end, middle)], fill=ARROW, width=width)
    pen.line(tips, fill=ARROW, width=width, joint="curve")
    for x, y in [(start, middle), *tips]:
        pen.circle((x, y), width / 2, fill=ARROW)
    font = ImageFont.truetype(FONT, 17 * _DRAWN)
    pen.text((image.width / 2, 48 * _DRAWN), TEXT, font=font, fill=INK, anchor="mm")
    return image


def main() -> None:
    image = draw()
    for suffix, scale in (("", 1), ("@2x", 2)):
        size = (WIDTH * scale, HEIGHT * scale)
        path = FOLDER / f"dmg-background{suffix}.png"
        image.resize(size, Image.Resampling.LANCZOS).save(path, optimize=True)


if __name__ == "__main__":
    main()
