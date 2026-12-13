"""Copies of game data archives without the 22 kHz sounds.

Every other ZIP member keeps its compressed bytes; data/Sounds.vfs is rebuilt without
the #22.ogg entries that have a #44.ogg twin, loose sounds/*#22.ogg members are left out.
A 22 kHz sound without a twin stops the run. Sources are opened read-only.

    python -B tools/build_data_archives.py build --source DIR --out DIR --work DIR
    python -B tools/build_data_archives.py verify --source DIR --out DIR
"""
import argparse
import hashlib
import io
import json
import re
import shutil
import struct
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data_cleanup as dc

BANK = re.compile(r"(?i)^(?:.*/)?data/sounds(?:\.\d+)?\.vfs$")
LOOSE22 = re.compile(r"(?i)^(?:.*/)?sounds/.*#22\.ogg$")
TAG = re.compile(r"_md5_[0-9a-f]{32}$")
CHUNK = 4 * 1024 * 1024


def md5(path):
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        while block := handle.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def loose_drop(source):
    sizes = {item.filename.lower(): item.file_size for item in source.infolist()}
    drop = {item.filename for item in source.infolist() if LOOSE22.match(item.filename)}
    for name in drop:
        if not sizes.get(name.lower()[:-len("#22.ogg")] + "#44.ogg"):
            raise SystemExit("22 kHz sound without a 44 kHz copy: " + name)
    return drop


def prune_bank(source, item, work):
    """The bank without 22 kHz sounds, checked against the original by data_cleanup."""
    full, small = work / "full.vfs", work / "small.vfs"
    with source.open(item) as reader, full.open("wb") as writer:
        shutil.copyfileobj(reader, writer, CHUNK)
    tree, _end = dc.parse_container(full)
    entries = dc.archive_files(tree)
    sizes = {name.lower(): entry.size for name, entry, _node in entries}
    drop = set()
    for name, entry, _node in entries:
        if not dc.RATE22.match(name):
            continue
        if not sizes.get(dc.counterpart_name(name).lower()):
            raise SystemExit("22 kHz sound without a 44 kHz copy: " + name)
        drop.add(id(entry))
    dc._validate_spans([entry for _name, entry, _node in entries if id(entry) not in drop], full.stat().st_size)
    kept, digests, _size = dc.write_replacement(full, tree, drop, small, None, [0], full.stat().st_size)
    dc._verify_replacement(full, tree, small, drop, kept, digests)
    full.unlink()
    return small, len(drop)


def copy_raw(source, item, out):
    """Copies one member with its compressed bytes untouched."""
    with open(source.filename, "rb") as raw:
        raw.seek(item.header_offset)
        header = raw.read(30)
        if header[:4] != b"PK\3\4":
            raise SystemExit("bad local header: " + item.filename)
        raw.seek(sum(struct.unpack("<2H", header[26:30])), 1)
        info = zipfile.ZipInfo(item.filename, item.date_time)
        info.compress_type = item.compress_type
        info.external_attr, info.create_system = item.external_attr, item.create_system
        info.CRC, info.file_size, info.compress_size = item.CRC, item.file_size, item.compress_size
        info.flag_bits = item.flag_bits & ~0x8
        info.header_offset = out.fp.tell()
        out.fp.write(info.FileHeader(False))
        left = item.compress_size
        while left:
            block = raw.read(min(CHUNK, left))
            if not block:
                raise SystemExit("truncated source: " + item.filename)
            out.fp.write(block)
            left -= len(block)
        out.start_dir = out.fp.tell()
        out.filelist.append(info)
        out.NameToInfo[info.filename] = info
        out._didModify = True


def build(path, out_dir, work):
    partial = out_dir / (path.stem + ".partial")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        drop = loose_drop(source)
        removed = len(drop)
        for item in source.infolist():
            if item.filename in drop:
                continue
            if not BANK.match(item.filename):
                copy_raw(source, item, out)
                continue
            small, count = prune_bank(source, item, work)
            removed += count
            info = zipfile.ZipInfo(item.filename, item.date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr, info.create_system = item.external_attr, item.create_system
            info.file_size = small.stat().st_size
            with small.open("rb") as reader, out.open(info, "w") as writer:
                shutil.copyfileobj(reader, writer, CHUNK)
            small.unlink()
    target = out_dir / (TAG.sub("", path.stem) + "_md5_" + md5(partial) + ".zip")
    partial.replace(target)
    print(json.dumps({"name": target.name, "size": target.stat().st_size, "was": path.stat().st_size,
                      "removed22": removed}), flush=True)


def bank_digests(archive, item):
    """Relative name -> metadata, size and SHA-256, read without the writer's code."""
    blob = archive.read(item)
    stream = io.BytesIO(blob)
    if stream.read(4) != b"LP2C":
        raise SystemExit("bad bank")
    view = memoryview(blob)
    return {name: (entry.unknown3, entry.zero, entry.unknown1, entry.unknown2, entry.size,
                   hashlib.sha256(view[entry.offset:entry.offset + entry.size]).hexdigest())
            for name, entry, _node in dc.archive_files(dc._parse_dir(stream, ""))}


def verify(path, out_dir):
    found = list(out_dir.glob(TAG.sub("", path.stem) + "_md5_*.zip"))
    if len(found) != 1:
        raise SystemExit("expected one copy of " + path.name)
    target = found[0]
    if md5(target) != target.stem[-32:]:
        raise SystemExit("md5 differs from the name: " + target.name)
    with zipfile.ZipFile(path) as old, zipfile.ZipFile(target) as new:
        bad = new.testzip()
        if bad:
            raise SystemExit("bad CRC: " + bad)
        left = {i.filename: i for i in old.infolist()}
        right = {i.filename: i for i in new.infolist()}
        gone = set(left) - set(right)
        if set(right) - set(left) or any(not LOOSE22.match(name) for name in gone):
            raise SystemExit("unexpected member difference")
        removed = len(gone)
        for name, item in right.items():
            if BANK.match(name):
                a, b = bank_digests(old, left[name]), bank_digests(new, item)
                lost = set(a) - set(b)
                if set(b) - set(a) or any(a[key] != b[key] for key in b):
                    raise SystemExit("retained sound changed")
                if any(not dc.RATE22.match(key) for key in lost) or any(dc.RATE22.match(key) for key in b):
                    raise SystemExit("wrong set of removed sounds")
                removed += len(lost)
            elif (item.file_size, item.CRC, item.date_time) != (left[name].file_size, left[name].CRC, left[name].date_time):
                raise SystemExit("retained member changed: " + name)
    size = target.stat().st_size
    print(json.dumps({"verified": target.name, "size": size, "removed22": removed, "members": len(right),
                      "below4GiB": size < 1 << 32, "below4e9": size < 4_000_000_000}), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("build", "verify"))
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--work", type=Path)
    args = parser.parse_args()
    if args.source.resolve() == args.out.resolve():
        raise SystemExit("the output must be another folder")
    if args.action == "build":
        args.out.mkdir(parents=True, exist_ok=True)
        args.work.mkdir(parents=True, exist_ok=True)
    for path in sorted(args.source.glob("*.zip")):
        if args.action == "verify":
            verify(path, args.out)
        elif not list(args.out.glob(TAG.sub("", path.stem) + "_md5_*.zip")):
            build(path, args.out, args.work)


if __name__ == "__main__":
    main()
