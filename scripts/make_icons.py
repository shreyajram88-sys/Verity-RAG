"""Draw the app icons: a flat, sharp version of the Verity logo on the dark background.

    python -m scripts.make_icons
"""

from PIL import Image, ImageDraw

from src.config import PROJECT_ROOT

DARK, TEAL, LIGHT, WHITE = "#0F1111", "#2B8FB3", "#6FC3DC", "#FFFFFF"
_SMOOTH = 4  # drawn this many times larger, then reduced, for clean edges


def draw(size: int, share: float, rounded: bool = False) -> Image.Image:
    """The logo filling `share` of a square icon. Coordinates are those of the 256-unit logo."""
    full = size * _SMOOTH
    image = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    pen.rounded_rectangle((0, 0, full - 1, full - 1), full * 0.2 if rounded else 0, fill=DARK)
    unit = full * share / 256
    left, top = (full - 256 * unit) / 2, (full - 256 * unit) / 2

    def at(*points):
        return [(left + x * unit, top + y * unit) for x, y in points]

    def disc(x, y, radius, colour):
        pen.ellipse([*at((x - radius, y - radius))[0], *at((x + radius, y + radius))[0]], fill=colour)

    def stroke(points, width, colour):
        pen.line(at(*points), fill=colour, width=round(width * unit), joint="curve")
        for x, y in points:
            disc(x, y, width / 2, colour)

    pen.rounded_rectangle([*at((18, 2))[0], *at((202, 234))[0]], 18 * unit, fill=TEAL)
    pen.polygon(at((138, -4), (210, -4), (210, 68), (138, 68)), fill=DARK)
    pen.polygon(at((151, 6), (199, 54), (151, 54)), fill=TEAL)  # the folded corner
    stroke([(60, 128), (90, 158), (148, 94)], 18, WHITE)
    disc(180, 192, 54, DARK)
    stroke([(180, 192), (230, 242)], 34, DARK)
    stroke([(206, 218), (230, 242)], 17, TEAL)
    disc(180, 192, 42, TEAL)
    disc(180, 192, 26, LIGHT)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    folder = PROJECT_ROOT / "frontend"
    draw(192, 0.68, rounded=True).save(folder / "icon-192.png", optimize=True)
    draw(512, 0.68, rounded=True).save(folder / "icon-512.png", optimize=True)
    # Android crops this one to its own shape, so the logo stays well inside.
    draw(512, 0.52).convert("RGB").save(folder / "icon-maskable-512.png", optimize=True)
    draw(180, 0.66).convert("RGB").save(folder / "apple-touch-icon.png", optimize=True)


if __name__ == "__main__":
    main()
