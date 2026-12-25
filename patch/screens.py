# /// script
# requires-python = ">=3.11"
# dependencies = ["unicorn==2.1.4"]
# ///
"""The pictures of the camera's screen on the page, drawn by the camera's own code.

uv run --script patch/screens.py            check docs/screens against the source
uv run --script patch/screens.py --update   draw them again
"""

import struct
import sys
import zlib
from pathlib import Path

import image as made
from image_test import ManualTests, original, show

SCREENS = Path(__file__).parent.parent / "docs/screens"
FLASH = (ManualTests.FLASH_PIN,)
ISO, TIME = 0, 1  # What the menu is on


def png(rows):
    """Lit dots are white, the rest see-through."""

    def chunk(kind, data):
        end = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + end

    lines = b"".join(
        b"\0" + int(row.replace(" ", "0").replace("#", "1"), 2).to_bytes(16)
        for row in rows
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 128, 64, 1, 3, 0, 0, 0))
        + chunk(b"PLTE", bytes(3) + b"\xff" * 3)
        + chunk(b"tRNS", b"\0\xff")
        + chunk(b"IDAT", zlib.compress(lines, 9))
        + chunk(b"IEND", b"")
    )


def pictures():
    camera = ManualTests()
    camera.setUp()
    app = made.application(*made.LAYERS)

    def new(iso=0, time=0, on=ISO, **settings):
        return show(camera.choose(app, iso, time, on), **settings)

    def menu(iso=0, time=0, on=ISO, **settings):
        return new(iso, time, on, page=12, flash_menu=True, **settings)

    mid, half_down = {str(0xE5): 3}, {"5": 5}
    return {
        "stock": show(original),
        "stock-flash": show(original, pins=FLASH, **mid),
        "stock-flash-menu": show(original, page=12, flash_menu=True, **mid),
        "photo": new(),
        "photo-raw-off": new(**{str(0xA1): 0x4F574152}),
        "photo-ev": new(**half_down),
        "photo-flash": new(pins=FLASH, **mid),
        "photo-iso": new(iso=4),
        "photo-time": new(time=4),
        "photo-both": new(iso=4, time=4),
        "menu-iso-auto": menu(),
        "menu-iso": menu(iso=4),
        "menu-time-auto": menu(iso=4, on=TIME),
        "menu-time": menu(iso=4, time=4, on=TIME),
        "menu-flash": menu(pins=FLASH, **mid),
        "menu-ev": new(page=12, **half_down),
    }


def main():
    drawn = {f"{name}.png": png(rows) for name, rows in pictures().items()}
    if sys.argv[1:] == ["--update"]:
        SCREENS.mkdir(exist_ok=True)
        for old in SCREENS.glob("*.png"):
            old.unlink()
        for name, data in drawn.items():
            (SCREENS / name).write_bytes(data)
    elif drawn != {i.name: i.read_bytes() for i in SCREENS.glob("*.png")}:
        raise SystemExit("docs/screens does not match the source")
    print(len(drawn), "screens")


if __name__ == "__main__":
    main()
