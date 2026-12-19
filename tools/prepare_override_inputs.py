"""Prepare what tools/patch_scripts.py reads, from the original game ZIPs.

    python -B tools/prepare_override_inputs.py --archives DIR [--edition NAME ...]
    python -B tools/patch_scripts.py

DIR holds the-void-2009-russian*.zip, the-void-2009-german*.zip and
tension-2008-polish*.zip (or the-void-2008-polish*.zip); it is only read. For each edition the containers the
patches use and data/actions.xml go to build/override-inputs/<edition>/data, and
the index patch_scripts.py looks for is written to research/ (both outside Git).
Files whose size and CRC already match the archive are kept.

patch_scripts.py needs all three. The English edition shares the Russian one's
scripts; --edition 2009-english adds only its tutorial text."""
import argparse
import json
import shutil
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "build/override-inputs"
EDITIONS = {
    "2009-russian": (("the-void-2009-russian*.zip",), "research/vfs-index.json"),
    "2009-german": (("the-void-2009-german*.zip",), "research/vfs-index.german.json"),
    "2009-english": (("the-void-2009-english*.zip",), "research/vfs-index.english.json"),
    "2008-polish": (("tension-2008-polish*.zip", "the-void-2008-polish*.zip"), "research/vfs-index.polish.json"),
}
WANTED = {"scripts.vfs", "properties.vfs", "textures.vfs", "scenes.vfs", "sounds.vfs", "sounds.001.vfs", "actions.xml"}


def crc_of(path):
    value = 0
    with path.open("rb") as f:
        while block := f.read(1 << 22):
            value = zlib.crc32(block, value)
    return value


def prepare(edition, archives):
    patterns, index = EDITIONS[edition]
    archive = next((p for pattern in patterns for p in sorted(archives.glob(pattern))), None)
    if archive is None:
        raise SystemExit(f"{edition}: no {' or '.join(patterns)} in {archives}")
    data = INPUTS / edition / "data"
    data.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as package:
        for info in package.infolist():
            folder, _, name = info.filename.rpartition("/")
            if folder.lower() != "data" or name.lower() not in WANTED:
                continue
            out = data / name
            if out.is_file() and out.stat().st_size == info.file_size and crc_of(out) == info.CRC:
                continue
            with package.open(info) as source, out.open("wb") as target:
                shutil.copyfileobj(source, target, 1 << 22)
    missing = {"scripts.vfs", "properties.vfs", "textures.vfs", "scenes.vfs", "sounds.vfs"} - {p.name.lower() for p in data.iterdir()}
    if missing:
        raise SystemExit(f"{edition}: {archive.name} lacks {sorted(missing)}")
    (ROOT / index).parent.mkdir(exist_ok=True)
    (ROOT / index).unlink(missing_ok=True)
    # A relative source: the index names no personal path.
    subprocess.run([sys.executable, "-B", "tools/build_vfs_index.py", "--game", str(data.parent.relative_to(ROOT)),
                    "--out", index], cwd=ROOT, check=True)
    entries = sum(c["entry_count"] for c in json.loads((ROOT / index).read_text(encoding="utf-8"))["containers"])
    print(f"{edition}: {entries} entries -> {index}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archives", type=Path, required=True, help="Folder with the original game ZIPs")
    parser.add_argument("--edition", action="append", choices=list(EDITIONS), help="Only these editions")
    args = parser.parse_args()
    for edition in args.edition or [e for e in EDITIONS if e != "2009-english"]:
        prepare(edition, args.archives)


if __name__ == "__main__":
    main()
