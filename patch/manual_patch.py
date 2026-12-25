"""Choose the ISO and shutter time of shots without the flash, in the flash's menu.

Goes on top of screen_patch.py. Needs clang, and offsets are V1.2.5 file offsets.
"""

import struct

import screen_patch
from raw10_patch import BASE, SCREEN_SLOT, branch, link, screen, target, word
from screen_patch import CALLED, EV_SLOT, FLASH_LABELS, FLASH_SWITCH, FONT_MAP

# Thirteen serial-console commands for the photo mode ("iso" down to "defog", and
# "quefull"), next to each other and reached only through their table.
HOST = (0x419620, 0x419C80)
COMMANDS = {
    0x8E1334: 0x419BF8,
    0x8E1340: 0x419B70,
    0x8E134C: 0x419AE8,
    0x8E1358: 0x419A60,
    0x8E1364: 0x4199D8,
    0x8E1370: 0x419950,
    0x8E137C: 0x4198C8,
    0x8E1388: 0x419840,
    0x8E1394: 0x4197B8,
    0x8E13A0: 0x419730,
    0x8E13AC: 0x4196C4,
    0x8E13B8: 0x419658,
    0x8E13E8: 0x419620,
}
# Where the flash menu reads and changes the flash setting.
SHOWN = 0x4300F4
READ = (0x442198, 0x4421A8, 0x44242C, 0x44243C)
CHANGED = (0x4421B4, 0x4422E4, 0x442448, 0x442580)
# Where the automatic exposure works out the live picture's and the photo's shutter time
# and ISO, each frame. The second is the photo's.
EXPOSURE, DIVIDE = 0x2DC770, 0x2C9EB0
# Where a double tap on Wi-Fi opens the flash menu, and that menu's own handler for
# holding Wi-Fi, which closes it.
OPENS, HOLD_EVENT = 0x43A8B0, 0x8FB6EC
# Where that menu draws itself again twice a second, and how long Wi-Fi has been down.
TICK, WIFI_READS = 0x441FDC, 0x198C0 + 0xB88
CALLS = {
    "set_exposure": 0x415E9C,
    "stock_exposure": EXPOSURE,
    "divide": DIVIDE,
    "set_menu": OPENS,
    "menu_is_flash": 0x442188,
    "draw_menu": 0x442104,
    "redraw": TICK,
    "stay_open": 0x4420A0,
}
ISOS = [f"ISO {i}" for i in ("AUTO", 100, 200, 400, 800, 1600, 3200)]
TIMES = ["SHUTTER AUTO", *(f"1/{i}" for i in (30, 60, 125, 250, 500, 1000))]
MICROSECONDS = [0, 33333, 16666, 8000, 4000, 2000, 1000]
SMALL = {
    "8": ".##. #..# #..# .##. #..# #..# #..# .##.".split(),
    "/": "...# ...# ..#. ..#. .#.. .#.. #... #...".split(),
}
# Twelve zero bytes in the fourth entry of the RAW icon's slot, which is never looked up:
# the ISO, the shutter time, and which one the menu shows.
CHOSEN = SCREEN_SLOT + 4 + 44 * 3 + 16
# What screen_patch.py changes too. Everything else must still be stock.
SHARED = (EV_SLOT, FLASH_SWITCH, FONT_MAP)


def patch(app):
    """The new bytes by file offset, and where each function went."""
    begin, end = HOST
    for at, command in COMMANDS.items():
        if word(app, at) != BASE + command:
            raise ValueError("The debug commands are not where expected")
    chosen = screen(app)[0] - SCREEN_SLOT + CHOSEN
    if any(app[chosen - 12 : chosen + 16]):
        raise ValueError("The place for the choices is taken")
    for site in (SHOWN, *READ, *CHANGED):
        near = (site - 4, site - 8)  # mov r0, #0xe5
        if 0xE3A000E5 not in [word(app, at) for at in near]:
            raise ValueError(f"The flash setting is not used at {site:#x}")
    found = {name: target(app, site) for name, site in CALLED.items()}
    calls = {target(app, i) for i in (SHOWN, *READ)}, {target(app, i) for i in CHANGED}
    if calls[0] != {found["setting"]} or len(calls[1]) != 1:
        raise ValueError("The flash menu does not use its setting as expected")
    # add r1, r4, #0x124; add r2, r4, #0x134; and the metered exposure at r4 + 0xdd0
    if (word(app, 0x2DC72C), word(app, 0x2DC740)) != (0xE2841F49, 0xE2842F4D) or word(
        app, 0x2CA01C
    ) != 0xE284EEDD:
        raise ValueError("The exposure is not worked out where expected")
    if word(app, HOLD_EVENT) != 0x11060122:
        raise ValueError("Holding Wi-Fi is not handled where expected")
    below, _ = screen_patch.patch(app)
    labels = [below[FLASH_LABELS + 4 * i] for i in (0, 1)]  # AUTO and 100 are there

    tables = end - 4 * (len(MICROSECONDS) + len(ISOS) + len(TIMES))
    found |= {name: target(app, site) for name, site in CALLS.items()}
    found |= {
        "flash_labels": FLASH_LABELS,
        "ev_labels": screen_patch.EV_LABELS,
        "change_setting": calls[1].pop(),
        "stock_close": word(app, HOLD_EVENT + 4) - BASE,
        "chosen": chosen,
        "showing": chosen + 8,
        "wifi_reads": word(app, WIFI_READS) - BASE,
        "manual_times": tables,
        "manual_labels": tables + 4 * len(MICROSECONDS),
    }
    code, symbols = link(begin, found, source="manual_patch.c")
    code = bytearray(code)
    for label in (ISOS + TIMES)[2:]:
        labels.append(struct.pack("<I", BASE + begin + len(code)))
        code += label.encode() + b"\0"
    code, numbers = screen_patch.pictured(app, begin, code, SMALL)
    font = begin + len(code)
    for character, number in {**screen_patch.characters(app, below), **numbers}.items():
        code += struct.pack("<II", ord(character), number)
    if len(code) > tables - begin:
        raise ValueError(f"{len(code)} bytes do not fit in {tables - begin}")

    times = struct.pack(f"<{len(MICROSECONDS)}I", *MICROSECONDS)
    changes = {begin: bytes(code), tables: times + b"".join(labels)}
    for at in COMMANDS:
        changes[at] = struct.pack("<I", BASE + symbols["debug_command"])
    for sites, name in (((SHOWN,), "menu_label"), ((OPENS,), "menu_opens"), (READ, "menu_get"), (CHANGED, "menu_set")):  # fmt: skip
        for site in sites:
            changes[site] = branch(site, symbols[name], 0xEB)
    changes[HOLD_EVENT + 4] = struct.pack("<I", BASE + symbols["hold_hook"])
    changes[TICK] = branch(TICK, symbols["tick_hook"], 0xEB)
    changes[EXPOSURE] = branch(EXPOSURE, symbols["exposure_hook"], 0xEB)
    changes[EV_SLOT] = struct.pack("<I", BASE + symbols["top_row"])
    changes[FONT_MAP] = struct.pack("<I", BASE + font)
    changes[FLASH_SWITCH] = branch(FLASH_SWITCH, symbols["flash_switch_hook"], 0xEB)
    return changes, symbols
