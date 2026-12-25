# PS135 patcher

A web page that adds options to the official V1.2.5 firmware of the Rewindpix PS135:
RAW files, manual ISO and shutter speed, a clearer screen and a plain font. You open
Rewindpix's updater, pick the options and save the patched file. It all happens in the
browser. Nothing is uploaded, and no Rewindpix firmware is stored here.

It isn't affiliated with or endorsed by Rewindpix. It has been tested on one camera, and
installing the result is at your own risk.

## How it works

| File in `docs/` | What it does |
| --- | --- |
| `index.html`, `style.css`, `page.js` | The page |
| `worker.js` | Runs the slow work away from the page |
| `find.js` | Finds the official firmware inside the updater, without running it |
| `patcher.js` | Unpacks it, writes the changes, packs it again |
| `packer.wasm` | liblzma 5.8.4, built from `build/packer.c` |
| `v1.2.5.json` | The changes, and the SHA-256 of all 11 possible results |

Packing has to give the same bytes every time, because the page only offers a file whose
SHA-256 is on that list. That is why it uses liblzma itself.

The changes are written and tested in Plenka (`tests/*_patch.c`), which is private for now.

## Try it

```
python3 -m http.server -d docs 8000
```

Then open http://localhost:8000. Opening `index.html` as a file does not work.

## Test

```
OFFICIAL=V1.2.5.bin UPDATER=updater.zip node --test tests/
```

Without those two files, which can't be shared, only the other tests run.

## Rebuild

```
build/build.sh                                  # packer.wasm. Needs curl and uv
python3 build/release.py ../plenka V1.2.5.bin   # v1.2.5.json, from Plenka
```

## License

MIT. `packer.wasm` contains [liblzma](https://tukaani.org/xz/), which is under the BSD
Zero Clause License.
