"""Tidy the camera's screen: name the flash settings by their ISO, show that ISO and the
exposure setting small on the photo screen, and line the battery up with the text.

Like raw10_patch.py: needs clang, and offsets are V1.2.5 file offsets. The small
characters use a font number that stock has code for but never uses.
"""

import struct

from raw10_patch import BASE, branch, link, relative, screen, target, word

# Three more serial-console debug commands ("dump_signal", "ccir_header", "manual"),
# reached only through their table. raw10_patch.py uses others.
HOST = (0x106174, 0x106660)
COMMANDS = {0x107334: 0x106174, 0x107340: 0x1062E4, 0x10734C: 0x106484}
CALLED = {"setting": 0x43A9DC, "flash_on": 0x4174C0, "post_event": 0x445708}
FLASH_SWITCH = CALLED["post_event"]
PAGE = 0x8E2EF8
BATTERIES, BATTERY_X = [PAGE + 0x3D4 + 44 * i for i in (0, 2, 3, 4, 5)], (84, 92)
EV_SLOT, EV_STOCK = PAGE + 0xF40, (0x42FEE8, 0x503, 24, 9, 24, 9, 40, 11)
RAW_X = 72  # When the RAW icon is there too
FLASH_LABELS, EV_LABELS = 0x8EF7F0, 0x8EF7A8
STOCK_LABELS = ["AUTO", "DIM", "WEAK", "MID", "STRONG", "BLAST", "NUKE"]
LABELS = [f"ISO {i}" for i in ("AUTO", 100, 150, 350, 600, 1200, 2400)]
FONT, FONT_MAP = 0x501, 0x198C0 + 0x3030
SMALL = """
I #    #    #    #    #    #    #    #
S .### #... #... .##. ...# ...# ...# ###.
O .##. #..# #..# #..# #..# #..# #..# .##.
A .##. #..# #..# #..# #### #..# #..# #..#
U #..# #..# #..# #..# #..# #..# #..# .##.
T ###  .#.  .#.  .#.  .#.  .#.  .#.  .#.
1 .#.  ##.  .#.  .#.  .#.  .#.  .#.  ###
2 .##. #..# ...# ...# ..#. .#.. #... ####
3 .##. #..# ...# .##. ...# ...# #..# .##.
4 ...# ..## .#.# #..# #### ...# ...# ...#
5 #### #... ###. ...# ...# ...# #..# .##.
6 .##. #... #... ###. #..# #..# #..# .##.
+ ...  ...  ...  .#.  ###  .#.  ...  ...
- ...  ...  ...  ...  ###  ...  ...  ...
. .    .    .    .    .    .    .    #
"""
BLANKS = {" ": 1, "w": 9, "h": 0}  # Widths. No rows, so nothing is drawn.


def shapes():
    rows = [line.split() for line in SMALL.strip().splitlines()]
    found = {character: dots for character, *dots in rows}
    return {**found, "0": found["O"]}


def text(app, address):
    at = address - BASE
    return app[at : app.index(b"\0", at)].decode()


def pictured(app, begin, code, drawn, blanks=()):
    """Add these characters' dots and picture entries to code that goes at begin.
    Returns the code and each character's picture number."""
    _, pictures, pixels = screen(app)
    placed = {}
    for character, rows in drawn.items():
        if character == "O":  # The same dots as 0
            continue
        placed[character] = begin + len(code), len(rows[0]), len(rows)
        code += bytes(dot != "#" for row in rows for dot in row)  # 0 is lit
    if "O" in drawn:
        placed["O"] = placed["0"]
    placed |= {c: (begin, blanks[c], 0) for c in blanks}
    # Picture numbers count in eights from the stock table, and wrap around.
    code += bytes((pictures - begin - len(code)) % 8)
    numbers = {}
    for character, (at, width, height) in placed.items():
        numbers[character] = ((begin + len(code) - pictures) & 0xFFFFFFFF) // 8
        code += struct.pack("<IHH", (at - pixels) & 0xFFFFFFFF, width, height)
    return code, numbers


def patch(app):
    """The new bytes by file offset, and where each function went."""
    begin, end = HOST
    for at, command in COMMANDS.items():
        if word(app, at) != BASE + command:
            raise ValueError("The debug commands are not where expected")
    if [text(app, word(app, FLASH_LABELS + 4 * i)) for i in range(7)] != STOCK_LABELS:
        raise ValueError("The flash menu is not where expected")
    if text(app, word(app, EV_LABELS)) != "+2.0" or relative(app, 0x42FF00, 0x42FF08) != EV_LABELS:  # fmt: skip
        raise ValueError("The exposure text is not where expected")
    if struct.unpack_from("<8I", app, EV_SLOT) != (BASE + EV_STOCK[0], *EV_STOCK[1:]):
        raise ValueError("The exposure setting is not drawn where expected")
    if any(word(app, at + 4) != BATTERY_X[0] for at in BATTERIES):
        raise ValueError("The battery is not drawn where expected")
    found = {name: target(app, site) for name, site in CALLED.items()}
    found |= {"flash_labels": FLASH_LABELS, "ev_labels": EV_LABELS}
    code, symbols = link(begin, found, source="screen_patch.c")

    code, changes = bytearray(code), {}
    for i, label in enumerate(LABELS):
        changes[FLASH_LABELS + 4 * i] = struct.pack("<I", BASE + begin + len(code))
        code += label.encode() + b"\0"
    code, numbers = pictured(app, begin, code, shapes(), BLANKS)
    changes[FONT_MAP] = struct.pack("<I", BASE + begin + len(code))
    for character, number in numbers.items():
        code += struct.pack("<II", ord(character), number)
    if len(code) > end - begin:
        raise ValueError(f"{len(code)} bytes do not fit in {end - begin}")

    changes[begin] = bytes(code)
    for at in COMMANDS:
        changes[at] = struct.pack("<I", BASE + symbols["debug_command"])
    changes[EV_SLOT] = struct.pack(
        "<8I", BASE + symbols["top_row"], FONT, 16, 10, 16, 9, 52, 11
    )
    for at in BATTERIES:
        changes[at + 4] = struct.pack("<I", BATTERY_X[1])
    changes[FLASH_SWITCH] = branch(FLASH_SWITCH, symbols["flash_switch_hook"], 0xEB)
    return changes, symbols


def characters(app, changes):
    """The picture number of each small character, from this patch's own map."""
    begin, _ = HOST
    code, at = changes[begin], word(changes[FONT_MAP], 0) - BASE - begin
    return {chr(c): number for c, number in struct.iter_unpack("<II", code[at:])}


def with_raw(app):
    """Move the RAW icon along with the battery."""
    slot = screen(app)[0]
    return {slot + 8 + 44 * i: struct.pack("<I", RAW_X) for i in (0, 1)}
