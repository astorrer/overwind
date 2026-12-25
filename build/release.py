"""Rebuild docs/v1.2.5.json from Plenka, which has the patches' source and tests.

Usage: python3 build/release.py PLENKA_FOLDER OFFICIAL_V1.2.5.bin
"""

import hashlib
import itertools
import json
import sys
from pathlib import Path

plenka, official = Path(sys.argv[1]), Path(sys.argv[2]).read_bytes()
sys.path.insert(0, str(plenka / "engine"))
import firmware_patch  # noqa: E402

version, name = firmware_patch.CONFIRMED[firmware_patch.sha(official)]
changes = json.loads((plenka / "engine" / name).read_text())
del changes["apps"]
images = {}
for count in range(1, 5):
    for options in itertools.combinations(firmware_patch.OPTIONS, count):
        if "manual" not in options or "screen" in options:
            image = firmware_patch.apply(official, options)[1]
            images["+".join(sorted(options))] = hashlib.sha256(image).hexdigest()
release = {
    "version": version,
    "official": firmware_patch.sha(official),
    "size": len(official),
    "images": images,
    "changes": changes,
}
to = Path(__file__).parent.parent / "docs" / f"{version.lower()}.json"
to.write_text(json.dumps(release, indent=1) + "\n")
print(to, len(images), "combinations")
