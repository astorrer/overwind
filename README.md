# Overwind

**Unofficial. Not made by, endorsed by or connected to Rewindpix.** Please don't ask them
for help with a patched camera.

A web page that patches the official firmware of the Rewindpix PS135. It adds RAW files,
manual ISO and shutter speed, and a clearer screen. You open Rewindpix's updater and save
the patched file. It all happens in the browser. Nothing is uploaded, and no Rewindpix
firmware is stored here.

Installing the result is at your own risk, and nobody has shown yet that a PS135 that no
longer starts can be brought back.

## Tested with

| Firmware | Camera |
| --- | --- |
| V1.2.5 | PS135 Alloy |

The standard PS135, which isn't an Alloy, has not been tried.

Each official release gets one patch and one valid result, whose SHA-256 is in
`docs/releases.json`. There are no variations to pick from. A new official release goes
on the list once the patch has been ported to it, tested, and run on a real camera.

## What the patch does

- **RAW.** Each still also saves the sensor's 10-bit RAW as `A:\RAW\<photo name>.RAW`,
  after the JPEG. Film photos get the name of the copy in `Original_Film`. The shutter stays locked for 2 to 3 seconds until it is done, so wait
  before turning the camera off. Double-tapping M turns RAW off or on, and the camera
  remembers it. A small RAW beside the battery shows when it is on. A single tap on M now
  waits half a second for a second one. With under 25 MB free, the shutter shows the
  camera's own CARD FULL and takes nothing.
- **Manual ISO and shutter.** With the flash off, double-tap Wi-Fi to pick the ISO, from
  100 to 3200. Then hold Wi-Fi for up to a second to pick the shutter time, from 1/30 to
  1/1000. Hold it again to close. The camera works out whichever is left on AUTO. With
  both picked it changes neither. Both go back to AUTO when the camera turns on, and flash
  shots ignore both. Under mains lighting, short times can show dark bands.
- **Screen.** The flash menu shows the ISO each setting uses, such as ISO 350 in place of
  MID, because ISO is all it changes. The letters are X11's public domain 9x15 font. The
  exposure setting is smaller, and the battery lines up with the text.

It leaves the bootloader, Wi-Fi and JPEG processing alone, and the camera still reports
the official version number. Installing the official file again removes it.

Installing any firmware clears the film simulations and the clock. Connect to the
Rewindpix app afterwards, which sets the clock by itself, and load the film simulations
again. Until then the camera only says C1, C2 or C3, and photos get the wrong date.

Not tried on a camera: turning it off during a save, CARD FULL with RAW on, a low
battery, and every shutter time (1/30 and 1/250 have been).

### RAW files

13,340,288 bytes: 4000 × 2668 pixels, 5000 bytes per row, four pixels in five bytes with
the low bits first, black near 64, RGGB. Two 144-byte frame descriptors follow, the RAW's
and that of the picture behind the JPEG. The frame number is at 0x18 and the time in
microseconds at 0x20. Both match when the files show the same frame.

`docs/raw.html` turns them into DNG in the browser. Hot pixels are filled in, the others
stay as they are. The color matrices and white balance come from the tuning in V1.2.5.
The firmware's own lens shading tables are blank, so the falloff of red toward the
corners is measured, over 64 photos from one camera, and stored as a gain map. darktable
5.8 applies it, RawTherapee 5.13 does with Flat-Field > From Metadata on, and LibRaw
0.22 ignores it. Darkening toward the corners is not corrected, and colors in daylight
are untested.

darktable can also open a `.RAW` as it is, if its `rawspeed/cameras.xml` describes one, but
without white balance or a color matrix, so it comes out green:

```xml
<Camera make="Rewindpix" model="PS135" mode="chdk">
  <CFA2 width="2" height="2"><ColorRow y="0">RG</ColorRow><ColorRow y="1">GB</ColorRow></CFA2>
  <Crop x="0" y="0" width="0" height="0"/>
  <Sensor black="64" white="1023"/>
  <Hints>
    <Hint name="filesize" value="13340288"/>
    <Hint name="full_width" value="4000"/>
    <Hint name="full_height" value="2668"/>
    <Hint name="bits" value="10"/>
    <Hint name="order" value="plain"/>
  </Hints>
</Camera>
```

## How it is laid out

| Place | What it is |
| --- | --- |
| `docs/` | The page. `find.js` finds the firmware inside the updater, `patcher.js` patches it, `releases.json` has the changes |
| `docs/guide.html`, `docs/screens/` | How to use the patched camera. The screens come from the emulator: `uv run --script patch/screens.py --update` |
| `docs/tips.html` | What we know about the camera's files, names and webcam mode |
| `docs/raw.html` | Turns RAW files into DNG. `dng.js` does the work, `raw-worker.js` runs it beside the page |
| `packer/` | Source of `docs/packer.wasm`: liblzma 5.8.4, so the packed bytes are always the same |
| `patch/` | Source of the patch, in four layers, and its tests |
| `tests/` | Tests of the page's code |

The patch's C code goes where the firmware keeps serial console commands that nothing
else uses. `patch/image.py` compiles it, places it and stores the changes.

## Work on it

```
python3 -m http.server -d docs 8000    # then open http://localhost:8000
python3 patch/image.py --update        # after changing the patch: docs/releases.json
patch/test.sh                          # the patch, in an emulator
OFFICIAL=V1.2.5.bin UPDATER=updater.zip node --test tests/
packer/build.sh                        # packer.wasm
```

This needs clang, uv, Node and liblzma. The official files can't be shared, so point
`PS135_FIRMWARE` at a folder with yours: `V1.2.1D.stock`, `V1.2.4.stock` and
`V1.2.5.stock`.

The emulator runs the camera's own ARM code around each change: the capture and save
path, button reader, menus, screen drawing, automatic exposure and U-Boot's unpacker.
Drivers, the sensor and the card are stand-ins. It does not start the whole system, so a
real camera still has the last word.

## License

MIT. `packer.wasm` contains [liblzma](https://tukaani.org/xz/), which is under the BSD
Zero Clause License.
