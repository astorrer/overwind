# /// script
# requires-python = ">=3.11"
# dependencies = ["unicorn==2.1.4"]
# ///
"""Offline PS135 ARM function tests. No camera, network, or writable flash."""

import hashlib
import lzma
import os
import struct
import unittest
from pathlib import Path

from unicorn import (
    UC_ARCH_ARM,
    UC_HOOK_CODE,
    UC_MODE_ARM,
    UC_PROT_EXEC,
    UC_PROT_READ,
    UC_PROT_WRITE,
    Uc,
)
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2,
    UC_ARM_REG_FP,
    UC_ARM_REG_FPEXC,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R7,
    UC_ARM_REG_R8,
    UC_ARM_REG_SL,
    UC_ARM_REG_SP,
)

KIT = Path(
    os.environ.get("PS135_FIRMWARE")
    or Path.home() / ".local/share/plenka/recovery/PS135-0.3.5"
)
BASE = 0x10000
STACK = 0x2000000
RETURN = BASE + 0x1000
# Stock image SHA-256, settings pointer offset, startup normalization, Wi-Fi mode decision.
BUILDS = {
    "V1.2.1D": (
        "2448d407cc558b8be4511cb3e6d7ffa4540efe4c34e49dd9d56ccb3c72dbab09",
        0x1BCE8,
        0x4321BC,
        0x4336C8,
    ),
    "V1.2.4": (
        "02234d292ad3d9092876d324dfe59764fff2dd5d6df21deefb0de8321ac7c427",
        0x1BD10,
        0x432E54,
        0x4343B4,
    ),
    "V1.2.5": (
        "5ca3161f6395d5b1ccae95124893cd1fa2c4ebb3b8d67c0d211d6687fa1b219a",
        0x1BD10,
        0x4330C4,
        0x434630,
    ),
}


def application(version):
    image = (KIT / (version + ".stock")).read_bytes()
    if hashlib.sha256(image).hexdigest() != BUILDS[version][0]:
        raise ValueError("Offsets only apply to this exact stock release")
    offset, size, part = struct.unpack_from("<III", image, 164)
    block = image[offset : offset + size]
    if part != 6 or block[:4] != b"BCL1":
        raise ValueError("Unexpected application container")
    code = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(block[16:])
    if len(code) != int.from_bytes(block[8:12], "big") or version.encode() not in code:
        raise ValueError("Unexpected application contents")
    return code


class Camera:
    def __init__(self, version):
        app = application(version)
        _, pointer, self.normalize, self.decision = BUILDS[version]
        self.flags = struct.unpack_from("<I", app, pointer)[0] + 0xC4
        # At the client check r5 + the PC-relative literal addresses the settings pointer.
        displacement = struct.unpack_from("<I", app, self.decision + 0x124)[0]
        self.table = BASE + pointer - displacement
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(BASE, (len(app) + 4095) & ~4095, UC_PROT_READ | UC_PROT_EXEC)
        self.cpu.mem_write(BASE, app)
        self.cpu.mem_map(0x970000, 0x20000, UC_PROT_READ | UC_PROT_WRITE)
        self.cpu.mem_map(STACK - 0x10000, 0x10000, UC_PROT_READ | UC_PROT_WRITE)

    def put(self, address, value):
        self.cpu.mem_write(address, struct.pack("<I", value))

    def set_flag(self, key, value):
        self.put(self.flags + 4 * key, value)

    def flag(self, key):
        return int.from_bytes(self.cpu.mem_read(self.flags + 4 * key, 4), "little")

    def run(self, start, *ends):
        """File offsets. Stop at return or a specified observation point."""
        cpu = self.cpu
        cpu.reg_write(UC_ARM_REG_SP, STACK - 0x200)
        cpu.reg_write(UC_ARM_REG_FP, STACK - 0x80)
        cpu.reg_write(UC_ARM_REG_LR, RETURN)
        hooks = []
        for end in ends:
            address = BASE + end
            hooks.append(
                cpu.hook_add(
                    UC_HOOK_CODE,
                    lambda uc, *_: uc.emu_stop(),
                    begin=address,
                    end=address,
                )
            )
        try:
            cpu.emu_start(BASE + start, RETURN, timeout=500000, count=50000)
        finally:
            for hook in hooks:
                cpu.hook_del(hook)
        pc = cpu.reg_read(UC_ARM_REG_PC)
        if pc not in ([BASE + e for e in ends] or [RETURN]):
            raise RuntimeError(f"Unexpected stop at {pc:#x}")
        return pc - BASE

    def wifi_path(self):
        p = self.decision
        return {p + 16: "AP", p + 92: "client", p + 48: "skip"}[
            self.run(p, p + 16, p + 92, p + 48)
        ]

    def menu(self, flash):
        # Run the actual menu selection call, then the display routine up to string copy.
        self.run(0x43A8AC if flash else 0x43A74C, 0x43A8B4 if flash else 0x43A754)
        self.run(0x4300D0, 0x430108, 0x430164)
        ptr = self.cpu.reg_read(UC_ARM_REG_R1)
        return bytes(self.cpu.mem_read(ptr, 24)).split(b"\0")[0].decode("ascii")


class SensorTests(unittest.TestCase):
    def test_imx258_registers_and_selection(self):
        for version, select in zip(BUILDS, (0xE299C, 0xE29DC, 0xE2AC0), strict=True):
            with self.subTest(version=version):
                app = application(version)
                # Sensor register records are four little-endian words per write.
                begin = app.index(struct.pack("<4I", 0x112, 1, 10, 0))
                regs = {
                    reg: value
                    for reg, size, value, _ in struct.iter_unpack(
                        "<4I", app[begin : begin + 85 * 16]
                    )
                    if size == 1
                }
                self.assertEqual((regs[0x112], regs[0x113]), (10, 10))
                self.assertEqual(
                    tuple(regs[i] * 256 + regs[i + 1] for i in (0x34C, 0x34E)),
                    (4208, 3120),
                )
                table = app.index(struct.pack("<II", 4208, 3120))
                self.assertEqual(
                    struct.unpack_from("<4I", app, table + 8), (0, 160, 4208, 2800)
                )
                self.assertEqual(
                    struct.unpack_from("<4I", app, table + 168), (808, 588, 2592, 1944)
                )
                # Enter after the diagnostic print with a synthetic mode request.
                cam = Camera(version)
                request = STACK - 0x1000
                for width, height, mode in [
                    (2592, 1944, 1),
                    (4000, 2672, 0),
                    (4208, 3120, 0),
                ]:
                    cam.cpu.mem_write(
                        request, struct.pack("<6I", 3000, width, height, 2, 0, 1)
                    )
                    cam.put(request + 0x3C, 0xFFFFFFFF)
                    cam.cpu.reg_write(UC_ARM_REG_R4, request)
                    cam.run(select, select + 0x4F4, select + 0x530)
                    self.assertEqual(
                        int.from_bytes(cam.cpu.mem_read(request + 0x3C, 4), "little"),
                        mode,
                    )

    def test_single_sensor_copy_option(self):
        # V1.2.5 ImageApp_Photo_Config. Initialize only the synthetic sensor slots.
        for sensors in (1, 2):
            cam = Camera("V1.2.5")
            cam.cpu.mem_map(0xA83000, 0x2000, UC_PROT_READ | UC_PROT_WRITE)
            cam.put(0xA83E58 + 0x88, 1)
            cam.put(0xA83E58 + 0x114, sensors - 1)
            cam.cpu.reg_write(UC_ARM_REG_R0, 31)
            cam.cpu.reg_write(UC_ARM_REG_R1, 1)
            stop = cam.run(0x5B4BFC, 0x5B5240, 0x5B4CC4)
            if sensors == 1:
                self.assertEqual(stop, 0x5B5240)
                msg = cam.cpu.reg_read(UC_ARM_REG_R0)
                self.assertIn(b"unsupport 1 sensor", bytes(cam.cpu.mem_read(msg, 48)))
            else:
                self.assertEqual(stop, 0x5B4CC4)
            self.assertEqual(
                int.from_bytes(cam.cpu.mem_read(0xA83E4C, 4), "little"), sensors - 1
            )

    def test_sensor_packing(self):
        # Separate driver stages. Transfer only the format between them, using
        # synthetic state and scratch RAM instead of a live device or its DMA.
        for version, delta in (("V1.2.1D", 0x100), ("V1.2.4", 0xC0), ("V1.2.5", 0)):
            cam = Camera(version)
            cpu = cam.cpu
            table, data, state, registers = (STACK - i * 0x1000 for i in range(1, 5))
            fp = STACK - 0x80
            for depth, expected in [(8, 0), (10, 1), (12, 2)]:
                with self.subTest(version=version, depth=depth):
                    cam.put(table, data)
                    cam.put(data + 0x24, 0x41000000 | depth << 16)
                    cpu.reg_write(UC_ARM_REG_R0, table)
                    cpu.reg_write(UC_ARM_REG_R1, state)
                    cpu.reg_write(UC_ARM_REG_R2, 0)
                    cam.run(0x129F5C - delta, 0x12A170 - delta)
                    ptr = cpu.reg_read(UC_ARM_REG_R2)
                    mode = int.from_bytes(cpu.mem_read(ptr, 4), "little")
                    self.assertEqual(mode, expected)

                    # Uncompressed Bayer branch of kdrv_sie_set_load_data_format.
                    cam.put(data + 0x20, mode)
                    cpu.reg_write(UC_ARM_REG_R8, table)
                    cpu.reg_write(UC_ARM_REG_R6, 0)
                    cam.run(0x143EF4 - delta, 0x143FCC - delta)
                    pack = int.from_bytes(cpu.mem_read(fp - 0x28, 4), "little")
                    self.assertEqual(pack, expected)

                    # Run the parameter transfer and the register builder against
                    # a mock register bank, skipping locks and hardware reads.
                    cpu.reg_write(UC_ARM_REG_R5, fp - 0x28)
                    cpu.reg_write(UC_ARM_REG_R4, fp - 0x44)
                    cam.run(0x2C119C - delta, 0x2C11BC - delta)
                    desc = cpu.reg_read(UC_ARM_REG_R1)
                    self.assertEqual(
                        int.from_bytes(cpu.mem_read(desc + 0x14, 4), "little"), expected
                    )
                    cam.put(desc, 0)
                    cam.put(registers + 0x60, 0x00030000)
                    cam.put(table, registers)
                    cam.put(state, table)
                    cpu.reg_write(UC_ARM_REG_R4, desc)
                    cpu.reg_write(UC_ARM_REG_R5, state)
                    cpu.reg_write(UC_ARM_REG_R1, 0)
                    cam.run(0x2C0DB0 - delta, 0x2C0E3C - delta)
                    word = int.from_bytes(cpu.mem_read(registers + 0x60, 4), "little")
                    self.assertEqual((word >> 16) & 3, expected)

    def test_still_memory(self):
        # PhotoExe_CommPoolInit. Retain the real format lookup and size arithmetic.
        for version, anchor, lookup, fmt_label in (
            ("V1.2.1D", 0x41623C, 0x40AD54, 0x1766D8),
            ("V1.2.4", 0x416274, 0x40AD94, 0x176718),
            ("V1.2.5", 0x416344, 0x40AE68, 0x1767D8),
        ):
            with self.subTest(version=version):
                cam = Camera(version)
                cpu = cam.cpu
                cpu.mem_map(0x91D000, 0x53000, UC_PROT_READ | UC_PROT_WRITE)

                def substitute(uc, address, size, user):
                    offset = address - BASE
                    if offset == anchor - 0x1C:
                        # No output device. Use the firmware's 640 x 480 fallback.
                        uc.reg_write(UC_ARM_REG_R0, 1)
                    elif offset == lookup + 0x20:
                        # Secondary, unused device tree.
                        uc.reg_write(UC_ARM_REG_R0, 0)
                    elif offset == lookup + 0x32C or offset == lookup + 0x2B8:
                        fmt = uc.reg_read(UC_ARM_REG_R2)
                        self.assertEqual(
                            bytes(uc.mem_read(fmt, 24)), b"/sensor_ssenif/ssenif@%d"
                        )
                        self.assertEqual(uc.reg_read(UC_ARM_REG_R3), 0)
                        uc.mem_write(
                            uc.reg_read(UC_ARM_REG_R0), b"/sensor_ssenif/ssenif@0\0"
                        )
                    uc.reg_write(UC_ARM_REG_PC, address + 4)

                # Skip display calls and diagnostics, plus the two helpers above.
                for off in [
                    anchor + i for i in (-0x28, -0x1C, 0x80, 0xA0, 0xC8, 0x17C)
                ] + [lookup + 0x20, lookup + 0x32C, lookup + 0x2B8]:
                    cpu.hook_add(
                        UC_HOOK_CODE, substitute, begin=BASE + off, end=BASE + off
                    )
                cam.run(anchor - 0x48, anchor + 0x154)
                config = cpu.reg_read(UC_ARM_REG_R1)
                pools = [
                    struct.unpack("<II", cpu.mem_read(config + 24 * i + 8, 8))
                    for i in range(5)
                ]
                # Read the format the firmware obtained from its embedded device tree.
                fmt = int.from_bytes(
                    cpu.mem_read(STACK - 0x200 - 0x24 + 0x20 - 0x108, 4), "little"
                )
                self.assertEqual(fmt, 0x41080000)
                cpu.reg_write(UC_ARM_REG_R0, fmt)
                cam.run(fmt_label, fmt_label + 0x308)
                label = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R2), 5))
                self.assertEqual(label, b"RAW8\0")
                print(version, "RAW8 photo pool requests (bytes, blocks)", pools)
                self.assertEqual(sum(n * s for s, n in pools), 72630016)
                self.assertEqual(pools[0], (4000 * 2672 + 0x5200, 2))

                # Compare the driver's sensor-side property with capture-side.
                def sensor_format(uc, address, size, user):
                    uc.reg_write(UC_ARM_REG_R1, 1)

                call = BASE + anchor + 0x50
                hook = cpu.hook_add(UC_HOOK_CODE, sensor_format, begin=call, end=call)
                cam.run(anchor - 0x48, anchor + 0x54)
                cpu.hook_del(hook)
                self.assertEqual(
                    int.from_bytes(cpu.mem_read(STACK - 0x30C, 4), "little"), fmt
                )

                # Simulate a RAW10 configuration return in RAM only. No change
                # to the firmware, device tree, or the sensor hardware.
                def raw10(uc, address, size, user):
                    uc.mem_write(
                        uc.reg_read(UC_ARM_REG_R2), struct.pack("<I", 0x410A0000)
                    )
                    uc.reg_write(UC_ARM_REG_PC, address + 4)

                call = BASE + anchor + 0x50
                cpu.hook_add(UC_HOOK_CODE, raw10, begin=call, end=call)
                cam.run(anchor - 0x48, anchor + 0x154)
                config = cpu.reg_read(UC_ARM_REG_R1)
                trial = [
                    struct.unpack("<II", cpu.mem_read(config + 24 * i + 8, 8))
                    for i in range(5)
                ]
                self.assertEqual(trial[0], (4000 * 2672 * 10 // 8 + 0x5200, 2))
                self.assertEqual(trial[1:], pools[1:])
                cpu.reg_write(UC_ARM_REG_R0, 0x410A0000)
                cam.run(fmt_label, fmt_label + 0xF8)
                self.assertEqual(
                    bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R2), 6)), b"RAW10\0"
                )
                print(version, "simulated RAW10 capture blocks", trial[0])

    def test_capture_handoff(self):
        # Anchor at the optional frame-size calculation in the still callback.
        anchors = {"V1.2.1D": 0x5BB508, "V1.2.4": 0x5BC048, "V1.2.5": 0x5BC6C0}
        for version, anchor in anchors.items():
            with self.subTest(version=version):
                cam = Camera(version)
                cpu = cam.cpu
                fp = STACK - 0x80
                option, descriptor, handles = (
                    STACK - 0x1000,
                    STACK - 0x2000,
                    STACK - 0x3000,
                )
                cam.put(fp - 0x47C, option)
                cam.put(fp - 0x478, descriptor)
                cam.put(fp - 0x46C, 0)
                cam.put(handles + 0x240, 11)  # Synthetic capture handle
                cam.put(handles + 0x260, 22)  # Synthetic processing handle
                cpu.reg_write(UC_ARM_REG_R6, handles)
                cam.put(option, 0)
                # Successful frame pull. Stop immediately before the processing call.
                cpu.reg_write(UC_ARM_REG_R0, 0)
                cam.run(anchor - 0x6D8, anchor - 0x644)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 22)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R1), descriptor)
                # Successful handoff. Observe release of the same descriptor.
                cpu.reg_write(UC_ARM_REG_R0, 0)
                cam.run(anchor - 0x640, anchor - 0x3CC)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 11)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R1), descriptor)
                # A separate processing path can pull again into the same descriptor
                # storage. The device call, not the descriptor address, sets frame identity.
                cam.put(handles + 0x25C, 33)
                cpu.reg_write(UC_ARM_REG_R3, 0)
                cpu.reg_write(UC_ARM_REG_R4, descriptor)
                cpu.reg_write(UC_ARM_REG_R7, 0x27C)
                cam.run(anchor + 0x1B0, anchor + 0x2C4)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 11)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R1), descriptor)
                cpu.reg_write(UC_ARM_REG_R0, 0)
                cam.run(anchor + 0x2C8, anchor + 0x200)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 33)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R1), descriptor)
                cpu.reg_write(UC_ARM_REG_R0, 0)
                cam.run(anchor + 0x204, anchor + 0x92C)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 11)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R1), descriptor)
                # Alternate path only. Synthetic bit depths, not observed sensor formats.
                cam.put(option, 1)
                for depth in (8, 10, 12, 16):
                    cam.put(fp - 0x260, depth << 16)
                    cam.put(fp - 0x25C, 4208)
                    cam.put(fp - 0x258, 2800)
                    cpu.reg_write(UC_ARM_REG_R0, 0)
                    cam.run(anchor - 0x6D8, anchor + 0x48)
                    stride = ((4208 * depth // 8) + 3) & ~3
                    self.assertEqual(cpu.reg_read(UC_ARM_REG_R2), stride * 2800)

    def test_sensor_dump_arguments(self):
        for version in BUILDS:
            with self.subTest(version=version):
                app = application(version)
                name = app.index(b"saveraw" + bytes(1))
                entry = app.index(struct.pack("<I", BASE + name))
                handler = struct.unpack_from("<I", app, entry + 4)[0] - BASE
                cam = Camera(version)
                # Enter after the clock read, stop at the filename formatter.
                fp = STACK - 0x80
                for stride in (5260, 5280, 8416):
                    cam.put(fp - 0x6C, stride)
                    cam.put(fp - 0x7C, 2800)
                    cam.put(fp - 0x5C, 0x3000000)
                    cam.cpu.reg_write(UC_ARM_REG_R5, fp - 0x150)
                    cam.run(handler + 0x22C, handler + 0x274)
                    fmt = cam.cpu.reg_read(UC_ARM_REG_R2)
                    self.assertIn(b"_raw_id", bytes(cam.cpu.mem_read(fmt, 46)))
                    # Skip formatting and stop before opening any file.
                    cam.run(handler + 0x278, handler + 0x28C)
                    self.assertEqual(cam.cpu.reg_read(UC_ARM_REG_R1), 0x3000000)
                    self.assertEqual(cam.cpu.reg_read(UC_ARM_REG_R2), stride * 2800)


class ProcessingTests(unittest.TestCase):
    """Software path from a captured Bayer frame to the image processor.

    V1.2.5 file offsets. The same code sits a fixed distance earlier in the older
    builds. Devices, caches and pixels are absent, so passing says the drivers
    accept and configure a format, not that the hardware produces a good picture.
    """

    DELTAS = (("V1.2.1D", 0x100), ("V1.2.4", 0xC0), ("V1.2.5", 0))
    WORK = 0x3000000
    PIPE_STILL = 0xFF  # ImageApp_Photo_Open's capture leg. Its preview uses 0xFE.

    def start(self, version, delta):
        cam = Camera(version)
        cam.cpu.mem_map(0x91D000, 0x53000, UC_PROT_READ | UC_PROT_WRITE)
        cam.cpu.mem_map(0x990000, 0x100000, UC_PROT_READ | UC_PROT_WRITE)
        cam.cpu.mem_map(self.WORK, 0x100000, UC_PROT_READ | UC_PROT_WRITE)
        cam.at = lambda offset: offset - delta
        return cam

    def word(self, cam, address):
        return int.from_bytes(cam.cpu.mem_read(address, 4), "little")

    def relative(self, cam, literal, add):
        """Address formed by a PC-relative literal and its add instruction."""
        literal = self.word(cam, BASE + cam.at(literal))
        return (literal + BASE + cam.at(add) + 8) & 0xFFFFFFFF

    def stub(self, cam, call, result=None):
        """Replace the function called at this site with an immediate return."""
        site = BASE + cam.at(call)
        branch = self.word(cam, site)
        self.assertEqual(branch >> 24, 0xEB)
        distance = (branch & 0xFFFFFF) - ((branch & 0x800000) << 1)
        target = site + 8 + 4 * distance

        def skip(uc, *_):
            if result is not None:
                uc.reg_write(UC_ARM_REG_R0, result)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        cam.cpu.hook_add(UC_HOOK_CODE, skip, begin=target, end=target)

    def call(self, cam, function, *args, ends=()):
        for reg, value in zip(
            (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2), args, strict=False
        ):
            cam.cpu.reg_write(reg, value)
        return cam.run(cam.at(function), *map(cam.at, ends))

    def develop(self, version, delta, depth, phase):
        cam = self.start(version, delta)
        cpu, at = cam.cpu, cam.at
        self.stub(cam, 0x205A7C, 0)  # Logger
        self.stub(cam, 0x11C7BC, 0)  # Interrupt lock
        self.stub(cam, 0x11C86C)  # and unlock
        self.stub(cam, 0x11C878, 0)  # Mark capture setting for loading
        self.stub(cam, 0x205DC0, 0)  # Exposure and image quality callback
        self.stub(cam, 0x2612EC)  # Virtual to physical address

        # Capture side: row stride, then the pixel format in the frame header.
        sie = self.WORK
        cam.put(self.relative(cam, 0x11C910, 0x11C7D4), sie)
        for field in (0x2C, 0x6CC):
            cam.put(sie + field, {8: 0, 10: 1, 12: 2}[depth])
        self.call(cam, 0x11C7A4, 0, 4000)
        stride = self.word(cam, sie + 0x7D8)
        cam.put(sie + 0x634, phase)
        cam.put(sie + 0x67C, 1)
        self.call(cam, 0x114C00, 3, sie, 0)
        fmt = self.word(cam, sie + 0x184)

        # Processing side: the still pipe selects a flow and its capabilities.
        port, limits, context = (self.WORK + i for i in (0x2000, 0x2100, 0x2400))
        cam.put(context + 0x130, self.PIPE_STILL)
        cpu.reg_write(UC_ARM_REG_SL, context)
        cam.run(at(0x2269E8), at(0x226A1C))
        flow = self.word(cam, STACK - 0x80 - 0x64)
        cam.put(port + 0x34, limits)
        cam.put(limits, limits + 0x100)
        cam.put(port + 0x58, context)
        self.call(cam, 0x228F14, port)
        gate = {}
        for name, value in (("bayer", fmt), ("rgb888", 0x23180888)):
            cam.put(limits + 0x114, value)
            self.call(cam, 0x229008, port)
            gate[name] = cpu.reg_read(UC_ARM_REG_R0)

        # Frame descriptor in, processing descriptor out.
        frame, info = self.WORK + 0x4000, self.WORK + 0x8000
        for field, value in (
            (0x0C, fmt),
            (0x10, 4000),
            (0x14, 2672),
            (0x48, stride),
            (0x58, 0x5000000),
        ):
            cam.put(frame + field, value)
        cpu.mem_write(info + 0x38, bytes([flow]))
        cpu.mem_write(info + 0x70, b"\1")  # Uncropped
        self.assertEqual(
            self.call(cam, 0x2059F8, info, frame, 0, ends=(0x205E28, 0x205FC8)),
            at(0x205FC8),
        )
        descriptor = bytes(cpu.mem_read(info, 0x2000))

        # First engine: job, driver limit check, then the register image.
        job, extra, dce = (self.WORK + i for i in (0x10000, 0x11000, 0x12000))
        cam.put(STACK - 0x80 - 0x54, job)
        cam.put(STACK - 0x80 - 0x50, extra)
        cpu.reg_write(UC_ARM_REG_R4, info + 0x50)
        cpu.reg_write(UC_ARM_REG_R5, info)
        cam.run(at(0x204330), at(0x204410))
        request, bank = self.WORK + 0x30000, self.WORK + 0x40000
        cam.put(request, job)
        cam.put(request + 4, self.WORK + 0x20000)
        table = self.relative(cam, 0x268728, 0x2686F8)
        shadow = self.word(cam, table + self.word(cam, BASE + at(0x26872C)))
        for i in range(3):
            cam.put(shadow + 4 * i, bank + 0x4000 * i)
        self.assertEqual(
            self.call(cam, 0x260F30, 0, request, ends=(0x261B44,)), at(0x261B44)
        )

        # Second engine: its mode, then its own limit check in that mode. Mode 2
        # reads from memory instead and is tried only as a control, with the frame's
        # format and with the Bayer start pixel removed.
        cpu.reg_write(UC_ARM_REG_R3, dce)
        cpu.reg_write(UC_ARM_REG_R4, info + 0x50)
        cpu.reg_write(UC_ARM_REG_R5, info)
        cam.run(at(0x2046A8), at(0x20471C))
        cam.put(request, dce)
        mode = cpu.mem_read(dce, 1)[0]
        accepts = {}
        bare = fmt & ~0x7FF
        for name, trial, value in (
            ("still", mode, fmt),
            ("memory", 2, fmt),
            ("memory bare", 2, bare),
        ):
            cpu.mem_write(dce, bytes([trial]))
            if name == "still":
                self.assertEqual(self.word(cam, dce + 4), fmt)
            cam.put(dce + 4, value)
            # A rejected format returns early instead of reaching the end check.
            rejected = RETURN - BASE + delta
            stop = self.call(cam, 0x28D34C, 0, 0, request, ends=(0x28D538, rejected))
            accepts[name] = stop == at(0x28D538)
        return {
            "stride": stride,
            "format": fmt,
            "flow": flow,
            "gate": gate,
            "descriptor": descriptor,
            "job": bytes(cpu.mem_read(job, 0xA0)),
            "registers": bytes(cpu.mem_read(bank, 0xC000)),
            "dce mode": mode,
            "dce": accepts,
        }

    def changes(self, old, new):
        return {
            i: (
                struct.unpack_from("<I", old, i)[0],
                struct.unpack_from("<I", new, i)[0],
            )
            for i in range(0, len(old), 4)
            if old[i : i + 4] != new[i : i + 4]
        }

    def test_raw10_still(self):
        passed = 0
        for version, delta in self.DELTAS:
            for phase in range(4):
                with self.subTest(version=version, phase=phase):
                    stock, trial = (
                        self.develop(version, delta, depth, phase) for depth in (8, 10)
                    )
                    old, new = stock["format"], trial["format"]
                    self.assertEqual(old >> 16, 0x4108)
                    self.assertEqual(new, old + 0x20000)
                    self.assertEqual((stock["stride"], trial["stride"]), (4000, 5000))
                    self.assertLessEqual(5000 * 2672, 4000 * 2672 * 10 // 8 + 0x5200)
                    for result in (stock, trial):
                        self.assertEqual(result["flow"], 9)
                        self.assertEqual(result["gate"]["bayer"], 0)
                        self.assertNotEqual(result["gate"]["rgb888"], 0)
                        self.assertEqual(result["dce mode"], 1)
                        self.assertTrue(result["dce"]["still"])
                        self.assertFalse(result["dce"]["memory"])
                        self.assertNotEqual(result["format"] & 0x7FF, 0)
                        # Always 12 bits after the first engine.
                        after = struct.unpack_from("<I", result["job"], 0x30)[0]
                        self.assertEqual(after, 0x410C0000 | old & 0x7FF)
                    # Control. The check can tell the depths apart, but only in a
                    # mode that also refuses stock frames as soon as they have a
                    # start pixel, so it is not on the path of a real capture.
                    self.assertTrue(stock["dce"]["memory bare"])
                    self.assertFalse(trial["dce"]["memory bare"])
                    # Nothing else handed downstream depends on the input depth.
                    self.assertEqual(
                        self.changes(stock["descriptor"], trial["descriptor"]),
                        {
                            0x50: (old, new),
                            0x60: (4000, 5000),
                            0x84: (4000, 5000),
                            0x9C: (old, new),
                        },
                    )
                    registers = self.changes(stock["registers"], trial["registers"])
                    self.assertEqual(set(registers), {0x04, 0x34})
                    self.assertEqual(registers[0x34], (4000, 5000))
                    before, after = registers[0x04]
                    self.assertEqual(before ^ after, 1 << 5)
                    self.assertEqual((before >> 5 & 3, after >> 5 & 3), (0, 1))
                    self.assertEqual((before >> 7 & 3, after >> 7 & 3), (2, 2))
                    passed += 1
        self.assertEqual(passed, 12)
        print("RAW10 still changes only input packing and row stride in all builds")

    def test_main_jpeg_handoff(self):
        # Application offsets move independently of the processor drivers.
        for version, delta in (("V1.2.1D", 0x11B8), ("V1.2.4", 0x678), ("V1.2.5", 0)):
            for width, height in ((4000, 2672), (1920, 1080)):
                with self.subTest(version=version, width=width):
                    cam = self.start(version, delta)
                    cpu, at = cam.cpu, cam.at
                    fp = STACK - 0x80
                    config, handles, table, params, quality = (
                        self.WORK + i * 0x10000 for i in range(5)
                    )
                    # Simulate a configured photo path and a successful YUV pull.
                    # The ISP and encoder are hardware, no pixels are synthesized.
                    frame = fp - 0x26C
                    output = struct.pack("<III", width, height, 0x520C0420)
                    cpu.mem_write(config + 0xC, output[:8])
                    cpu.mem_write(config + 0x50, output[8:])
                    cam.put(config + 0x84, 33)
                    cam.put(config + 0x1C, 90)
                    cam.put(handles + 0x258, 22)
                    cpu.reg_write(UC_ARM_REG_R6, config)
                    cpu.reg_write(UC_ARM_REG_R7, fp - 0x54)
                    cpu.reg_write(UC_ARM_REG_R8, handles)
                    cam.run(at(0x5BDC80), at(0x5BDCB0))
                    self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 22)
                    self.assertEqual(
                        cpu.mem_read(cpu.reg_read(UC_ARM_REG_R2), 12), output
                    )

                    cam.put(fp - 0x478, frame)
                    cam.put(fp - 0x46C, 0)
                    cpu.reg_write(UC_ARM_REG_R4, 0x27C)
                    cpu.reg_write(UC_ARM_REG_R5, 0)
                    cpu.reg_write(UC_ARM_REG_R6, handles)
                    cam.run(at(0x5BCE98), at(0x5BCEA8))
                    self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 22)
                    self.assertEqual(cpu.reg_read(UC_ARM_REG_R1), frame)
                    cam.put(frame, 0x4D524656)
                    cpu.mem_write(frame + 0xC, output[8:] + output[:8])
                    cam.put(frame + 0x58, self.WORK + 0x80000)
                    pulled = cpu.mem_read(frame, 0x90)
                    cpu.reg_write(UC_ARM_REG_SL, config)
                    cpu.reg_write(UC_ARM_REG_R8, table)
                    cam.put(fp - 0x4C8, self.WORK + 0x50000)
                    for literal, pointer in ((0x5BCBA8, params), (0x5BCBAC, quality)):
                        cam.put(table + self.word(cam, BASE + at(literal)), pointer)
                    for site in (0x5BD32C, 0x5BD344):
                        self.stub(cam, site, 0)
                    cpu.reg_write(UC_ARM_REG_R0, 0)
                    cam.run(at(0x5BCEAC), at(0x5BD33C))
                    self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 33)
                    self.assertEqual(
                        cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), 12), output
                    )
                    cam.run(at(0x5BD33C), at(0x5B59C0))
                    self.assertEqual(cpu.reg_read(UC_ARM_REG_R1), 4)
                    self.assertEqual(
                        cpu.mem_read(cpu.reg_read(UC_ARM_REG_R2), 12), output
                    )
                    # Resume the caller after the two encoder settings succeed.
                    cpu.reg_write(UC_ARM_REG_R0, 0)
                    cpu.reg_write(UC_ARM_REG_SL, config)
                    cam.run(at(0x5BD340), at(0x5BD35C))
                    self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 33)
                    self.assertEqual(cpu.reg_read(UC_ARM_REG_R1), frame)
                    self.assertEqual(cpu.mem_read(frame, 0x90), pulled)

    def test_companding_is_off(self):
        # A tone curve before RAW8 packing would have to be undone for RAW10.
        for version, delta in self.DELTAS:
            app = application(version)
            table = app.index(struct.pack("<II", 4208, 3120))
            modes = [
                struct.unpack_from("<Q", app, table - 0x1C + i)[0] for i in (0, 160)
            ]
            self.assertEqual(modes, [0x111, 0x111])
            for kind, expected in ((modes[0], 0), (modes[1], 0), (0x211, 1)):
                with self.subTest(version=version, kind=kind):
                    cam = self.start(version, delta)
                    cpu, at = cam.cpu, cam.at
                    fp = STACK - 0x80
                    result, state = self.WORK, self.WORK + 0x1000
                    cpu.mem_write(fp - 0xAC, struct.pack("<Q", kind))
                    cpu.reg_write(UC_ARM_REG_R7, result)
                    cam.run(at(0x343EF8), at(0x343EB0))
                    cam.put(state + 0x14, 1)
                    cam.put(state + 0x18, self.word(cam, result))
                    cam.put(state + 0x74C, 0xFFFFFFFF)
                    got = self.relative(cam, 0x32B0DC, 0x32A1BC)
                    cam.put(fp - 0x90, got)
                    cam.put(fp - 0xA4, 0)
                    # Its default is on. Only the sensor mode holds it back.
                    offset = self.word(cam, BASE + at(0x32B144))
                    cam.put(self.word(cam, got + offset), 1)
                    cpu.reg_write(UC_ARM_REG_SL, state)
                    cpu.reg_write(UC_ARM_REG_R8, state)
                    cam.run(at(0x32A4C8), at(0x32A528))
                    self.assertEqual(self.word(cam, state + 0x74C), expected)


class CaptureTests(unittest.TestCase):
    """Order of events inside the stock still callback, and where RAW can be kept.

    The whole callback runs for real. Everything it calls is replaced by an
    immediate success, so this shows ownership and order, not timing or pixels.
    V1.2.5 file offsets.
    """

    DELTAS = (("V1.2.1D", 0x11B8), ("V1.2.4", 0x678), ("V1.2.5", 0))
    BODY = (0x5BB8A8, 0x5BD930)
    CALLS = {
        0x5BBFE4: "raw pull",
        0x5BC984: "raw pull",
        0x5BC958: "raw pull",
        0x5BC2F4: "raw release",
        0x5BCFEC: "raw release",
        0x5BD0F8: "raw release",
        0x5BC07C: "develop thumbnail",
        0x5BC8C0: "develop screennail",
        0x5BCDF0: "develop main",
        0x5BCEA8: "yuv pull",
        0x5BD35C: "encode",
        0x5BD4C0: "yuv release",
        0x5BD38C: "map",
        0x5BD7A0: "jpeg queued",
        0x5BD81C: "capture stop",
    }

    def prepare(self, version, delta, screennail=True):
        """Memory and settings for one 4000 x 2672 still. Returns the pointer table."""
        cam = Camera(version)
        cpu = cam.cpu
        cpu.mem_map(0x91D000, 0x53000, UC_PROT_READ | UC_PROT_WRITE)
        cpu.mem_map(0x990000, 0x110000, UC_PROT_READ | UC_PROT_WRITE)

        def word(address):
            return int.from_bytes(cpu.mem_read(address, 4), "little")

        def literal(offset):
            return word(BASE + offset - delta)

        got = (literal(0x5BE140) + BASE + 0x5BD994 - delta + 8) & 0xFFFFFFFF
        config = word(got + literal(0x5BE148))
        handles = word(got + literal(0x5BE14C))
        for field, value in (
            (0x0C, 4000),
            (0x10, 2672),
            (0x30, not screennail),
            (0x4C, 1),  # Shots
            (0x50, 0x520C0420),
            (0x7C, 1),
            (0x88, 1),
        ):
            cam.put(config + field, value)
        cam.put(handles, 1)
        cam.put(word(got + literal(0x5BCC14)), 1)  # JPEG writer task exists
        access = cpu.reg_read(UC_ARM_REG_C1_C0_2)
        cpu.reg_write(UC_ARM_REG_C1_C0_2, access | 0xF << 20)
        cpu.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        return cam, got

    def shoot(self, version, delta, screennail=True, defer=None):
        cam, _ = self.prepare(version, delta, screennail)
        cpu = cam.cpu

        def word(address):
            return int.from_bytes(cpu.mem_read(address, 4), "little")

        def target(site):
            site += BASE - delta
            branch = word(site)
            self.assertEqual(branch >> 24, 0xEB)
            distance = (branch & 0xFFFFFF) - ((branch & 0x800000) << 1)
            return site + 8 + 4 * distance

        copy, fill = target(0x5BC05C), target(0x5BCE94)
        events, frames, kept = [], [], {}
        begin, end = (BASE + i - delta for i in self.BODY)
        registers = (UC_ARM_REG_R0, UC_ARM_REG_R1)

        def outside(uc, address, *_):
            # memcpy and memset are the only calls whose effect matters here.
            back = uc.reg_read(UC_ARM_REG_LR)
            r0, r1 = map(uc.reg_read, registers)
            r2 = uc.reg_read(UC_ARM_REG_R2)
            name = self.CALLS.get(back - BASE - 4 + delta)
            block, result = None, 0
            if address == copy:
                uc.mem_write(r0, bytes(uc.mem_read(r1, r2)))
                result = r0
            elif address == fill:
                uc.mem_write(r0, bytes([r1 & 255]) * r2)
                result = r0
            elif name in ("raw pull", "yuv pull"):
                block = 100 + len(frames) if name == "raw pull" else 900
                if name == "raw pull":
                    frames.append(block)
                cam.put(r1 + 0x88, block)
            elif name == "map":
                result = 0x9A0000
            elif name == "capture stop" and defer:
                # Proposed: the JPEG is queued, so save and release RAW here.
                where = {"saved": kept["copy"], "stale": kept["address"]}[defer]
                events.append(("raw save", word(where + 0x88)))
                events.append(("raw release", word(where + 0x88)))
            elif name and name not in ("jpeg queued", "capture stop"):
                block = word(r1 + 0x88)
            if name == "raw release" and back - BASE - 4 + delta == 0x5BD0F8 and defer:
                kept["address"] = r1
                kept["copy"] = STACK - 0x8000
                uc.mem_write(kept["copy"], bytes(uc.mem_read(r1, 0x90)))
            elif name and name != "map":
                events.append((name, block))
            uc.reg_write(UC_ARM_REG_R0, result)
            uc.reg_write(UC_ARM_REG_PC, back)

        cpu.hook_add(UC_HOOK_CODE, outside, begin=BASE, end=begin - 4)
        cpu.hook_add(UC_HOOK_CODE, outside, begin=end, end=0x90FFFF)
        cam.run(self.BODY[0] - delta)
        self.assertGreater(len(events), 5)
        return events

    def test_block_fallback(self):
        # With both RAW10 blocks taken, the allocator goes to the next larger pool.
        search = 0x1C0804
        cam = Camera("V1.2.5")
        nodes = [STACK - 0x4000 + 0x50 * i for i in range(3)]
        sizes = (461312, 13380992, 16032512)
        for node, size, after in zip(nodes, sizes, [*nodes[1:], 0], strict=True):
            cam.put(node, 0x50504D4E)
            cam.put(node + 0x1C, size)
            cam.put(node + 0x34, after)
        for free, expected in (((3, 2, 3), 1), ((3, 0, 3), 2), ((3, 0, 0), None)):
            for node, count in zip(nodes, free, strict=True):
                cam.cpu.mem_write(node + 0x21, bytes([count]))
            cam.cpu.reg_write(UC_ARM_REG_R0, nodes[0])
            cam.cpu.reg_write(UC_ARM_REG_R1, 13380992)
            cam.run(search)
            found = cam.cpu.reg_read(UC_ARM_REG_R0)
            self.assertEqual(found, 0 if expected is None else nodes[expected])

    def test_main_frame_is_the_last_pull(self):
        for version, delta in self.DELTAS:
            for screennail, main in ((True, 102), (False, 101)):
                with self.subTest(version=version, screennail=screennail):
                    events = self.shoot(version, delta, screennail)
                    expected = [
                        ("raw pull", 100),
                        ("develop thumbnail", 100),
                        ("raw release", 100),
                    ]
                    if screennail:
                        expected += [
                            ("raw pull", 101),
                            ("develop screennail", 101),
                            ("raw release", 101),
                        ]
                    expected += [
                        ("raw pull", main),
                        ("develop main", main),
                        ("raw release", main),
                        ("yuv pull", 900),
                        ("encode", 900),
                        ("yuv release", 900),
                        ("jpeg queued", None),
                    ]
                    self.assertEqual(
                        [e for e in events if e[0] != "capture stop"], expected
                    )

    def test_keeping_the_main_frame(self):
        for version, delta in self.DELTAS:
            with self.subTest(version=version):
                stock = self.shoot(version, delta)
                trial = self.shoot(version, delta, defer="saved")
                names = [name for name, _ in trial]
                self.assertLess(names.index("jpeg queued"), names.index("raw save"))
                self.assertEqual(trial[names.index("raw save")][1], 102)
                # Every pulled frame is released once, and nothing else moves.
                self.assertEqual(
                    [b for name, b in trial if name == "raw release"], [100, 101, 102]
                )
                skip = ("raw release", "raw save")
                self.assertEqual(
                    [e for e in trial if e[0] not in skip],
                    [e for e in stock if e[0] not in skip],
                )
                # Control. The descriptor is reused, so releasing it late without
                # a private copy would hand back a block that is not the RAW one.
                stale = self.shoot(version, delta, defer="stale")
                self.assertNotIn(("raw release", 102), stale)


class StockTests(unittest.TestCase):
    def test_wifi_startup(self):
        for version in BUILDS:
            with self.subTest(version=version):
                cam = Camera(version)
                for mode, path in [(0, "AP"), (1, "client"), (4, "AP"), (2, "skip")]:
                    cam.set_flag(138, mode)
                    self.assertEqual(cam.wifi_path(), path)
                    cam.set_flag(18, 37)  # Positive control for the settings copy.
                    cam.run(cam.normalize)
                    self.assertEqual(cam.flag(17), 37)
                    self.assertEqual(cam.flag(138), 0)
                    self.assertEqual(cam.wifi_path(), "AP")
                print(
                    version,
                    "mode 1 selects client before startup normalization, AP afterward",
                )

    def test_client_fields(self):
        for version in BUILDS:
            with self.subTest(version=version):
                cam = Camera(version)
                cam.set_flag(138, 1)
                # Synthetic presence bytes only. Stop before string formatting or event dispatch.
                for name, key in [(0, 0), (0, 1), (1, 0), (1, 1)]:
                    cam.cpu.reg_write(UC_ARM_REG_R5, cam.table)
                    cam.cpu.mem_write(cam.flags - 0xC4 + 0x58E, bytes([name]))
                    cam.cpu.mem_write(cam.flags - 0xC4 + 0x5CE, bytes([key]))
                    stop = cam.run(cam.decision, cam.decision + 48, cam.decision + 176)
                    self.assertEqual(
                        stop, cam.decision + 176 if name and key else cam.decision + 48
                    )

    def test_menu_and_iso(self):
        cam = Camera("V1.2.5")
        for index in range(9):
            cam.set_flag(5, index)
            self.assertEqual(
                cam.menu(False).split()[0],
                f"{2 - index / 2:+.1f}" if index != 4 else "0",
            )
        for index, label in enumerate(
            ["AUTO", "DIM", "WEAK", "MID", "STRONG", "BLAST", "NUKE"]
        ):
            cam.set_flag(229, index)
            self.assertEqual(cam.menu(True), label)
            self.assertEqual(cam.flag(5), 8)
            for exposure, auto in [(16665, 100), (16666, 350)]:
                cam.cpu.reg_write(UC_ARM_REG_R4, 0)
                cam.put(0x984A9C, exposure)
                # Stop before the logger or sensor write.
                cam.run(0xE1C64, 0xE1C98, 0xE1CB8, 0xE1C9C)
                self.assertEqual(
                    cam.cpu.reg_read(UC_ARM_REG_R6),
                    10 * [auto, 100, 150, 350, 600, 1200, 2400][index],
                )
        self.assertEqual(cam.menu(False), "-2.0 EV")
        self.assertEqual(cam.flag(229), 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
