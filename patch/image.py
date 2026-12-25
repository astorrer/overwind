"""Build the patched firmware from its source, and store the release for the page.

    python3 patch/image.py            check that docs/releases.json matches the source
    python3 patch/image.py --update   store the compiled changes there
    python3 patch/image.py OUT.bin    write the patched firmware

One official release, one patch, one result. The patch is written in four layers, which
the tests also try apart from each other. Needs clang, liblzma and the official files.
"""

import ctypes
import hashlib
import json
import lzma
import os
import struct
import sys
from functools import cache
from pathlib import Path

import manual_patch
import raw10_patch
import screen_font
import screen_patch

VERSION = "V1.2.5"
OFFICIAL = "5ca3161f6395d5b1ccae95124893cd1fa2c4ebb3b8d67c0d211d6687fa1b219a"
CAMERAS = ["PS135 Alloy"]  # The patch has run on these
LAYERS = ("raw", "font", "screen", "manual")  # The last needs screen
KIT = Path(
    os.environ.get("PS135_FIRMWARE")
    or Path.home() / ".local/share/plenka/recovery/PS135-0.3.5"
)
RELEASES = Path(__file__).parent.parent / "docs/releases.json"

RTOS_ENTRY, RTOS_LIMIT = 164, 0x2C0000  # From the partition table in the device tree
IMAGE_SUM, IMAGE_SIZE, APP_SIZE, APP_SUM, BLOCK_SUM = 0x24, 0x1C, 0x268, 0x26E, 4
DICTIONARY = 0x100000


def sha(data):
    return hashlib.sha256(data).hexdigest()


def total(data):
    """Vendor checksum: each halfword plus its index. Valid data adds up to zero."""
    words = struct.unpack(f"<{len(data) // 2}H", data)
    return (sum(words) + len(words) * (len(words) - 1) // 2) & 0xFFFF


def seal(data, at):
    data[at : at + 2] = b"\0\0"
    struct.pack_into("<H", data, at, -total(data) & 0xFFFF)
    if total(data):
        raise ValueError("Checksum did not settle")


def split(image):
    """The application inside an image, after checking every checksum around it."""
    offset, size, part = struct.unpack_from("<III", image, RTOS_ENTRY)
    block = image[offset : offset + size]
    length, packed = struct.unpack_from(">II", block, 8)
    if part != 6 or block[:4] != b"BCL1" or block[6:8] != b"\0\x0b":
        raise ValueError("Unexpected application container")
    app = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(block[16:])
    if not len(app) == length == struct.unpack_from("<I", app, APP_SIZE)[0]:
        raise ValueError("Unexpected application size")
    if packed + 16 != size or struct.unpack_from("<I", image, IMAGE_SIZE)[0] != len(
        image
    ):
        raise ValueError("Unexpected image size")
    if total(image) or total(block) or total(app):
        raise ValueError("Checksum mismatch")
    return app


def compress(app):
    """LZMA in the vendor's form: known size, no end marker, same settings."""

    class Filter(ctypes.Structure):
        _fields_ = [("id", ctypes.c_uint64), ("options", ctypes.c_void_p)]

    library = ctypes.CDLL("liblzma.so.5")
    options = ctypes.create_string_buffer(512)
    if library.lzma_lzma_preset(options, ctypes.c_uint32(9 | 1 << 31)):
        raise ValueError("No LZMA preset")
    struct.pack_into("<I", options, 0, DICTIONARY)
    # struct lzma_options_lzma: ..., depth, ext_flags, ext_size_low, ext_size_high
    if struct.unpack_from("<3I", options, 20) != (3, 0, 2):
        raise ValueError("Unexpected liblzma layout")
    struct.pack_into("<3I", options, 48, 0, len(app) & 0xFFFFFFFF, len(app) >> 32)
    filters = (Filter * 2)(
        Filter(0x4000000000000002, ctypes.addressof(options)), Filter(2**64 - 1, None)
    )
    output = ctypes.create_string_buffer(len(app))
    used = ctypes.c_size_t(0)
    result = library.lzma_raw_buffer_encode(
        filters, None, app, ctypes.c_size_t(len(app)), output, ctypes.byref(used),
        ctypes.c_size_t(len(app)),
    )  # fmt: skip
    if result:
        raise ValueError(f"liblzma failed: {result}")
    return struct.pack("<BIQ", 0x5D, DICTIONARY, len(app)) + output.raw[: used.value]


def pack(stock, app):
    """Put an application of the same size into a stock image."""
    app = bytearray(app)
    seal(app, APP_SUM)
    offset = struct.unpack_from("<I", stock, RTOS_ENTRY)[0]
    old = stock[offset : offset + 16]
    code = compress(bytes(app))
    code += bytes(-len(code) % 8)
    block = bytearray(old[:8] + struct.pack(">II", len(app), len(code)) + code)
    seal(block, BLOCK_SUM)
    if len(block) > RTOS_LIMIT:
        raise ValueError("The application does not fit its partition")
    image = bytearray(stock[:offset]) + block
    image += bytes(-len(image) % 16)
    struct.pack_into("<I", image, RTOS_ENTRY + 4, len(block))
    struct.pack_into("<I", image, IMAGE_SIZE, len(image))
    seal(image, IMAGE_SUM)
    if split(bytes(image)) != bytes(app):
        raise ValueError("The image does not unpack to the same application")
    return bytes(image), bytes(app)


@cache
def official():
    stock = (KIT / f"{VERSION}.stock").read_bytes()
    if sha(stock) != OFFICIAL:
        raise ValueError(f"This is not the official {VERSION}")
    return stock


@cache
def application(*layers):
    """The official application with these layers, checksum included."""
    original = split(official())
    app = bytearray(original)

    def put(changes, shared=()):
        for at, new in changes.items():
            for i in range(at, at + len(new)):
                if app[i] != original[i] and i not in shared:
                    raise ValueError(f"Two layers change {i:#x}")
            app[at : at + len(new)] = new

    if "raw" in layers:
        app[:] = raw10_patch.patch(original, VERSION)[0]
    if "font" in layers:
        put(screen_font.patch(original))
    if "screen" in layers:
        below = screen_patch.patch(original)[0]
        put(below)
        if "raw" in layers:  # These two share the top of the screen
            shared = screen_patch.with_raw(original)
            put(shared, {at + i for at, new in shared.items() for i in range(len(new))})
    if "manual" in layers:
        put(
            manual_patch.patch(original)[0],
            {at + i for at in manual_patch.SHARED for i in range(len(below[at]))},
        )
    seal(app, APP_SUM)
    return bytes(app)


@cache
def image(*layers):
    return pack(official(), application(*layers))[0]


def release():
    """What the page needs. Only bytes that differ, so none of Rewindpix's."""
    original, app = split(official()), bytearray(application(*LAYERS))
    app[APP_SUM : APP_SUM + 2] = original[APP_SUM : APP_SUM + 2]  # The page seals it
    changes, at = {}, 0
    while at < len(app):
        if app[at : at + 4096] == original[at : at + 4096]:
            at += 4096
            continue
        end = at
        while end < len(app) and app[end] != original[end]:
            end += 1
        if end > at:
            changes[hex(at)] = app[at:end].hex()
        at = end + 1
    return {
        "version": VERSION,
        "cameras": CAMERAS,
        "size": len(official()),
        "official": OFFICIAL,
        "patched": sha(image(*LAYERS)),
        "changes": changes,
    }


def main():
    stored = json.loads(RELEASES.read_text()) if RELEASES.exists() else []
    made = release()
    if sys.argv[1:] == ["--update"]:
        stored = [i for i in stored if i["version"] != VERSION] + [made]
        RELEASES.write_text(json.dumps(stored, separators=(",", ":")) + "\n")
    elif sys.argv[1:]:
        with open(sys.argv[1], "xb") as file:  # Never replaces a file
            file.write(image(*LAYERS))
    elif made not in stored:
        raise SystemExit("docs/releases.json does not match the source")
    print(VERSION, made["patched"])


if __name__ == "__main__":
    main()
