"""The application's icon, drawn once: every icon file and picture comes from the shapes below.

    python -B app/release/icons.py            writes them all
    python -B app/release/icons.py --check    says which files are not as drawn here

White on blue, so it reads on a light and on a dark ground. Needs Pillow (in the lock). The tab
icon of the pages is the same drawing as text (`tab_icon`); a test keeps the pages to it.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[2]
WINDOWS = REPO / "app/windows/icons"
PAGE = REPO / "ui/static"
RELEASE = REPO / "app/release"
BLUE, WHITE, CLEAR = (31, 95, 153, 255), (255, 255, 255, 255), (0, 0, 0, 0)
STATES = {"idle": None, "working": (64, 184, 80, 255), "attention": (240, 160, 32, 255)}
GAP = (250, 310)
FINE = 8


class Shape(NamedTuple):
    """Everything as a part of the icon's width."""

    margin: float
    corner: float
    outer: float
    inner: float
    dot: float


LARGE = Shape(margin=10 / 256, corner=60 / 256, outer=72 / 256, inner=49 / 256, dot=22 / 256)
SMALL = Shape(margin=0, corner=3 / 16, outer=0.336, inner=0.2, dot=0.1125)
SMALL_UP_TO = 24
FULL = LARGE._replace(margin=0, corner=0)


def draw(size: int, shape: Shape | None = None, state: str = "idle") -> Image.Image:
    shape = shape or (SMALL if size <= SMALL_UP_TO else LARGE)
    wide = size * FINE
    picture = Image.new("RGBA", (wide, wide), CLEAR)
    pen, middle = ImageDraw.Draw(picture), wide / 2

    def around(part: float, x: float = middle, y: float = middle) -> tuple:
        return (x - part * wide, y - part * wide, x + part * wide - 1, y + part * wide - 1)

    edge = shape.margin * wide
    box = (edge, edge, wide - edge - 1, wide - edge - 1)
    pen.rounded_rectangle(box, shape.corner * wide, fill=BLUE)
    pen.pieslice(around(shape.outer), GAP[1], GAP[0] + 360, fill=WHITE)
    pen.ellipse(around(shape.inner), fill=BLUE)
    pen.ellipse(around(shape.dot), fill=WHITE)
    if colour := STATES[state]:
        at = 0.77 * wide
        pen.ellipse(around(0.27, at, at), fill=CLEAR)
        pen.ellipse(around(0.215, at, at), fill=colour)

    return picture.convert("RGBa").resize((size, size), Image.Resampling.BOX).convert("RGBA")


def _ico(sizes: tuple[int, ...], state: str = "idle") -> bytes:
    pictures = [draw(size, state=state) for size in sizes]
    out = io.BytesIO()

    pictures[-1].save(
        out,
        "ICO",
        sizes=[(size, size) for size in sizes],
        append_images=pictures[:-1],
        bitmap_format="bmp",
    )
    return out.getvalue()


def _png(size: int, shape: Shape) -> bytes:
    picture, out = draw(size, shape), io.BytesIO()
    (picture.convert("RGB") if shape == FULL else picture).save(out, "PNG", optimize=True)
    return out.getvalue()


def _bmp(width: int, height: int, icon: int) -> bytes:
    """A picture of the installer: the ring in the middle of a blue field."""
    field, out = Image.new("RGB", (width, height), BLUE[:3]), io.BytesIO()
    ring = draw(icon, FULL)
    field.paste(ring, ((width - icon) // 2, (height - icon) // 2), ring)
    field.quantize(64, dither=Image.Dither.NONE).save(out, "BMP")
    return out.getvalue()


def files() -> dict[Path, bytes]:
    small = (16, 20, 24, 32, 40, 48, 64)
    made = {WINDOWS / f"{state}.ico": _ico(small, state) for state in STATES}
    made[WINDOWS / "app.ico"] = _ico((*small, 96, 128, 192, 256))
    made[PAGE / "icon-180.png"] = _png(180, FULL)
    made[PAGE / "icon-192.png"] = _png(192, LARGE)
    made[PAGE / "icon-512.png"] = _png(512, LARGE)
    made[PAGE / "icon-maskable.png"] = _png(512, FULL)
    for percent in (100, 150, 200):
        side = (164 * percent // 100, 314 * percent // 100)
        made[RELEASE / f"setup-side-{percent}.bmp"] = _bmp(*side, side[0])
        corner = 58 * percent // 100
        made[RELEASE / f"setup-corner-{percent}.bmp"] = _bmp(corner, corner, corner)
    return made


def tab_icon() -> str:
    """The same drawing for the browser's tab, inside the page itself."""
    s = SMALL
    svg = (
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1 1'>"
        f"<rect width='1' height='1' rx='{s.corner}' fill='#{bytes(BLUE[:3]).hex()}'/>"
        f"<circle cx='.5' cy='.5' r='{(s.outer + s.inner) / 2:.3f}' fill='none' stroke='#fff' "
        f"stroke-width='{s.outer - s.inner:.3f}' pathLength='360' "
        f"stroke-dasharray='{360 - (GAP[1] - GAP[0])} {GAP[1] - GAP[0]}' "
        f"transform='rotate({GAP[1]} .5 .5)'/>"
        f"<circle cx='.5' cy='.5' r='{s.dot}' fill='#fff'/></svg>"
    )
    return f'<link rel="icon" href="data:image/svg+xml,{quote(svg, safe=" /:=()' .,-")}">'


def main(arguments: list[str]) -> int:
    different = [
        path for path, made in files().items() if not path.is_file() or path.read_bytes() != made
    ]
    if "--check" not in arguments:
        for path in different:
            path.write_bytes(files()[path])
    for path in different:
        sys.stdout.write(f"{path.relative_to(REPO).as_posix()}\n")
    return int("--check" in arguments and bool(different))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
