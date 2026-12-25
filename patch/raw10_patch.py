"""Place raw10_patch.c into a decompressed stock application, in memory.

image.py makes the installable image from this. Needs clang.
Offsets are V1.2.5 file offsets, moved by a known distance for older releases.
"""

import struct
import subprocess
import tempfile
from pathlib import Path

BASE = 0x10000
# Distance back from V1.2.5: low drivers and file system, still capture code.
SHIFTS = {"V1.2.1D": (0x100, 0x11B8), "V1.2.4": (0xC0, 0x678), "V1.2.5": (0, 0)}
KERNEL = {"V1.2.1D": 0x60, "V1.2.4": 0x20, "V1.2.5": 0}
# Six serial-console debug commands ("buf", "saveraw", "dump_fastboot", "dbglevel", "patgen",
# "savemem") that sit next to each other and are reached only through this table.
HOST = (0x10683C, 0x1070A0)
COMMANDS = {
    0x107370: 0x10683C,
    0x10737C: 0x106894,
    0x107328: 0x106B94,
    0x107310: 0x106CDC,
    0x107358: 0x106D90,
    0x107388: 0x106F0C,
}
FORMAT_CALLS = {
    "V1.2.1D": (0x41628C, 0x416A20),
    "V1.2.4": (0x4162C4, 0x416A58),
    "V1.2.5": (0x416394, 0x416B28),
}
# The RAW switch, V1.2.5 only: V1.2.1D uses the place for the icon itself, and V1.2.4 has
# no double tap to copy. RAW is always on in those.
SWITCH = "V1.2.5"
KEY_MODE, KEY_MODE_EVENT = 0x43A914, 0x11060104  # The stock handler for a tap on M
READ_BUTTONS = 0x4469A0  # The call for everything but the shutter
CARD_FULL = 0x43B67C  # Where a press of the shutter asks if the card is full
ORIGINAL_NAME = (
    b"A:\\DCIM\\Original_Film\\%s%04d.JPG\0"  # Numbered by the files there, plus 1
)
SWITCH_CALLED = {
    "card_check": CARD_FULL,
    "read_buttons": READ_BUTTONS,
    "camera_mode": 0x445ABC,
    "special_mode": 0x445AD0,
    "post_event": 0x445B40,
    "buttons_locked": 0x43A970,
    "starting_up": 0x43A97C,
    "wifi_busy": 0x43A9B0,
    "change_setting": 0x43A9EC,
    "setting": 0x43A9DC,
    "save_settings": 0x441530,
    "draw_screen": 0x43B00C,
    "format": 0x417368,
}
# A place for a picture on the main screen, and two picture numbers, that stock leaves
# empty. Between the exposure setting and the battery.
SCREEN_SLOT, PICTURES, PICTURE_AT = 0x30, (65, 66), (64, 10)
# Twelve zero bytes in the third entry of that slot, which is never looked up.
SPARE = 4 + 44 * 2 + 16
PICTURE = """
####...##..#...#
#...#.#..#.#...#
#...#.#..#.#...#
####..#..#.#...#
#.#...####.#.#.#
#..#..#..#.#.#.#
#...#.#..#.##.##
#...#.#..#.#...#
""".split()
# Where stock releases the first frame, then pulls and releases the later ones. The
# first release always runs before the rest.
FRAMES = {
    0x5BC2F4: ("raw_release", "keep_hook"),
    0x5BC984: ("raw_pull", "screennail_hook"),
    0x5BCFEC: ("raw_release", "release_hook"),
    0x5BC958: ("raw_pull", "main_hook"),
    0x5BD0F8: ("raw_release", "release_hook"),
}
# Functions taken from a stock call in the capture code.
CALLED = {
    "raw_pull": 0x5BBFE4,
    "raw_release": 0x5BD0F8,
    "develop_stop": 0x5BD830,
    "map": 0x5BD38C,
    "unmap": 0x5BD46C,
    "delay_ms": 0x5BE5C8,
    "jpeg_status": 0x5BE2BC,
    "card_free": 0x5BE30C,
    "flag_set": 0x5BE394,
}
# Functions with their own name in a message, checked against it.
NAMED = {
    "flush": (0x1746A0, "hd_common_mem_flush_cache"),
    "file_open": (0x353E54, "FileSys_OpenFile"),
    "file_write": (0x353FD8, "FileSys_WriteFile"),
    "file_close": (0x353ED0, "FileSys_CloseFile"),
    "file_delete": (0x35397C, "FileSys_DeleteFile"),
    "make_dir": (0x35457C, "FileSys_MakeDir"),
    "flag_clear": (0x938EC, "vos_flag_clr"),
    "flag_check": (0x93D80, "vos_flag_chk"),
}
CFLAGS = (
    "--target=armv7a-none-eabi -marm -mfloat-abi=soft -Oz -ffreestanding -fno-builtin "
    "-fno-pic -mno-movt -mno-unaligned-access -fno-unwind-tables -fno-jump-tables "
    "-Wall -Wextra -Wno-unused-parameter -Werror -c"
).split()


def word(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def target(app, site):
    """Where a stock bl at this file offset goes."""
    code = word(app, site)
    if code >> 24 != 0xEB:
        raise ValueError(f"No call at {site:#x}")
    return site + 8 + 4 * ((code & 0xFFFFFF) - ((code & 0x800000) << 1))


def called(app):
    """Every file offset some stock bl goes to, so a function's true first instruction."""
    found = set()
    for site in range(0, len(app) - 3, 4):
        if app[site + 3] == 0xEB:
            found.add(target(app, site))
    return found


def branch(site, to, opcode):
    return struct.pack("<I", opcode << 24 | ((to - site - 8) >> 2) & 0xFFFFFF)


def loaded(app, load):
    """The literal an ldr rX, [pc, #n] at this file offset reads."""
    if word(app, load) & 0x0FFF0000 != 0x059F0000:
        raise ValueError(f"No literal load at {load:#x}")
    return word(app, load + 8 + (word(app, load) & 0xFFF))


def relative(app, load, add):
    """File offset formed by that literal and a later add rX, pc, rX."""
    if word(app, add) & 0x0FFF0FF0 != 0x008F0000:
        raise ValueError(f"No address at {add:#x}")
    return (loaded(app, load) + add + 8) & 0xFFFFFFFF


def names(app, function, text):
    """Does this function refer to its own name?"""
    for at in range(function, function + 0x100, 4):
        if word(app, at) & 0x0FFF0FF0 != 0x008F0000:
            continue
        register = word(app, at) & 15
        for load in range(at - 4, function - 4, -4):
            if word(app, load) & 0x0FFFF000 == 0x059F0000 | register << 12:
                where = relative(app, load, at)
                if app[where : where + len(text) + 1] == text.encode() + b"\0":
                    return True
                break
    return False


def screen(app):
    """File offsets of the main screen's empty picture slot, the picture table, and what
    picture positions in that table count from."""

    def table(load, add, name):
        return word(app, relative(app, load, add) + loaded(app, name))

    pages = table(0x43183C, 0x431848, 0x4318AC) - BASE
    pictures = table(0x430784, 0x430794, 0x430788) - BASE
    pixels = table(0x430CD8, 0x430CEC, 0x430EA0) - BASE
    slot = pages + SCREEN_SLOT
    empty = [word(app, slot)] + [word(app, slot + 4 + 44 * i) for i in (0, 1)]
    sizes = [word(app, pictures + 8 * i + 4) for i in PICTURES]
    if empty != [0, 0xFFFF, 0xFFFF] or any(sizes) or any(app[slot + SPARE :][:12]):
        raise ValueError("The place for the RAW icon is taken")
    return slot, pictures, pixels


def addresses(app, version):
    """Every extern in raw10_patch.c, as a file offset."""
    drivers, capture = SHIFTS[version]
    found = {name: target(app, site - capture) for name, site in CALLED.items()}
    for name, (offset, text) in NAMED.items():
        found[name] = offset - (KERNEL[version] if offset < 0x100000 else drivers)
        if not names(app, found[name], text):
            raise ValueError(f"{text} is not where expected")
    getters = {target(app, site) for site in FORMAT_CALLS[version]}
    if len(getters) != 1:
        raise ValueError("The format calls disagree")
    found["sensor_get"] = getters.pop()
    if version == SWITCH:
        found |= {name: target(app, site) for name, site in SWITCH_CALLED.items()}
    # A few instructions into a function also contains its name, and crashes.
    starts = called(app)
    for name, offset in found.items():
        if offset not in starts:
            raise ValueError(f"Stock code never calls {name} at {offset:#x}")
    table = relative(app, 0x5BE2B0 - capture, 0x5BE2C4 - capture)
    for name, load in (("jpegs_queued", 0x5BE2C0), ("jpegs_written", 0x5BE2C8)):
        found[name] = word(app, table + loaded(app, load - capture)) - BASE
    found["photo_running"] = relative(app, 0x5BA8E8 - capture, 0x5BA8F4 - capture)
    found["writer_running"] = relative(app, 0x5BAA30 - capture, 0x5BAA3C - capture)
    found["writer_flag"] = relative(app, 0x5BE384 - capture, 0x5BE38C - capture)
    found["jpeg_path"] = relative(app, 0x5B7AC4 - capture, 0x5B7AD0 - capture)
    found["leave_rest"] = 0x5BC0DC - capture
    if version == SWITCH:
        if not names(app, KEY_MODE, "UIFlowWndPhoto_OnKeyMode"):
            raise ValueError("The M button is not handled where expected")
        found["stock_key_mode"] = KEY_MODE
        found["photo_state"] = (
            word(app, relative(app, 0x43A7D8, 0x43A7E0) + loaded(app, 0x43A854)) - BASE
        )
        found["taps"] = screen(app)[0] + SPARE
        name = relative(app, 0x417344, 0x417358)
        if not app.startswith(ORIGINAL_NAME, name):
            raise ValueError("The film originals are not named where expected")
        found["number_format"] = name + ORIGINAL_NAME.index(b"%04d")
        table = relative(app, 0x417248, 0x417258)
        found["originals"] = word(app, table + loaded(app, 0x41733C)) - BASE
    return found


def link(host, externs, *flags, source="raw10_patch.c"):
    """Compile, lay the code out at host, and resolve it. Offsets, not addresses."""
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "patch.o"
        source = Path(__file__).with_name(source)
        subprocess.run(
            ["clang", *CFLAGS, *flags, str(source), "-o", str(output)], check=True
        )
        elf = output.read_bytes()
    start, size, count, strings = (
        word(elf, 32),
        *struct.unpack_from("<HHH", elf, 46),
    )
    sections = [struct.unpack_from("<10I", elf, start + i * size) for i in range(count)]

    def text(table, offset):
        at = sections[table][4] + offset
        return elf[at : elf.index(b"\0", at)].decode()

    placed, code = {}, b""
    loadable = [i for i, s in enumerate(sections) if s[1] in (1, 8) and s[2] & 2]
    for i in sorted(loadable, key=lambda i: text(strings, sections[i][0]) != ".text.0"):
        name, _, _, _, offset, length, *_ = sections[i]
        if not length:
            continue
        if text(strings, name) not in (".text", ".text.0"):
            raise ValueError(f"Unexpected data in {text(strings, name)}")
        placed[i] = len(code)
        code += elf[offset : offset + length]
    code, symbols = bytearray(code), {}

    def symbol(table, index):
        name, value, _, _, _, section = struct.unpack_from(
            "<IIIBBH", elf, sections[table][4] + 16 * index
        )
        name = text(sections[table][6], name)
        return host + placed[section] + value if section else externs[name]

    for i, section in enumerate(sections):
        if section[1] == 2:
            for index in range(section[5] // 16):
                name, _, _, _, _, where = struct.unpack_from(
                    "<IIIBBH", elf, section[4] + 16 * index
                )
                if where in placed:
                    symbols[text(section[6], name)] = symbol(i, index)
        if section[1] != 9 or section[7] not in placed:
            continue
        for at in range(section[4], section[4] + section[5], 8):
            offset, info = struct.unpack_from("<II", elf, at)
            spot = placed[section[7]] + offset
            to, old = symbol(section[6], info >> 8), word(code, spot)
            if info & 255 == 2:  # R_ARM_ABS32
                new = struct.pack("<I", BASE + to + old)
            elif info & 255 in (28, 29):  # R_ARM_CALL, R_ARM_JUMP24
                addend = 4 * ((old & 0xFFFFFF) - ((old & 0x800000) << 1)) + 8
                new = branch(host + spot, to + addend, old >> 24)
            else:
                raise ValueError(f"Unexpected relocation {info & 255}")
            code[spot : spot + 4] = new
    return bytes(code), symbols


def patch(app, version):
    """Return the patched application and the file offsets it may differ at."""
    drivers, capture = SHIFTS[version]
    begin, end = (i - drivers for i in HOST)
    for at, command in COMMANDS.items():
        if word(app, at - drivers) != BASE + command - drivers:
            raise ValueError("The debug commands are not where expected")
    flags = ["-DWITH_SWITCH"] if version == SWITCH else []
    code, symbols = link(begin, addresses(app, version), *flags)
    # One byte a pixel, 0 is lit.
    picture = len(code)
    if version == SWITCH:
        code += bytes(dot != "#" for row in PICTURE for dot in row)
    if len(code) > end - begin:
        raise ValueError(f"{len(code)} bytes do not fit in {end - begin}")
    leave = 0x5BC0D8 - capture
    if word(app, leave) != 0xE24BD028:
        raise ValueError("The callback does not end where expected")
    changes = {begin: code, leave: branch(leave, symbols["leave_hook"], 0xEA)}
    for at in COMMANDS:
        changes[at - drivers] = struct.pack("<I", BASE + symbols["debug_command"])
    saved = 0x5BE380 - capture
    if word(app, saved) != 0xE12FFF33:  # blx r3
        raise ValueError("The JPEG writer does not report where expected")
    changes[saved] = branch(saved, symbols["saved_hook"], 0xEB)
    sites = {at: "raw10_format" for at in FORMAT_CALLS[version]}
    if version == SWITCH:
        slot, pictures, pixels = screen(app)
        changes[slot] = struct.pack("<I", BASE + symbols["raw_off"])
        for i, number in enumerate(PICTURES):
            changes[slot + 4 + 44 * i] = struct.pack("<3I", number, *PICTURE_AT)
        changes[pictures + 8 * PICTURES[0]] = struct.pack(
            "<IHH",
            (begin + picture - pixels) & 0xFFFFFFFF,
            len(PICTURE[0]),
            len(PICTURE),
        )
        handler = struct.pack("<II", KEY_MODE_EVENT, BASE + KEY_MODE)
        if app.count(handler) != 1:
            raise ValueError("The M button is not handled once")
        changes[app.index(handler) + 4] = struct.pack(
            "<I", BASE + symbols["key_mode_hook"]
        )
        sites[READ_BUTTONS] = "buttons_hook"
        sites[CARD_FULL] = "card_full_hook"
    for at, (stock, hook) in FRAMES.items():
        sites[at - capture] = hook
        if target(app, at - capture) != target(app, CALLED[stock] - capture):
            raise ValueError("A frame is not pulled or released where expected")
    sites[CALLED["develop_stop"] - capture] = "save_hook"
    for at, name in sites.items():
        target(app, at)
        changes[at] = branch(at, symbols[name], 0xEB)
    new = bytearray(app)
    for at, data in changes.items():
        new[at : at + len(data)] = data
    return bytes(new), {at: len(data) for at, data in changes.items()}, symbols
