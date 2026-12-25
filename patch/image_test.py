# /// script
# requires-python = ">=3.11"
# dependencies = ["unicorn==2.1.4"]
# ///
"""Check the patched firmware offline: the image, U-Boot's own unpacker, every layer."""

import json
import lzma
import struct
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import firmware_emulator as stock
import image as made
import manual_patch
import raw10_emulator
import raw10_patch
import screen_font
import screen_patch
from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2,
    UC_ARM_REG_FPEXC,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_SP,
)

STOCK, APP = made.official(), made.application("raw")


def build(*layers):
    return made.application(*layers)


UBOOT, UNPACK, ALLOC, FREE = 0x7140000, 0x717238C, 0x7172384, 0x717237C
OUT, IN, HEAP, STOP = 0x10000, 0x2000000, 0x9000000, 0xA000000


def unpack(image):
    """Run the LZMA code in this image's U-Boot on this image's application."""
    offset, size, _ = struct.unpack_from("<III", image, 164)
    block = image[offset : offset + size]
    length, packed = struct.unpack_from(">II", block, 8)
    at, count, _ = struct.unpack_from("<III", image, 152)
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    for base, room in ((0, 0x1000000), (IN, 0x400000), (0x7000000, 0x400000), (HEAP, 0x200000), (STOP, 0x1000)):  # fmt: skip
        cpu.mem_map(base, room)
    cpu.mem_write(UBOOT, image[at : at + count])
    cpu.mem_write(IN, block)
    cpu.mem_write(STOP, struct.pack("<I", length))
    heap = [HEAP]

    def alloc(cpu, *_):
        cpu.reg_write(UC_ARM_REG_R0, heap[0])
        heap[0] += (cpu.reg_read(UC_ARM_REG_R1) + 63) & ~63
        cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

    def free(cpu, *_):
        cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, alloc, begin=ALLOC, end=ALLOC)
    cpu.hook_add(UC_HOOK_CODE, free, begin=FREE, end=FREE)
    for register, value in ((UC_ARM_REG_R0, OUT), (UC_ARM_REG_R1, STOP), (UC_ARM_REG_R2, IN + 16), (UC_ARM_REG_R3, packed), (UC_ARM_REG_SP, 0x7100000), (UC_ARM_REG_LR, STOP + 0x800)):  # fmt: skip
        cpu.reg_write(register, value)
    cpu.emu_start(UNPACK, STOP + 0x800)
    done = struct.unpack("<I", cpu.mem_read(STOP, 4))[0]
    return cpu.reg_read(UC_ARM_REG_R0), done, bytes(cpu.mem_read(OUT, length))


class ImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = made.image(*made.LAYERS)

    def test_every_release_follows_these_rules(self):
        for path in made.KIT.glob("*.stock"):
            made.split(path.read_bytes())

    def test_uboot_unpacks_it(self):
        with ThreadPoolExecutor(2) as pool:
            for image, done in zip(
                (STOCK, self.image), pool.map(unpack, (STOCK, self.image))
            ):
                self.assertEqual(done, (0, len(APP), made.split(image)))
        self.assertEqual(made.split(self.image), made.application(*made.LAYERS))

    def test_the_page_has_this_patch(self):
        """And only bytes of our own, that give the released image."""
        release = made.release()
        self.assertIn(release, json.loads(made.RELEASES.read_text()))
        app = bytearray(original)
        for at, new in release["changes"].items():
            at, new = int(at, 16), bytes.fromhex(new)
            for i, byte in enumerate(new):
                self.assertNotEqual(app[at + i], byte)
            app[at : at + len(new)] = new
        image, _ = made.pack(STOCK, app)
        self.assertEqual((image, made.sha(image)), (self.image, release["patched"]))

    def test_other_files_are_refused(self):
        for path in made.KIT.glob("*.stock"):
            self.assertEqual(
                made.sha(path.read_bytes()) == made.OFFICIAL, path.stem == made.VERSION
            )

    def test_damage_is_noticed(self):
        image = bytearray(self.image)
        image[raw10_patch.word(self.image, 164) + 1000000] ^= 1
        with self.assertRaises((ValueError, lzma.LZMAError)):
            made.split(bytes(image))

    def test_real_cache_flush(self):
        """The stock flush runs from the patch's address and asks for the right range."""
        flush = raw10_patch.addresses(original, "V1.2.5")["flush"]
        cpu, base, asked = Uc(UC_ARCH_ARM, UC_MODE_ARM), raw10_patch.BASE, []
        cpu.mem_map(0, 0x1000000)
        cpu.mem_write(base, APP)
        cpu.mem_map(STOP, 0x1000)
        # The memory driver's handle is negative until boot opens it.
        handle = raw10_patch.word(APP, 0x198C0 + 0x28AC)
        cpu.mem_write(handle, struct.pack("<i", 3))

        def request(cpu, *_):
            where = cpu.reg_read(UC_ARM_REG_R2)
            asked.append(struct.unpack("<3I", cpu.mem_read(where, 12)))
            asked.append(cpu.reg_read(UC_ARM_REG_R1))
            cpu.reg_write(UC_ARM_REG_R0, 0)
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        cpu.hook_add(UC_HOOK_CODE, request, begin=base + 0x1C4900, end=base + 0x1C4900)
        for register, value in ((UC_ARM_REG_R0, 0x5000000), (UC_ARM_REG_R1, 13360000), (UC_ARM_REG_R2, 0xDEADBEEF), (UC_ARM_REG_R3, 0xDEADBEEF), (UC_ARM_REG_SP, 0xF00000), (UC_ARM_REG_LR, STOP)):  # fmt: skip
            cpu.reg_write(register, value)
        cpu.emu_start(base + flush, STOP, count=1000)
        self.assertEqual(cpu.reg_read(UC_ARM_REG_PC), STOP)
        self.assertEqual(asked, [(0x5000000, 13360000, 0), 0xC0105009])

    def test_same_uboot_and_device_trees(self):
        """Nothing ahead of the application but two sizes and a checksum."""
        head = struct.unpack_from("<I", STOCK, made.RTOS_ENTRY)[0]
        sizes = made.IMAGE_SIZE, made.RTOS_ENTRY + 4
        fields = {at + i for at in sizes for i in range(4)}
        fields |= {made.IMAGE_SUM, made.IMAGE_SUM + 1}
        changed = {i for i in range(head) if STOCK[i] != self.image[i]}
        self.assertLessEqual(changed, fields)


def show(app, **settings):
    """The screen the way a person sees it. The panel hangs upside down."""
    rehearsal = raw10_emulator.Rehearsal
    with mock.patch.dict(rehearsal.apps, {"V1.2.5": (original, app, *changed)}):
        rows = raw10_emulator.SwitchTests().draw(**settings)
    return [row[::-1] for row in reversed(rows)]


class FontTests(unittest.TestCase):
    """The font, drawn by the camera's own code."""

    def places(self, screen, rows):
        rows = [row.replace(".", " ") for row in rows]
        return {
            (x, y)
            for y in range(len(screen) - len(rows) + 1)
            for x in range(len(screen[0]) - len(rows[0]) + 1)
            if all(screen[y + i].startswith(row, x) for i, row in enumerate(rows))
        }

    def stock_shape(self, character):
        at, width, height = screen_font.pictures(original)[character]
        rows = [original[at + width * y :][:width] for y in range(height)]
        return ["".join(".#"[not dot] for dot in row) for row in rows][-10:]

    def test_every_character_is_where_stock_draws_it(self):
        shapes, every = screen_font.shapes(), screen_font.CHARACTERS
        for start in range(0, len(every), 9):
            name = every[start : start + 9]
            before = show(original, name=name.encode())
            after = show(build("font"), name=name.encode())
            for character in name:
                with self.subTest(character):
                    old = self.places(before, self.stock_shape(character))
                    new = self.places(after, shapes[character])
                    self.assertTrue(old)
                    self.assertLessEqual(old, new)

    def test_only_words_change(self):
        """Battery, USB, charging and PC CAM screens stay as they were."""
        for page in range(13):
            before, after, both, raw = (
                show(app, page=page)
                for app in (original, build("font"), build("font", "raw"), APP)
            )  # fmt: skip
            with self.subTest(page):
                self.assertEqual(before != after, page in (0, 12))
                self.assertEqual(raw != both, page in (0, 12))

    def test_together_is_each_alone(self):
        font, both = build("font"), build("font", "raw")
        dots = screen_font.patch(original)
        self.assertEqual(len(dots), 37)
        spots = {at + i for at, new in dots.items() for i in range(len(new))}
        seal = {made.APP_SUM, made.APP_SUM + 1}
        for i, stock_byte in enumerate(original):
            if i in seal:
                continue
            if i in spots:
                self.assertEqual((both[i], APP[i]), (font[i], stock_byte))
            elif both[i] != APP[i] or font[i] != stock_byte:
                self.fail(hex(i))


class ScreenTests(unittest.TestCase):
    """The tidier screen, drawn by the camera's own code."""

    FLASH_PIN = 0x2A
    EV = ["+2.0", "+1.5", "+1.0", "+0.5", "", "-0.5", "-1.0", "-1.5", "-2.0"]

    def build(self, *options):
        return build(*options)

    def choose(self, app):
        return app

    def shapes(self):
        return screen_patch.shapes()

    def says(self, iso, ev, _):
        """Left and right."""
        return "" if iso is None else screen_patch.LABELS[iso], self.EV[ev]

    def write(self, screen, words, left):
        """Small characters straight onto the rows. Returns where the next one goes."""
        for character in words:
            rows = self.shapes().get(character, [" "] * 8)
            for y, row in enumerate(rows, 10):
                screen[y][left : left + len(row)] = row.replace(".", " ")
            left += len(rows[0]) + 1
        return left

    def photo_screens(self, options, cases, off=0, chosen=()):
        """Each case is a flash setting, or None with the flash off, and an exposure."""
        app, raw = self.build(*options), {str(raw10_emulator.SWITCH): off}
        app = self.choose(app, *chosen)
        plain = show(original, **{"5": 4})
        base = [list(row) for row in plain]
        for y in range(9, 20):  # The battery, moved
            base[y][84:112] = " " * 8 + plain[y][84:104]
        if "raw" in options and not off:
            for y, row in enumerate(raw10_patch.PICTURE, 10):
                base[y][72 : 72 + len(row)] = row.replace(".", " ")
        for iso, ev in cases:
            left, words = self.says(iso, ev, chosen)
            expected = [row[:] for row in base]
            end = self.write(expected, left, 16)
            width = self.write([[" "] * 128 for _ in range(64)], words, 0)
            self.assertGreaterEqual(69 - width - end, 3 if words else 0)
            self.write(expected, words, 69 - width)
            pins = () if iso is None else (self.FLASH_PIN,)
            # With the flash off, a setting that must not show.
            flags = {"5": ev, str(0xE5): 6 if iso is None else iso, **raw}
            with self.subTest(iso=iso, ev=words, off=off):
                got = show(app, pins=pins, **flags)
                self.assertEqual(got, ["".join(row) for row in expected])

    def test_photo_screen_low_iso(self):
        cases = [(iso, ev) for iso in (0, 1, 2) for ev in range(9)]
        self.photo_screens(("raw", "screen"), cases)

    def test_photo_screen_high_iso(self):
        cases = [(iso, ev) for iso in (3, 4, 5, 6) for ev in range(9)]
        self.photo_screens(("raw", "screen"), cases)

    def test_photo_screen_flash_off(self):
        cases = [(None, ev) for ev in range(9)]
        self.photo_screens(("raw", "screen"), cases)
        self.photo_screens(("screen",), cases)

    def test_photo_screen_without_raw(self):
        cases = [(i % 7, i) for i in range(9)]
        self.photo_screens(("screen",), cases)
        self.photo_screens(("raw", "screen"), cases, raw10_emulator.OFF)

    def test_unknown_settings_draw_nothing(self):
        app = self.build("screen")
        plain = show(app, **{"5": 4})
        odd = {"5": 99, str(0xE5): 99}
        self.assertEqual(show(app, pins=(self.FLASH_PIN,), **odd), plain)

    def test_flash_menu(self):
        """The same as stock drawing those words as a film name, but on its own row."""
        app = self.build("font", "screen")
        shapes = screen_font.shapes()
        for iso, label in enumerate(screen_patch.LABELS):
            got = show(
                app,
                page=12,
                flash_menu=True,
                pins=(self.FLASH_PIN,),
                **{str(0xE5): iso},
            )
            left = (128 - 9 * len(label) + 2) // 2
            lit = 0
            for i, character in enumerate(label):
                for y, row in enumerate(shapes.get(character, ())):
                    lit += row.count("#")
                    # A space is one dot narrower than a letter.
                    at = left + 9 * i - (i > 3)
                    self.assertEqual(
                        got[28 + y][at : at + 8], row.replace(".", " "), label
                    )
            self.assertEqual("".join(got).count("#"), lit)
        for ev in range(9):
            for menu in (build("font"), app):
                screen = show(menu, page=12, **{"5": ev})
                self.assertEqual(screen, show(build("font"), page=12, **{"5": ev}))

    def test_other_screens_are_unchanged(self):
        app = self.build("screen")
        for page in range(1, 13):
            with self.subTest(page):
                self.assertEqual(show(app, page=page), show(original, page=page))

    def test_flash_switch_redraws(self):
        """Stock's own report goes first, then what stock sends for the battery."""
        app = self.build("screen")
        _, symbols = screen_patch.patch(original)
        cam = stock.Camera("V1.2.5")
        cpu, base = cam.cpu, raw10_patch.BASE
        cpu.mem_protect(base, 0x900000, UC_PROT_ALL)
        cpu.mem_write(base, app)
        self.assertEqual(
            raw10_patch.target(app, screen_patch.FLASH_SWITCH),
            symbols["flash_switch_hook"],
        )
        post = raw10_patch.target(original, screen_patch.FLASH_SWITCH)
        sent = []

        def posted(cpu, *_):
            sent.append([cpu.reg_read(UC_ARM_REG_R0 + i) for i in range(4)])
            for i in range(4):  # A call may change these
                cpu.reg_write(UC_ARM_REG_R0 + i, 0xDEADBEEF)
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        cpu.hook_add(UC_HOOK_CODE, posted, begin=base + post, end=base + post)
        report = [0x1106012E, 2, 0x11060101, 1]
        for i, value in enumerate(report):
            cpu.reg_write(UC_ARM_REG_R0 + i, value)
        cam.run(symbols["flash_switch_hook"])
        self.assertEqual(sent[0], report)
        self.assertEqual((len(sent), sent[1][:2]), (2, [0x80002000, 0]))
        # The photo screen handles that one by drawing itself.
        handler = original.index(struct.pack("<I", 0x80002000), 0x8F2EC8)
        self.assertLess(handler, 0x8F2F88)
        self.assertEqual(raw10_patch.word(original, handler + 4) - base, 0x4399BC)
        self.assertEqual(raw10_patch.target(original, 0x439A0C), 0x431834)

    def test_debug_commands_do_nothing(self):
        app = self.build("raw", "screen")
        cam = stock.Camera("V1.2.5")
        cam.cpu.mem_write(raw10_patch.BASE, app)
        for at in screen_patch.COMMANDS:
            cam.cpu.reg_write(UC_ARM_REG_R0, 5)
            cam.run(raw10_patch.word(app, at) - raw10_patch.BASE)
            self.assertEqual(cam.cpu.reg_read(UC_ARM_REG_R0), 0)


class ManualTests(ScreenTests):
    """The ISO and shutter time without the flash. Every screen test above runs again
    with both on AUTO."""

    BUTTONS = WIFI, M = 0x42, 0x43  # Pins
    ISOS = (0, 100, 200, 400, 800, 1600, 3200)
    TIMES = (0, 33333, 16666, 8000, 4000, 2000, 1000)

    def setUp(self):
        _, self.symbols = manual_patch.patch(original)
        self.chosen = raw10_patch.screen(original)[0] - 0x30 + manual_patch.CHOSEN

    def build(self, *options):
        return build(*options, "manual")

    def choose(self, app, iso=0, time=0, showing=0):
        self.assertFalse(any(app[self.chosen :][:12]))  # AUTO at every start
        new = struct.pack("<3I", iso, time, showing)
        return app[: self.chosen] + new + app[self.chosen + len(new) :]

    def shapes(self):
        return {**screen_patch.shapes(), **manual_patch.SMALL}

    def says(self, iso, ev, chosen):
        left, right = super().says(iso, ev, chosen)
        if iso is None and chosen:
            isos, times = manual_patch.ISOS, manual_patch.TIMES
            if all(chosen):  # Then the exposure setting changes nothing
                return isos[chosen[0]].removeprefix("ISO "), times[chosen[1]]
            left = isos[chosen[0]] if chosen[0] else times[chosen[1]]
        return left, right

    def test_photo_screen_one_chosen(self):
        for value in range(1, 7):
            for chosen in ((value, 0), (0, value)):
                cases = [(None, ev) for ev in (0, 4, 7)]
                self.photo_screens(("raw", "screen"), cases, chosen=chosen)
        # The flash has its own.
        cases = [(i, i) for i in range(7)]
        self.photo_screens(("raw", "screen"), cases, chosen=(5, 0))

    def both_chosen(self, isos):
        for iso in isos:
            for time in range(1, 7):
                cases = [(None, 4 + time % 2)]
                self.photo_screens(("raw", "screen"), cases, chosen=(iso, time))

    def test_photo_screen_both_chosen_low(self):
        self.both_chosen((1, 2))

    def test_photo_screen_both_chosen_middle(self):
        self.both_chosen((3, 4))

    def test_photo_screen_both_chosen_high(self):
        self.both_chosen((5, 6))

    def test_photo_screen_both_chosen_with_flash(self):
        cases = [(i, i) for i in range(7)]
        self.photo_screens(("raw", "screen"), cases, chosen=(5, 5))

    def test_menu_screens(self):
        """The same as the flash menu drawing those words."""
        app, shapes = self.build("font", "screen"), screen_font.shapes()
        choices = [((i, 3, 0), label) for i, label in enumerate(manual_patch.ISOS)]
        choices += [((3, i, 1), label) for i, label in enumerate(manual_patch.TIMES)]
        slashes = {}
        for chosen, label in choices:
            app_ = self.choose(app, *chosen)
            got = show(app_, page=12, flash_menu=True, **{str(0xE5): 3})
            self.assertLessEqual(set(label) - set(" /"), set(shapes))
            space = label.find(" ") if " " in label else len(label)
            left, lit = (128 - 9 * len(label) + 1 + (" " in label)) // 2, 0
            for i, character in enumerate(label):
                for y, row in enumerate(shapes.get(character, ())):
                    lit += row.count("#")
                    at = left + 9 * i - (i > space)
                    self.assertEqual(
                        got[28 + y][at : at + 8], row.replace(".", " "), label
                    )
            slashes.setdefault("/" in label, set()).add("".join(got).count("#") - lit)
        self.assertEqual(slashes[False], {0})
        self.assertEqual(len(slashes[True]), 1)  # Stock's own, the same in each
        self.assertGreater(min(slashes[True]), 5)

    def camera(self, app=None):
        """The camera, whether its flash is on, and the exposure settings it was sent."""
        cam = stock.Camera("V1.2.5")
        cpu, base = cam.cpu, raw10_patch.BASE
        cpu.mem_protect(base, 0x900000, UC_PROT_ALL)
        cpu.mem_write(base, app or self.build("raw", "font", "screen"))
        flash, sent, cam.down = [False], [], ()

        def model(cpu, address, *_):
            args = [cpu.reg_read(UC_ARM_REG_R0 + i) for i in range(4)]
            result = 0
            if address - base == 0x8F2E8:
                self.assertIn(args[0], (self.FLASH_PIN, *self.BUTTONS))
                button = args[0] in self.BUTTONS
                result = int(args[0] in cam.down if button else flash[0])
            elif address - base == 0x4C2B30:
                sent.append((args[0], *struct.unpack("<2I", cpu.mem_read(args[1], 8))))
            else:
                sent.append(tuple(args[:2]))
            for i in range(1, 4):  # A call may change these
                cpu.reg_write(UC_ARM_REG_R0 + i, 0xDEADBEEF)
            if address - base in names:
                sent[-1] = names[address - base]
            cpu.reg_write(UC_ARM_REG_R0, result)
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        # The pin, the exposure settings, events, and drawing and closing the menu.
        names = {0x4416B0: "drawn", 0x4E5E80: "closed"}
        cpu.mem_write(base + 0xBB778, struct.pack("<I", 0xE12FFF1E))  # Messages
        for at in (0x8F2E8, 0x4C2B30, 0x4E44A8, *names):
            cpu.hook_add(UC_HOOK_CODE, model, begin=base + at, end=base + at)
        return cam, flash, sent

    AGAIN = (0xF, 0, 0)  # What stock sends when the photo screen comes back

    def menu(self, app=None):
        """Stock's own handling of a double tap on Wi-Fi, M, Wi-Fi and holding Wi-Fi."""
        app = app or self.build("raw", "font", "screen")
        cam, flash, sent = self.camera(app)
        at = original.index(struct.pack("<I", 0x11060122), 0x8FB6D4)
        self.assertLess(at, 0x8FB710)
        hold = raw10_patch.word(app, at + 4) - raw10_patch.BASE

        def press(button):
            sent.clear()
            if button == "hold":
                event = stock.STACK - 0x4000
                cam.put(event, 0x11060101)
                cam.cpu.reg_write(UC_ARM_REG_R1, 1)
                cam.cpu.reg_write(UC_ARM_REG_R2, event)
                cam.run(hold)
                self.assertEqual(cam.cpu.reg_read(UC_ARM_REG_R0), 1)
            else:
                cam.run(*{"M": (0x44241C, 0x442398), "Wi-Fi": (0x442188, 0x442104), "open": (0x43A8AC, 0x43A8B4), "exposure": (0x43A74C, 0x43A754)}[button])  # fmt: skip
            where = cam.cpu.mem_read(raw10_patch.BASE + self.chosen, 12)
            return (*struct.unpack("<3I", where), cam.flag(0xE5), list(sent))

        cam.set_flag(0xE5, 2)
        return press, flash

    def test_choosing(self):
        press, flash = self.menu()
        again = [self.AGAIN]
        self.assertEqual(press("open"), (0, 0, 0, 2, []))
        for button, order in (("M", [1, 2, 3, 4, 5, 6, 0, 1]), ("Wi-Fi", [0, 6, 5, 4])):
            for then in order:
                self.assertEqual(press(button), (then, 0, 0, 2, again))
        self.assertEqual(press("hold"), (4, 0, 1, 2, ["drawn"]))
        for button, order in (("Wi-Fi", [6, 5]), ("M", [6, 0, 1, 2, 3])):
            for then in order:
                self.assertEqual(press(button), (4, then, 1, 2, again))
        self.assertEqual(press("hold"), (4, 3, 1, 2, ["closed"]))
        self.assertEqual(press("open"), (4, 3, 0, 2, []))  # On the ISO again
        flash[0] = True  # The flash's own setting, and nothing else
        for button, order in (("M", [3, 4, 5, 6, 0, 1]), ("Wi-Fi", [0, 6, 5])):
            for then in order:
                self.assertEqual(press(button), (4, 3, 0, then, []))
        self.assertEqual(press("hold"), (4, 3, 0, 5, ["closed"]))

    def test_holding_in_the_exposure_menu(self):
        press, flash = self.menu()
        for flash[0] in (False, True):
            press("open")
            press("exposure")
            self.assertEqual(press("hold"), (0, 0, 0, 2, ["closed"]))
        press, _ = self.menu(original)
        press("open")
        self.assertEqual(press("hold")[-1], ["closed"])

    def hold(self, before, reads, page="open", app=None, on=False):
        """Hold Wi-Fi in the menu, with stock's own button reader and menu timer running
        together. What the screen did, and when: the reads since the menu opened."""
        app = app or self.build("raw", "font", "screen")
        cam, flash, sent = self.camera(app)
        cpu, base = cam.cpu, raw10_patch.BASE
        flash[0], done = on, []
        report, back = 0x966C84, 0x2F00000  # Where key events go
        cpu.mem_map(back, 0x1000)
        cam.put(base + report, back)
        real = [(0x446998, 0x446C4C), (0x445790, 0x445B50), raw10_patch.HOST]
        reading, taps, keys = [False], [], []

        def outside(cpu, address, *_):
            at = address - base
            if address != back:
                known = reading[0] or at == 0x4EC470  # What any window does last
                if not known or any(lo <= at < hi for lo, hi in real):
                    return
            args, result = [cpu.reg_read(UC_ARM_REG_R0 + i) for i in range(3)], 0
            if address == back:
                keys.append(args[1:])
            elif at == 0x8F2E8:
                return  # The pins, in camera()
            elif at == 0x42E9A4:  # The screen is on
                result = 1
            cpu.reg_write(UC_ARM_REG_R0, result)
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        cpu.hook_add(UC_HOOK_CODE, outside, begin=base, end=base + 0x8FFFFF)
        cpu.hook_add(UC_HOOK_CODE, outside, begin=back, end=back)
        event = stock.STACK - 0x4000

        def tell(handler, what):
            sent.clear()
            cam.put(event, what)
            for i, value in enumerate((0, 1, event)):
                cpu.reg_write(UC_ARM_REG_R0 + i, value)
            cam.run(handler)
            return list(sent)

        cam.run(0x43A8AC, 0x43A8B4)
        if page == "exposure":
            cam.run(0x43A74C, 0x43A754)
        cam.run(0x442050)  # What opening does to the count
        for now in range(before + reads + 40):
            cam.down = (self.WIFI,) if before <= now < before + reads else ()
            keys.clear()
            reading[0] = True
            cam.run(0x446998)
            reading[0] = False
            for kind, key in keys:
                if kind == 1 and key == 0x4000:
                    where = original.index(struct.pack("<I", 0x11060122), 0x8FB6D4)
                    handler = raw10_patch.word(app, where + 4) - base
                    happened = tell(handler, 0x11060101)
                    done.append((now, "hold", *happened))
                elif kind == 1:
                    taps.append(now)
                elif kind == 2 and key == 0x4000:  # Still held: nothing listens
                    self.assertNotIn(struct.pack("<3I", key, kind, 0x11060122), app)
            if now % 25 == 24 and "closed" in tell(0x441FA8, 0x80001005):
                done.append((now, "gave up"))
            if done and done[-1][-1] in ("closed", "gave up"):
                break
        return done, taps

    def test_the_menu_waits_for_a_hold(self):
        old, _ = self.hold(30, 130, app=original)
        self.assertEqual([i[1:] for i in old], [("gave up",)])  # Stock closes first
        for before in (0, 1, 7, 24, 25, 60, 99, 110, 122):
            with self.subTest(before=before):
                done, taps = self.hold(before, 130)
                self.assertEqual(taps, [])
                self.assertEqual([i[1:] for i in done], [("hold", "drawn")])
                self.assertIn(done[0][0] - before, range(24, 53))
        for reads in (3, 10, 20):  # Taps are still taps
            for before in (5, 20, 90):
                done, taps = self.hold(before, reads)
                self.assertEqual([i for i in done if i[1] == "hold"], [])
                self.assertEqual(len(taps), 1)
        self.assertEqual(self.hold(200, 5)[0], [(124, "gave up")])
        # However long, it is one hold, and stock's table has one for the press itself.
        self.assertEqual(len(self.hold(30, 300)[0]), 1)
        self.assertIn(struct.pack("<3I", 0x4000, 1, 0x11060122), original)

    def test_other_menus_close_as_in_stock(self):
        for page, on in (("exposure", False), ("exposure", True), ("open", True)):
            for before in (5, 40):
                got = self.hold(before, 130, page, on=on)
                self.assertEqual(got, self.hold(before, 130, page, original, on))

    def test_flash_switch_redraws(self):
        """And the exposure is worked out again for the new kind of shot."""
        app = self.build("screen")
        cam, _, sent = self.camera(app)
        for i, value in enumerate((0x1106012E, 2, 0x11060101, 1)):
            cam.cpu.reg_write(UC_ARM_REG_R0 + i, value)
        cam.run(raw10_patch.target(app, screen_patch.FLASH_SWITCH))
        self.assertEqual(sent, [(0x1106012E, 2), self.AGAIN, (0x80002000, 0)])

    def expose(self, needed, chosen=(0, 0), on=False, patched=True):
        """The shutter times and ISOs for the live picture and the photo, from the call in
        the automatic exposure onwards. Stock's own step runs with its photo limits."""
        app = self.choose(self.build("raw", "font", "screen"), *chosen)
        cam, flash, sent = self.camera(app if patched else original)
        flash[0], cpu = on, cam.cpu
        state, base = 0x3000000, raw10_patch.BASE
        cpu.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)  # Floating point on
        cpu.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        cpu.mem_map(state, 0x10000)
        cpu.mem_map(0x990000, 0x90000)  # More of the application's variables

        def words(at, *values):
            cpu.mem_write(state + at, struct.pack(f"<{len(values)}I", *values))

        # The camera's own photo limits as (microseconds, ISO), and one for the live one.
        photo = [(60, 100), (8333, 100), (8333, 400), (8333, 800), (16666, 800), (16666, 6400)]  # fmt: skip
        live = [(80, 100), (30000, 100), (30000, 6400)]
        for at, curve in ((0x148, live), (0x508, photo)):
            for i, (time, iso) in enumerate(curve):
                words(at + 8 * i, time * iso, 0)
                words(at + 0x140 + 4 * i, time)
                words(at + 0x1E0 + 4 * i, iso)
            words(at + 8 * len(curve), 0xFFFFFFFF, 0xFFFFFFFF)
        words(0x124, 0, 1, 1, 0)
        words(0x134, 0, 1, 1, 0)

        def skip(cpu, *_):
            """Past the metering, to where stock turns what the scene needs into both."""
            args = [cpu.reg_read(UC_ARM_REG_R0 + i) for i in range(3)]
            self.assertEqual(args, [state, state + 0x124, state + 0x134])
            cpu.reg_write(UC_ARM_REG_PC, base + 0x2C9FBC)

        cpu.hook_add(UC_HOOK_CODE, skip, begin=base + 0x2C9E80, end=base + 0x2C9E80)
        words(0xDD0, needed & 0xFFFFFFFF, needed >> 32)
        cpu.reg_write(UC_ARM_REG_R0, state)
        cpu.reg_write(UC_ARM_REG_R1, state + 0x124)
        cpu.reg_write(UC_ARM_REG_R2, state + 0x134)
        kept = [4, 5, 6, 7, 8, 9, 10]
        for i in kept:
            cpu.reg_write(UC_ARM_REG_R0 + i, 0x1000 + i)
        cam.run(manual_patch.EXPOSURE, manual_patch.EXPOSURE + 4)
        for i in kept:
            self.assertEqual(cpu.reg_read(UC_ARM_REG_R0 + i), 0x1000 + i)
        self.assertEqual(sent, [])
        read = [struct.unpack("<4I", cpu.mem_read(state + at, 16)) for at in (0x124, 0x134)]  # fmt: skip
        return [i[1:3] for i in read]

    NEEDS = (6000, 100_000, 184 * 16666, 615 * 16666, 6400 * 16666, 1 << 33)

    def test_one_chosen(self):
        """What was chosen, always, and the other to suit the scene."""
        for need in self.NEEDS:
            live, photo = self.expose(need, patched=False)
            for on in (False, True):
                self.assertEqual(self.expose(need, on=on), [live, photo])
            for value in range(1, 7):
                iso, time = self.ISOS[value], self.TIMES[value]
                with self.subTest(need=need, iso=iso, time=time):
                    suits = min(max(need // iso, 60), 16666)
                    self.assertEqual(
                        self.expose(need, (value, 0)), [live, (suits, iso)]
                    )
                    suits = min(max(min(need, 0xFFFFFFFF) // time, 100), 6400)
                    self.assertEqual(
                        self.expose(need, (0, value)), [live, (time, suits)]
                    )

    def test_both_chosen(self):
        for need in self.NEEDS[1::2]:
            live, photo = self.expose(need, patched=False)
            for iso in range(1, 7):
                for time in (1, 3, 6):
                    want = self.TIMES[time], self.ISOS[iso]
                    self.assertEqual(self.expose(need, (iso, time)), [live, want])
            self.assertEqual(self.expose(need, (4, 4), True), [live, photo])
            self.assertEqual(self.expose(need, (0, 4), True), [live, photo])

    def test_debug_commands_do_nothing(self):
        super().test_debug_commands_do_nothing()
        app = self.build("screen")
        cam, _, sent = self.camera(app)
        for at in manual_patch.COMMANDS:
            cam.cpu.reg_write(UC_ARM_REG_R0, 5)
            cam.run(raw10_patch.word(app, at) - raw10_patch.BASE)
            self.assertEqual(cam.cpu.reg_read(UC_ARM_REG_R0), 0)
        self.assertEqual(sent, [])


# The RAW tests below run the application with that layer alone.
original = stock.application("V1.2.5")
_, changes, symbols = raw10_patch.patch(original, "V1.2.5")
changes = {**changes, made.APP_SUM: 2}  # Resealed
changed = changes, symbols
raw10_emulator.Rehearsal.apps["V1.2.5"] = (
    original,
    APP,
    changes,
    symbols,
)

if __name__ == "__main__":
    # Optional names, such as ImageTests or PatchTests.test_a_roll_of_stills, so parts can run side by side.
    groups = {
        "FontTests": FontTests,
        "ImageTests": ImageTests,
        "ManualTests": ManualTests,
        "ScreenTests": ScreenTests,
        "PatchTests": raw10_emulator.PatchTests,
        "SecondPressTests": raw10_emulator.SecondPressTests,
        "SwitchTests": raw10_emulator.SwitchTests,
    }
    if sys.argv[1:] == ["--list"]:
        for name, group in groups.items():
            for test in unittest.defaultTestLoader.getTestCaseNames(group):
                print(f"{name}.{test}")
        raise SystemExit
    suite = unittest.TestSuite()
    for name in sys.argv[1:] or groups:
        group, _, test = name.partition(".")
        if test:
            suite.addTest(groups[group](test))
        else:
            suite.addTests(
                unittest.defaultTestLoader.loadTestsFromTestCase(groups[group])
            )
    raise SystemExit(
        not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    )
