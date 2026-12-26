"""Draws the app icon from the mark in src/components/Mark.tsx.

    uv run --no-project --with pillow python scripts/draw-icon.py      then: npx tauri icon app-icon.png
    and run this again with "ico", which replaces icon.ico and 32x32.png by ones drawn for each size
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parents[1]
PATTERN = ["....#....", "...#.#...", "..#.#.#..", ".#.###.#.", "#.##.##.#", ".#.###.#.", "..#.#.#..", "...#.#...", "....#...."]
GROUND, STITCH = "#b01c2e", "#ffffff"


def draw(size: int) -> Image.Image:
    big = 8 if size < 512 else 2
    image = Image.new("RGBA", (size * big,) * 2)
    pen = ImageDraw.Draw(image)
    pen.rounded_rectangle((0, 0, size * big - 1, size * big - 1), round(size * big * 0.22), fill=GROUND)
    # Whole pixels for each stitch where there are enough of them, so small icons aren't blurred.
    cell = size * 0.86 / 9
    cell = int(cell) if size >= 24 else cell
    gap = 0 if size < 48 else cell * 0.14
    start = round((size - cell * 9) / 2) if size >= 24 else (size - cell * 9) / 2
    for y, line in enumerate(PATTERN):
        for x, stitch in enumerate(line):
            if stitch == "#":
                left, top = (start + x * cell) * big, (start + y * cell) * big
                pen.rectangle((left, top, left + (cell - gap) * big - 1, top + (cell - gap) * big - 1), fill=STITCH)
    return image.resize((size, size), Image.LANCZOS)


if sys.argv[1:] == ["ico"]:
    icons = HERE / "src-tauri" / "icons"
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    images = [draw(size) for size in sizes]
    images[-1].save(icons / "icon.ico", sizes=[(size, size) for size in sizes], append_images=images[:-1])
    draw(32).save(icons / "32x32.png")
else:
    draw(1024).save(HERE / "app-icon.png")
