# /// script
# requires-python = ">=3.11"
# dependencies = ["unicorn==2.1.4"]
# ///
"""Rehearse raw10_patch.c inside the stock capture code. No camera, no real card.

The still callback, the JPEG writer callback and every patched byte run for real, as
two tasks that take turns whenever one waits. The sensor, encoder, memory pool, event
flags and card are models, so timing here is only as good as the assumed card speed.
"""

import random
import struct
import unittest

import firmware_emulator as stock
import raw10_patch
from firmware_emulator import BASE, RETURN
from raw10_patch import addresses, loaded, target
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_PROT_ALL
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
    UC_ARM_REG_R5,
    UC_ARM_REG_SP,
)

ARGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
WIDTH, HEIGHT, STRIDE = 4000, 2672, 5000
SIZE = STRIDE * HEIGHT
PIXELS = random.Random(1).randbytes(SIZE)
PHYSICAL, VIRTUAL = 0x5000000, 0x20000000
CAPTURE_PATH = 0x20000001  # What the driver checks a release against
# Measured on the camera: a still pulls sensor frames 2, 5 and 6 at 30 fps, and frame 5
# is not developed yet when the JPEG picture is read, so the JPEG shows frame 2.
SENSOR_FRAMES, FRAME_TIME, DEVELOP_TIME = (2, 5, 6), 1 / 30, 0.05
STORE, TELL = BASE + 0x10, BASE + 0x20  # Stand-ins for two app callbacks
WRITER = (0x5BE2A4, 0x5BE3E4)
FLAG_ID, PENDING = 77, 0x10000
MODE, SWITCH, OFF = 0xE0, 0xA1, 0x4F574152  # Camera settings
TAPPED_TWICE = 0x110601FF
ROOM = 0x1800000  # Free space the shutter asks for with RAW on
JPEG = r"A:\DCIM\100MEDIA\DCIM12242026GOLD_0007.JPG"
RAW = r"A:\RAW\DCIM12242026GOLD_0007.RAW"
FILM = r"A:\DCIM\._FILM\DCIM12242026GOLD_0007.JPG"
ORIGINAL = r"A:\DCIM\Original_Film\DCIM12242026GOLD_%04d.JPG"
SPEED = 8_500_000  # Bytes per second
CARD = 1 << 30


class Rehearsal:
    """One camera, taking stills one at a time."""

    apps = {}

    def __init__(self, version, patched=True, **trouble):
        self.trouble, self.version = trouble, version
        _, self.delta = raw10_patch.SHIFTS[version]
        if version not in self.apps:
            app = stock.application(version)
            self.apps[version] = app, *raw10_patch.patch(app, version)
        original, app, self.changes, self.symbols = self.apps[version]
        self.cam, got = stock.CaptureTests().prepare(
            version, self.delta, not trouble.get("no screennail")
        )
        self.cpu = cpu = self.cam.cpu
        if patched:
            cpu.mem_write(BASE, app)
        found = addresses(original, version)
        self.at = {name: BASE + offset for name, offset in found.items()}
        self.names = {address: name for name, address in self.at.items()}

        def called(site):
            return BASE + target(original, site - self.delta)

        self.names |= {
            called(0x5BC05C): "copy",
            called(0x5BCE94): "fill",
            called(0x5BE354): "set status",
            called(0x5BE2FC): "next jpeg",
            STORE: "store jpeg",
            TELL: "tell",
        }
        for load, value in ((0x5BE3C0, STORE), (0x5BE35C, TELL)):
            slot = self.word(got + loaded(original, load - self.delta))
            self.cam.put(slot, value)
        for name in ("photo_running", "writer_running"):
            self.cam.put(self.at[name], 1)
        self.cam.put(self.at["writer_flag"], FLAG_ID)
        cpu.mem_map(VIRTUAL, (SIZE + 4095) & ~4095, UC_PROT_ALL)
        cpu.mem_write(VIRTUAL, PIXELS)

        begin, end = raw10_patch.HOST
        shift = raw10_patch.SHIFTS[version][0]
        self.real = [
            (BASE + lo - by, BASE + hi - by)
            for lo, hi, by in (
                (*stock.CaptureTests.BODY, self.delta),
                (*WRITER, self.delta),
                (begin, end, shift),
            )
        ]
        cpu.hook_add(UC_HOOK_CODE, self.step, begin=BASE, end=0x90FFFF)
        # The first pull loads the capture path from here: give it a real one.
        first = BASE + 0x5BBFE0 - self.delta
        cpu.hook_add(UC_HOOK_CODE, self.open_path, begin=first, end=first)
        self.files, self.free = {}, trouble.get("free", CARD)
        self.now, self.log, self.status, self.flags = 0, [], 0, 0
        self.held, self.block, self.tasks = set(), 100, {}
        self.handles, self.deepest = {}, 0
        self.settings = {SWITCH: trouble.get("switch", 0)}
        self.task = None

    def word(self, address):
        return int.from_bytes(self.cpu.mem_read(address, 4), "little")

    def text(self, address):
        return bytes(self.cpu.mem_read(address, 0x60)).split(b"\0")[0].decode()

    def note(self, *event):
        self.log.append((self.task, *event))

    def open_path(self, cpu, *_):
        self.cam.put(cpu.reg_read(UC_ARM_REG_R5) + 0x240, CAPTURE_PATH)

    def step(self, cpu, address, *_):
        for lo, hi in self.real:
            if lo <= address < hi:
                if lo == self.real[2][0]:
                    used = self.tops[self.task] - cpu.reg_read(UC_ARM_REG_SP)
                    self.deepest = max(self.deepest, used)
                return
        back = cpu.reg_read(UC_ARM_REG_LR)
        args = [cpu.reg_read(i) for i in ARGS]
        site = stock.CaptureTests.CALLS.get(back - BASE - 4 + self.delta)
        name = self.names.get(address)
        if name in (None, "map") and site and self.task == "capture":
            result = self.capture(site, args)
        elif name:
            result = getattr(self, name.replace(" ", "_"))(*args)
        else:
            result = 0
        result, wait = result if isinstance(result, tuple) else (result, 0)
        cpu.reg_write(UC_ARM_REG_R0, (result or 0) & 0xFFFFFFFF)
        if name == "card_free":
            cpu.reg_write(UC_ARM_REG_R1, result >> 32)
        cpu.reg_write(UC_ARM_REG_PC, back)
        if wait:
            self.wake = self.now + wait
            cpu.emu_stop()

    # Models of the stock functions, called by name.

    def capture(self, site, args):
        if site == "raw pull":
            return self.raw_pull(*args)
        if site.startswith("develop ") and site != "develop stop":
            block, taken = self.word(args[1] + 0x88), self.word(args[1] + 0x20)
            if block not in self.held:
                raise AssertionError(f"Developed block {block}, which is not held")
            took = self.trouble.get("develop seconds", DEVELOP_TIME)
            self.developed.append((self.now + took, taken))
        elif site == "yuv pull":
            # One finished picture waits here, the newest. Otherwise the next to finish.
            ready = [i for i in self.developed if i[0] <= self.now]
            done, taken = ready[-1] if ready else self.developed[0]
            self.cpu.mem_write(args[1] + 0x20, struct.pack("<I", taken))
            self.cpu.mem_write(args[1] + 0x88, struct.pack("<I", 900))
            self.note(site)
            failed = self.trouble.get("fails") == site
            return -1 if failed else 0, max(done - self.now, 0)
        elif site == "map":
            return 0x9A0000
        self.note(site)
        return -1 if self.trouble.get("fails") == site else 0

    def copy(self, to, source, size, _):
        self.cpu.mem_write(to, bytes(self.cpu.mem_read(source, size)))
        return to

    def fill(self, to, value, size, _):
        self.cpu.mem_write(to, bytes([value & 255]) * size)
        return to

    def raw_pull(self, path, out, wait, *_):
        assert (path, wait) == (CAPTURE_PATH, 0xFFFFFFFF)
        if len(self.held) == 2:
            raise AssertionError("Out of RAW10 blocks: this pull never returns")
        number = SENSOR_FRAMES[self.pulled]
        self.pulled, self.block = self.pulled + 1, self.block + 1
        self.held.add(self.block)
        frame = [0] * 36
        frame[0], frame[3] = 0x4D415246, 0x410A0000
        frame[4], frame[5], frame[18] = WIDTH, HEIGHT, STRIDE
        frame[6], frame[8] = number, 100_000 + number * 1000
        frame[22], frame[34] = PHYSICAL, self.block
        self.cpu.mem_write(out, struct.pack("<36I", *frame))
        self.note("raw pull")
        return 0, max(self.began + number * FRAME_TIME - self.now, 0)

    def raw_release(self, path, frame, *__):
        if path != CAPTURE_PATH:  # The driver refuses, and the block stays taken
            return -0x1E
        block = self.word(frame + 0x88)
        if self.word(frame) != 0x4D415246 or block not in self.held:
            raise AssertionError(f"Released block {block}, which is not held")
        self.held.remove(block)
        self.note("raw release", block)

    def develop_stop(self, *_):
        self.note("develop stop")

    def flag_set(self, flag, bits, *_):
        if flag == FLAG_ID:
            self.flags |= bits
        if bits == 8:
            self.note("jpeg queued")
            self.start("writer", WRITER[0])

    def flag_clear(self, flag, bits, *_):
        assert flag == FLAG_ID
        self.flags &= ~bits

    def flag_check(self, flag, bits, *_):
        assert flag == FLAG_ID
        return self.flags & bits

    def format(self, out, size, how, number):
        assert self.text(how) == "%04d.JPG"
        self.cpu.mem_write(out, (b"%04d.JPG" % number)[: size - 1] + b"\0")

    def setting(self, index, *_):
        return self.settings.get(index, 0)

    def delay_ms(self, ms, *_):
        return 0, ms / 1000

    def jpeg_status(self, *_):
        return self.status

    def set_status(self, value, *_):
        self.status = value

    def next_jpeg(self, out, *_):
        self.cpu.mem_write(out, struct.pack("<3I", 0x9A0000, 5_000_000, 0))

    def store_jpeg(self, _, size, *__):
        path = self.trouble.get("path", JPEG).encode()
        self.cpu.mem_write(self.at["jpeg_path"], path.ljust(0x4F, b"\0"))
        failed = self.trouble.get("jpeg fails", False)
        if not failed:
            self.files[JPEG] = b"jpeg"
            self.free -= size
        self.note("jpeg stored", not failed)
        return -1 if failed else 0, self.trouble.get("jpeg seconds", size / SPEED)

    def tell(self, event, *_):
        self.note("tell", event)

    def card_free(self, drive, what, *_):
        assert (drive, what) == (0x41, 2)
        return max(self.free, 0)

    def map(self, _, physical, size, *__):
        assert (physical, size) == (PHYSICAL, SIZE)
        return 0 if self.trouble.get("map fails") else VIRTUAL

    def unmap(self, address, size, *_):
        assert (address, size) == (VIRTUAL, SIZE) or address == 0x9A0000

    def flush(self, address, size, *_):
        assert (address, size) == (VIRTUAL, SIZE)

    def make_dir(self, path, *_):
        assert self.text(path) == r"A:\RAW"

    def file_open(self, path, flags, *_):
        path = self.text(path)
        if flags == 1:
            if path not in self.files:
                return 0
        else:
            assert flags == 0x22 and path not in self.files
            self.note("raw open", path)
            if self.trouble.get("open fails"):
                return 0
            self.files[path] = bytearray()
        handle = 0x500 + len(self.handles)
        self.handles[handle] = path
        return handle

    def file_write(self, handle, data, size, *_):
        self.writes += 1
        sink, want = self.files[self.handles[handle]], self.word(size)
        assert self.word(self.cpu.reg_read(UC_ARM_REG_SP)) == 0  # Fifth argument
        result = 0
        if self.writes == self.trouble.get("write fails"):
            result, want = -1, 0
        if self.writes == self.trouble.get("write short"):
            want //= 2
        want = min(want, max(self.free, 0))
        sink += self.cpu.mem_read(data, want)
        self.free -= want
        self.cam.put(size, want)
        return result, max(want, 1) / SPEED

    def file_close(self, handle, *_):
        path = self.handles.pop(handle)
        if isinstance(self.files[path], bytearray):
            self.note("raw closed")
            self.files[path] = bytes(self.files[path])
            return -1 if self.trouble.get("close fails") else 0

    def file_delete(self, path, *_):
        path = self.text(path)
        self.free += len(self.files.pop(path))
        self.note("raw deleted")

    # Two tasks, one processor.

    def start(self, task, function):
        self.tasks[task] = self.now, None, BASE + function - self.delta

    def shoot(self):
        cpu, self.log, self.writes = self.cpu, [], 0
        begun = self.began = self.now
        self.developed, self.pulled = [], 0
        self.tops = {"capture": stock.STACK - 0x200, "writer": stock.STACK - 0x8000}
        self.start("capture", stock.CaptureTests.BODY[0])
        close, self.ended = self.trouble.get("close at"), {}
        while self.tasks:
            task = min(self.tasks, key=lambda i: self.tasks[i][0])
            wake, context, entry = self.tasks.pop(task)
            if close is not None and wake >= begun + close:
                self.cam.put(self.at["photo_running"], 0)
            self.now, self.task, self.wake = max(self.now, wake), task, None
            if context:
                cpu.context_restore(context)
                entry = cpu.reg_read(UC_ARM_REG_PC)
            else:
                cpu.reg_write(UC_ARM_REG_SP, self.tops[task])
                cpu.reg_write(UC_ARM_REG_FP, 0x1234)
                cpu.reg_write(UC_ARM_REG_LR, RETURN)
            cpu.emu_start(entry, RETURN, count=400000)
            if self.wake is not None:
                self.tasks[task] = self.wake, cpu.context_save(), 0
                continue
            if cpu.reg_read(UC_ARM_REG_PC) != RETURN:
                raise AssertionError(f"{task} never finished")
            assert cpu.reg_read(UC_ARM_REG_SP) == self.tops[task]
            assert cpu.reg_read(UC_ARM_REG_FP) == 0x1234
            self.ended[task] = self.now - begun
        self.task = None
        return self.log


class PatchTests(unittest.TestCase):
    def each(self):
        for version in raw10_patch.SHIFTS:
            with self.subTest(version=version):
                yield version

    def jpeg_side(self, log):
        """What each stock task did, leaving out RAW ownership and RAW files."""
        ignore = ("raw pull", "raw release", "raw open", "raw closed", "raw deleted")
        return {
            task: [e[1:] for e in log if e[0] == task and e[1] not in ignore]
            for task in ("capture", "writer")
        }

    def check(self, version, raw, **trouble):
        """One still with this trouble must match the stock camera's JPEG side."""
        plain = Rehearsal(version, patched=False, **trouble)
        camera = Rehearsal(version, **trouble)
        self.assertEqual(self.jpeg_side(camera.shoot()), self.jpeg_side(plain.shoot()))
        self.assertEqual(camera.files.get(JPEG), plain.files.get(JPEG))
        self.assertLessEqual(camera.held, plain.held)  # Stock loses one if a push fails
        self.assertEqual(camera.handles, {})
        self.assertEqual(camera.flags & PENDING, 0)
        self.assertEqual([i for i in camera.files if i != JPEG], [RAW] if raw else [])
        return camera

    def test_only_the_intended_bytes_change(self):
        for version in self.each():
            Rehearsal(version)
            before, after, changes, _ = Rehearsal.apps[version]
            self.assertEqual(len(before), len(after))
            rest = bytearray(after)
            for at, size in changes.items():
                rest[at : at + size] = before[at : at + size]
            self.assertEqual(bytes(rest), before)
            sizes = [n for at, n in changes.items() if at != 0x26E]  # App checksum
            icon = [8, 12, 12] if version == raw10_patch.SWITCH else []
            words = [4] * (20 if icon else 16)
            self.assertEqual(sorted(sizes)[:-1], sorted(words + icon))
            drivers, _ = raw10_patch.SHIFTS[version]
            code = max(changes, key=changes.get)
            self.assertEqual(code, raw10_patch.HOST[0] - drivers)
            self.assertLessEqual(code + changes[code], raw10_patch.HOST[1] - drivers)
            print(version, changes[code], f"bytes, {len(words)} redirected words")

    def test_raw_is_saved_after_the_jpeg(self):
        for version in self.each():
            camera = self.check(version, True)
            saved = camera.files[RAW]
            self.assertEqual(saved[:SIZE], PIXELS)
            frame = struct.unpack("<36I", saved[SIZE : SIZE + 0x90])
            self.assertEqual(frame[34], 101)
            picture = struct.unpack("<36I", saved[SIZE + 0x90 :])
            self.assertEqual((frame[8], picture[8]), (102_000, 102_000))
            self.assertEqual(picture[34], 900)
            self.assertEqual(frame[3:6], (0x410A0000, WIDTH, HEIGHT))
            order = [e[1:] for e in camera.log]
            places = [
                order.index(event)
                for event in (
                    ("jpeg stored", True),
                    ("raw open", RAW),
                    ("raw closed",),
                    ("raw release", 101),
                )
            ]
            self.assertEqual(places, sorted(places))
            # 7 unlocks the buttons and 6 allows the next capture.
            for event in (6, 7):
                self.assertGreater(order.index(("tell", event)), places[-1])
            print(
                version,
                f"ready after {max(camera.ended.values()):.1f} s at 8.5 MB/s,",
                f"stack {camera.deepest:#x}",
            )
            # The capture task has 0x2000. The writer does its card work in 0x1000.
            self.assertLess(camera.deepest, 0x1000)

    def test_switched_off_is_stock(self):
        """Every task does the same things in the same order, RAW blocks included."""
        for version in [raw10_patch.SWITCH]:
            for trouble in (
                {},
                {"no screennail": True},
                {"fails": "encode"},
                {"fails": "develop screennail"},
                {"jpeg fails": True},
                {"close at": 0.3},
            ):
                with self.subTest(trouble=trouble):
                    plain = Rehearsal(version, patched=False, **trouble)
                    camera = Rehearsal(version, switch=OFF, **trouble)
                    # Stock itself loses a block when a frame fails, so stop at one.
                    for _ in range(1 if "fails" in trouble else 3):
                        self.assertEqual(camera.shoot(), plain.shoot())
                        self.assertEqual(camera.ended, plain.ended)
                    self.assertEqual(camera.held, plain.held)
                    self.assertEqual(camera.files, plain.files)
                    self.assertEqual(camera.flags & PENDING, 0)

    def test_switching_between_and_during_stills(self):
        for version in [raw10_patch.SWITCH]:
            camera = Rehearsal(version)
            for switch, raws in ((0, 1), (OFF, 1), (0, 2)):
                camera.settings[SWITCH] = switch
                camera.shoot()
                self.assertEqual(len(camera.files), 1 + raws)
                self.assertEqual((camera.held, camera.handles), (set(), {}))
            # The first look decides for the whole still.
            for first, later, raws in ((0, OFF, 3), (OFF, 0, 3)):
                looks = iter([first])
                camera.setting = lambda *_, i=looks, v=later: next(i, v)
                camera.shoot()
                self.assertEqual(len(camera.files), 1 + raws)
                self.assertEqual((camera.held, camera.handles), (set(), {}))

    def test_two_frame_still(self):
        """Without a screennail frame."""
        for version in self.each():
            saved = self.check(version, True, **{"no screennail": True}).files[RAW]
            self.assertEqual(struct.unpack_from("<I", saved, SIZE + 0x88)[0], 101)
            times = [struct.unpack_from("<I", saved, SIZE + i)[0] for i in (0x20, 0xB0)]
            self.assertEqual(times, [102_000, 102_000])

    def test_raw_matches_the_jpeg_at_any_developing_speed(self):
        """Stock can show a later frame if it develops faster than on this camera."""
        for version in self.each():
            for seconds in (0.0, 0.02, 0.05, 0.12, 0.3):
                with self.subTest(seconds=seconds):
                    camera = Rehearsal(version, **{"develop seconds": seconds})
                    camera.shoot()
                    self.assertEqual(camera.held, set())
                    saved = camera.files[RAW]
                    raw, jpeg = saved[SIZE : SIZE + 0x90], saved[SIZE + 0x90 :]
                    self.assertEqual(raw[0x20:0x28], jpeg[0x20:0x28])

    # One test per version, so they can run side by side.
    def test_failures_leave_the_jpeg_alone_in_v121d(self):
        self.failures("V1.2.1D")

    def test_failures_leave_the_jpeg_alone_in_v124(self):
        self.failures("V1.2.4")

    def test_failures_leave_the_jpeg_alone_in_v125(self):
        self.failures("V1.2.5")

    def failures(self, version):
        for name, trouble in {
            "card nearly full": {"free": 18_000_000},
            "map": {"map fails": True},
            "open": {"open fails": True},
            "first write": {"write fails": 1},
            "write": {"write fails": 9},
            "short write": {"write short": 20},
            "trailer": {"write fails": 27},
            "second trailer": {"write fails": 28},
            "close": {"close fails": True},
            "jpeg write": {"jpeg fails": True},
            "very slow jpeg": {"jpeg seconds": 9},
            "encode": {"fails": "encode"},
            "yuv": {"fails": "yuv pull"},
            "thumbnail": {"fails": "develop thumbnail"},
            "screennail": {"fails": "develop screennail"},
            "main": {"fails": "develop main"},
        }.items():
            with self.subTest(trouble=name):
                self.check(version, False, **trouble)

    def test_room_for_one_more_is_enough(self):
        """The least space the shutter accepts still fits the JPEG, RAW and film copy."""
        for version in self.each():
            camera = self.check(version, True, free=ROOM)
            self.assertGreater(camera.free, 4_000_000)

    def original(self, camera, name):
        """What stock code calls the lasting copy of this film photo."""
        cam = stock.Camera("V1.2.5")
        cpu, made = cam.cpu, []
        cpu.mem_map(0x91D000, 0x53000, UC_PROT_ALL)
        cpu.mem_map(0x990000, 0x110000, UC_PROT_ALL)
        cam.put(camera.at["originals"], camera.word(camera.at["originals"]))
        entry, path, short = (stock.STACK - at for at in (0x8000, 0x7F00, 0x7E00))
        cpu.mem_write(path, name.encode() + b"\0")
        cpu.mem_write(short, name.rsplit("\\")[-1].encode() + b"\0")
        cam.put(entry + 0x14, short)
        cam.put(entry + 0x18, path)
        copy, answers = 0x353C64, {0x4329F8: 1, 0x383574: 1, 0x3835F4: entry}
        answers |= {0x406EC4: 0x9A0000, copy: 0, 0x406F98: 0, 0x3837E8: 0}
        answers |= {0x908FC: 0, 0x313AC: 1}

        def model(uc, address, *_):
            if address - BASE == copy:
                request = uc.reg_read(UC_ARM_REG_R0)
                source, to = (camera_word(uc, request + at) for at in (0x10, 0x14))
                made.extend(
                    bytes(uc.mem_read(at, 0x40)).split(b"\0")[0].decode()
                    for at in (source, to)
                )
            uc.reg_write(UC_ARM_REG_R0, answers[address - BASE])
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def camera_word(uc, address):
            return int.from_bytes(uc.mem_read(address, 4), "little")

        for at in answers:
            cpu.hook_add(UC_HOOK_CODE, model, begin=BASE + at, end=BASE + at)
        cpu.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)  # Floating point on, for printf
        cpu.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        cam.run(0x41723C)
        self.assertEqual(made[0], name)
        return made[1]

    def test_film_raw_gets_the_number_of_the_original(self):
        for count in (0, 6, 9, 35, 99, 999, 9998):
            with self.subTest(count=count):
                camera = Rehearsal(raw10_patch.SWITCH, path=FILM)
                camera.cam.put(camera.at["originals"], count)
                camera.shoot()
                original = self.original(camera, FILM)
                self.assertEqual(original, ORIGINAL % (count + 1))
                name = original.split("\\")[-1].replace("JPG", "RAW")
                self.assertEqual(list(camera.files), [JPEG, "A:\\RAW\\" + name])

    def test_other_photos_keep_their_number(self):
        camera = Rehearsal(raw10_patch.SWITCH, path=JPEG)
        camera.cam.put(camera.at["originals"], 35)
        camera.shoot()
        self.assertEqual(list(camera.files), [JPEG, RAW])

    def test_two_rolls_in_a_day_never_share_a_name(self):
        """The roll starts from 1 again. The count goes on, as stock's own does."""
        camera, count = Rehearsal(raw10_patch.SWITCH), 35
        told = []

        def tell(event, *_):
            """Stock copies the photo and counts again before the next can be written."""
            nonlocal count
            camera.note("tell", event)
            if event == 7:
                told.append(self.original(camera, camera.trouble["path"]))
                count += 1
                camera.cam.put(camera.at["originals"], count)

        camera.tell = tell
        camera.cam.put(camera.at["originals"], count)
        for frame in (1, 2, 3, 1, 2, 3):
            camera.trouble["path"] = FILM.replace("0007", f"{frame:04d}")
            camera.shoot()
        self.assertEqual(told, [ORIGINAL % i for i in range(36, 42)])
        self.assertEqual(
            [i.split("\\")[-1][:-4] for i in camera.files if i != JPEG],
            [i.split("\\")[-1][:-4] for i in told],
        )

    def test_stock_counts_the_originals_right_after_the_copy(self):
        app = stock.application(raw10_patch.SWITCH)
        self.assertEqual(target(app, 0x41A150), 0x41723C)  # Copy
        self.assertEqual(target(app, 0x41A154), 0x41665C)  # Count

    def test_card_full_before_the_jpeg(self):
        for version in self.each():
            camera = self.check(version, False, free=1_000_000)
            self.assertNotIn(JPEG, camera.files)

    def test_a_roll_of_stills(self):
        for version in self.each():
            camera = Rehearsal(version)
            for _ in range(12):
                camera.shoot()
                self.assertEqual((camera.held, camera.handles), (set(), {}))
            # The same name every time: older RAW files are never replaced.
            raws = [i for i in camera.files if i != JPEG]
            self.assertEqual(raws, [RAW] + [RAW[:-1] + str(i) for i in range(1, 10)])

    def test_failed_still_then_a_good_one(self):
        for version in self.each():
            camera = Rehearsal(version, fails="encode")
            camera.shoot()
            camera.trouble = {}
            camera.shoot()
            self.assertEqual(camera.held, set())
            self.assertIn(RAW, camera.files)

    def test_leaving_photo_mode(self):
        # Stock waits 0.5 s for the capture task, then destroys it.
        for version in self.each():
            for close in (0.0, 0.3, 0.7, 1.2, 2.0):
                with self.subTest(close=close):
                    camera = Rehearsal(version, **{"close at": close})
                    camera.shoot()
                    self.assertLess(camera.ended["capture"], close + 0.25)
                    self.assertEqual(camera.held, set())
                    self.assertEqual(list(camera.files), [JPEG])

    def test_borrowed_stack_is_unused(self):
        # Stock clears this space on entry, then only a two-sensor camera uses it.
        for version in raw10_patch.SHIFTS:
            camera = Rehearsal(version, patched=False)
            frame = stock.STACK - 0x200 - 4
            slot = range(frame - 0x14C, frame - 0x2C)
            touched = []

            def use(cpu, address):
                """Note any use, and whether RAW would already be kept there."""
                late = any(e[1] == "develop thumbnail" for e in camera.log)
                touched.append((late, hex(address)))

            def watch(cpu, address, *_):
                if not any(lo <= address < hi for lo, hi in camera.real):
                    if any(cpu.reg_read(i) in slot for i in ARGS):
                        use(cpu, address)

            def wrote(cpu, access, address, *_):
                if address in slot:
                    use(cpu, cpu.reg_read(UC_ARM_REG_PC))

            camera.cpu.hook_add(UC_HOOK_CODE, watch, begin=BASE, end=0x90FFFF)
            camera.cpu.hook_add(UC_HOOK_MEM_WRITE, wrote)
            camera.shoot()
            self.assertTrue(touched)  # The clearing itself: the watch works
            self.assertFalse(any(late for late, _ in touched), touched)

    def test_format_and_debug_commands(self):
        for version in self.each():
            camera = Rehearsal(version)
            _, app, _, symbols = camera.apps[version]
            cpu, value = camera.cpu, stock.STACK - 0x4000
            for site in raw10_patch.FORMAT_CALLS[version]:
                self.assertEqual(target(app, site), symbols["raw10_format"])
            camera.tops = {None: stock.STACK}
            for given, expected in (
                (0x41080000, 0x410A0000),
                (0x410C0000, 0x410C0000),
            ):
                camera.sensor_get = lambda *_, given=given: camera.cam.put(value, given)
                cpu.reg_write(UC_ARM_REG_R2, value)
                camera.cam.run(symbols["raw10_format"])
                self.assertEqual(camera.word(value), expected)
            for entry in raw10_patch.COMMANDS:
                where = raw10_patch.word(app, entry - raw10_patch.SHIFTS[version][0])
                cpu.reg_write(UC_ARM_REG_R0, 5)
                camera.cam.run(where - BASE)
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 0)


class SwitchTests(unittest.TestCase):
    """The stock button reader, M handler and drawing code around the RAW switch."""

    M, WIFI = 0x43, 0x42  # Pins
    LIVE, MENU = 0x20, 2  # Photo screen states

    def camera(self, patched=True):
        version = raw10_patch.SWITCH
        self.apps = Rehearsal(version).apps[version]
        self.at = addresses(self.apps[0], version)
        cam, _ = stock.CaptureTests().prepare(version, 0)
        # The button reader and the drawing keep variables in the application's memory.
        cam.cpu.mem_protect(BASE, 0x900000, UC_PROT_ALL)
        cam.cpu.mem_write(BASE, self.apps[patched])
        return cam

    def read(self, pins, patched=True, state=LIVE, answers=()):
        """Hold these pins down, one set per read. Returns when each key event came,
        and the double taps."""
        cam = self.camera(patched)
        cpu, answers = cam.cpu, {"camera_mode": 2, **dict(answers)}
        cpu.mem_write(BASE + self.at["photo_state"], struct.pack("<H", state))
        report, screen_on, pin = 0x966C84, 0x42E9A4, 0x8F2E8
        cam.put(BASE + report, STORE)
        real = [(0x446998, 0x446C4C), (0x445790, 0x445B50), raw10_patch.HOST]
        names = {offset: name for name, offset in self.at.items()}
        keys, posted = [], []

        def outside(uc, address, *_):
            at = address - BASE
            if address != STORE and any(lo <= at < hi for lo, hi in real):
                return
            args, result = [uc.reg_read(i) for i in ARGS], 0
            if address == STORE:
                keys.append((self.now, args[1], args[2]))
            elif at == pin:
                result = args[0] in down
            elif at == screen_on:
                result = 1
            elif names.get(at) == "post_event":
                posted.append(tuple(args[:3]))
            else:
                result = answers.get(names.get(at), 0)
                result = result() if callable(result) else result
            uc.reg_write(UC_ARM_REG_R0, int(result))
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        cpu.hook_add(UC_HOOK_CODE, outside, begin=BASE, end=0x90FFFF)
        for self.now, down in enumerate(pins):
            cam.run(0x446998)
        return keys, posted

    def taps(self, *gaps, pin=M, press=5, start=5):
        """Presses of one button, with this many reads between them."""
        pins = [()] * start
        for gap in (*gaps, 60):
            pins += [(pin,)] * press + [()] * gap
        return pins

    def test_double_tap(self):
        for press, gap in ((2, 5), (3, 8), (5, 8), (5, 14), (10, 12), (4, 18)):
            with self.subTest(press=press, gap=gap):
                pins = self.taps(gap, press=press)
                keys, posted = self.read(pins)
                self.assertEqual(keys, [])
                self.assertEqual(
                    posted, [(raw10_patch.KEY_MODE_EVENT, 1, TAPPED_TWICE)]
                )
                stock_keys, _ = self.read(pins, False)
                self.assertEqual([k[1:] for k in stock_keys], [(1, 2), (0, 2)] * 2)
        _, posted = self.read(self.taps(8, 8))  # The third is a tap of its own
        self.assertEqual(len(posted), 1)
        _, posted = self.read(self.taps(8, 8, 8))
        self.assertEqual(len(posted), 2)

    def test_single_taps_come_half_a_second_later(self):
        for gaps in ((), (40,), (30, 50)):
            pins = self.taps(*gaps)
            keys, posted = self.read(pins)
            plain, _ = self.read(pins, False)
            self.assertEqual(posted, [])
            self.assertEqual(keys, [(when + 25, *key) for when, *key in plain])
            self.assertEqual(len(plain), 2 * len(gaps) + 2)

    def test_everything_else_is_as_quick_as_stock(self):
        some = self.taps(8, 8, 40)
        for name, pins, trouble in (
            ("exposure menu", some, {"state": self.MENU}),
            ("other modes", some, {"answers": {"camera_mode": 1}.items()}),
            ("special mode", some, {"answers": {"special_mode": 1}.items()}),
            ("saving", some, {"answers": {"buttons_locked": 1}.items()}),
            ("starting", some, {"answers": {"starting_up": 1}.items()}),
            ("Wi-Fi", some, {"answers": {"wifi_busy": 1}.items()}),
            ("hold M", self.taps(press=130), {}),
            ("Wi-Fi tap", self.taps(40, pin=self.WIFI), {}),
            ("Wi-Fi double", self.taps(8, pin=self.WIFI), {}),
            ("hold Wi-Fi", self.taps(press=130, pin=self.WIFI), {}),
            ("both", [()] * 5 + [(self.M, self.WIFI)] * 130 + [()] * 40, {}),
        ):
            with self.subTest(name):
                mine = self.read(pins, **trouble)
                self.assertEqual(mine, self.read(pins, False, **trouble))
                self.assertTrue(any(mine))

    def test_buttons_locking_while_a_tap_waits(self):
        """The buttons lock while a tap is held back: stock's handler then decides."""
        pins = self.taps(8)
        for change in range(8, 40, 4):
            with self.subTest(change=change):
                locks = {"buttons_locked": lambda change=change: self.now >= change}
                keys, posted = self.read(pins, answers=locks.items())
                taps = sum(kind == 1 for _, kind, _ in keys) + 2 * len(posted)
                self.assertIn(taps, (1, 2))
                self.assertLessEqual(len(posted), 1)

    def press(self, value, patched=True, off=0):
        """Give the photo screen's M event this value."""
        cam = self.camera(patched)
        cpu, calls = cam.cpu, []
        app = self.apps[patched]
        at = app.index(struct.pack("<I", raw10_patch.KEY_MODE_EVENT), 0x8F2EE0)
        handler = raw10_patch.word(app, at + 4) - BASE
        cam.set_flag(SWITCH, off)
        begin, get, change = raw10_patch.KEY_MODE, self.at["setting"], self.at["change_setting"]  # fmt: skip
        real = [(begin, begin + 0x150), (get, get + 0x34), (change, change + 0x34), raw10_patch.HOST]  # fmt: skip

        def outside(uc, address, *_):
            if any(lo <= address - BASE < hi for lo, hi in real):
                return
            calls.append((address - BASE, cam.flag(SWITCH)))
            uc.reg_write(UC_ARM_REG_R0, 0)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        cpu.hook_add(UC_HOOK_CODE, outside, begin=BASE, end=0x90FFFF)
        event = stock.STACK - 0x4000
        cam.put(event, value)
        cpu.reg_write(UC_ARM_REG_R1, 1)
        cpu.reg_write(UC_ARM_REG_R2, event)
        cam.run(handler)
        return calls, cam.flag(SWITCH), cam.flag(MODE), cpu.reg_read(UC_ARM_REG_R0)

    def test_switch_event(self):
        for off, then in ((0, OFF), (OFF, 0), (77, OFF)):
            calls, switch, mode, result = self.press(TAPPED_TWICE, off=off)
            order = [(self.at["save_settings"], then), (self.at["draw_screen"], then)]
            self.assertEqual((calls, switch, mode, result), (order, then, 0, 1))
        self.assertEqual(self.press(TAPPED_TWICE, False), ([], 0, 0, 1))
        for value in (0x11060101, 0x11060102, 0x11060103):
            self.assertEqual(self.press(value), self.press(value, False))
        self.assertEqual(self.press(0x11060101)[2], 1)

    def shutter(self, free, patched=True, off=0, card=1):
        """Ask the stock storage check. Returns its answer and the warnings opened."""
        cam = self.camera(patched)
        cpu, opened = cam.cpu, []
        cam.set_flag(SWITCH, off)
        status, writable, message, window = 0x405F8C, 0x353900, 0x908FC, 0x4E6178

        def model(uc, address, *_):
            args, result = [uc.reg_read(i) for i in ARGS], 0
            if address - BASE == status:
                result = card if args[0] == 0xB else 3  # Card present, readable
            elif address - BASE == window:
                opened.append(tuple(args[1:]))
            elif address - BASE == self.at["card_free"]:
                assert args[:2] == [0x41, 2]
                result = free & 0xFFFFFFFF
                uc.reg_write(UC_ARM_REG_R1, free >> 32)
            uc.reg_write(UC_ARM_REG_R0, result)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        for at in (status, writable, message, window, self.at["card_free"]):
            cpu.hook_add(UC_HOOK_CODE, model, begin=BASE + at, end=BASE + at)
        cam.run(0x43B638)
        return cpu.reg_read(UC_ARM_REG_R0), opened

    def test_card_full(self):
        """The camera's own warning, 3 seconds, and no photo."""
        fine, full, none = (0, []), (1, [(2, 0x10C, 3)]), (1, [(2, 0x1CC, 3)])
        self.assertEqual(self.shutter(ROOM), fine)
        self.assertEqual(self.shutter(ROOM - 1), full)
        self.assertEqual(self.shutter(0), full)
        self.assertEqual(self.shutter(7 << 30), fine)
        self.assertEqual(self.shutter((7 << 30) + 5), fine)
        for free in (0, 600_000, 2_000_000, ROOM - 1, ROOM, 1 << 33):
            plain = self.shutter(free, False)
            self.assertEqual(self.shutter(free, off=OFF), plain)
        self.assertEqual(self.shutter(ROOM - 1, off=OFF), fine)
        self.assertEqual(self.shutter(0, off=OFF), full)
        self.assertEqual(self.shutter(0, card=0), none)

    def draw(
        self,
        patched=True,
        page=0,
        name=b"SUNNY WARM",
        pins=(),
        flash_menu=False,
        **settings,
    ):
        """Rows of the screen as stock code would send it to the panel."""
        cam = self.camera(patched)
        cpu = cam.cpu
        cpu.mem_map(0xF0260000, 0x1000)  # Battery voltage
        cam.put(0xF0260030, 600)
        for key, value in {0xE1: 36, 5: 4, **settings}.items():
            cam.set_flag(int(key), value)
        cpu.mem_write(cam.flags - 0xC4 + 0x5F4, name + b"\0")
        panel, skip = 0x42E67C, {0xBB3F4, 0x908FC}  # The last two are messages
        rows = []

        def outside(uc, address, *_):
            if address - BASE == panel:
                where = uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 4)
                data = uc.mem_read(int.from_bytes(where, "little"), 1024)
                rows.extend(
                    "".join(
                        " #"[data[y // 8 * 128 + x] >> y % 8 & 1] for x in range(128)
                    )
                    for y in range(64)
                )
            elif address - BASE == 0x8F2E8:  # Is this pin on?
                uc.reg_write(UC_ARM_REG_R0, uc.reg_read(UC_ARM_REG_R0) in pins)
            elif address - BASE not in skip:
                return
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        if flash_menu:
            cpu.reg_write(UC_ARM_REG_R0, 1)
            cam.run(0x432A6C)  # As a double tap on Wi-Fi does
        hook = cpu.hook_add(UC_HOOK_CODE, outside, begin=BASE, end=0x90FFFF)
        cpu.reg_write(UC_ARM_REG_SP, stock.STACK - 0x200)
        cpu.reg_write(UC_ARM_REG_LR, RETURN)
        cpu.reg_write(UC_ARM_REG_R0, page)
        cpu.emu_start(BASE + self.at["draw_screen"], RETURN)
        cpu.hook_del(hook)
        self.assertEqual(len(rows), 64)
        return rows

    def test_screen(self):
        left, top = raw10_patch.PICTURE_AT
        icon = [i.replace(".", " ") for i in raw10_patch.PICTURE]
        for exposure in range(9):
            shown = {"5": exposure}
            plain, on = self.draw(False, **shown), self.draw(**shown)
            self.assertEqual(self.draw(**shown, **{str(SWITCH): OFF}), plain)
            # The panel hangs upside down, so the picture is turned back here.
            turned = [row[::-1] for row in reversed(on)]
            rows = turned[top : top + len(icon)]
            self.assertEqual([row[left : left + len(icon[0])] for row in rows], icon)
            changed = sum(
                a != b for one, two in zip(on, plain) for a, b in zip(one, two)
            )
            self.assertEqual(changed, "".join(icon).count("#"))

    def test_other_screens_are_unchanged(self):
        for page in range(1, 13):
            with self.subTest(page=page):
                self.assertEqual(self.draw(page=page), self.draw(False, page))


class SecondPressTests(unittest.TestCase):
    """The stock shutter key and capture start, V1.2.5, during a save."""

    KEY, KEY_END = 0x43AA84, 0x43AC40
    START, START_END = 0x417480, 0x417994
    LOCK_GETTERS = 0x43A008, 0x43A068
    READY_COUNT = 0x43B618  # The key is ignored until this passes 1

    def press(self, function, end, stop, locked=0, busy=0):
        """Every stock function called, up to and including stop."""
        cam = stock.Camera("V1.2.5")
        cpu = cam.cpu
        cpu.mem_map(0x91D000, 0x53000, UC_PROT_ALL)
        cpu.mem_map(0x990000, 0x110000, UC_PROT_ALL)
        cam.put(BASE + 0x9134C8, 1)  # Photo mode is open
        cam.put(BASE + 0x913150, busy)
        # Button lock, and "still starting up".
        for entry, value in ((0xFA8, locked), (0x291C, 0)):
            pointer = cpu.mem_read(BASE + 0x198C0 + entry, 4)
            cam.put(int.from_bytes(pointer, "little"), value)
        calls = []

        def outside(uc, address, *_):
            offset = address - BASE
            if (
                function <= offset < end
                or self.LOCK_GETTERS[0] <= offset < self.LOCK_GETTERS[1]
            ):
                return
            calls.append(offset)
            back = uc.reg_read(UC_ARM_REG_LR)
            uc.reg_write(UC_ARM_REG_R0, 2 if offset == self.READY_COUNT else 0)
            uc.reg_write(UC_ARM_REG_PC, RETURN if offset == stop else back)

        cpu.hook_add(UC_HOOK_CODE, outside, begin=BASE + 0x10000, end=0x90FFFF)
        cam.run(function)
        return calls

    def test_shutter_key_does_nothing_until_the_save_ends(self):
        key = self.KEY, self.KEY_END, self.START
        self.assertIn(self.START, self.press(*key))
        self.assertNotIn(self.START, self.press(*key, locked=1))

    def test_capture_start_refuses_while_busy(self):
        proceeds = 0x445E20  # First thing a permitted capture asks
        start = self.START, self.START_END, proceeds
        self.assertEqual(self.press(*start), [proceeds])
        self.assertEqual(self.press(*start, busy=1), [0x908FC])  # One message


if __name__ == "__main__":
    unittest.main(verbosity=2)
