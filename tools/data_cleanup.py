"""Optional removal of lower-quality sounds and obsolete shader files.

Read-only unless --apply is passed. Refuses the immutable upload tree, links,
junctions, paths outside the installation, and a file another process holds open.
A #22.ogg entry is removed only when the same name with #44.ogg is present and
fully readable in a sound bank or a loose sound override. Saves and settings are
not written, except the 44100 marker after a successful sound-bank replacement.

    python -B tools/data_cleanup.py plan --game DIR
    python -B tools/data_cleanup.py sounds --game DIR --apply
    python -B tools/data_cleanup.py shaders --game DIR --apply [--app-files DIR]
"""
import argparse
import hashlib
import os
import re
import shutil
import struct
import sys
from pathlib import Path

AUDIO_MARKER = ".port-audio-44k-only"
AUDIO_JOURNAL = ".port-audio-cleanup.journal"
JOURNAL_VERSION = "3"
SHADER_JOURNAL = ".port-shader-cleanup.journal"
RETIRED_MARKER = "shader-assets-retired"
SM2_NAMES = (
    "effects20.dat", "effects20.hdr", "effects20h.dat", "effects20h.hdr",
    "effects2a.dat", "effects2a.hdr", "effects2ah.dat", "effects2ah.hdr",
    "effects2b.dat", "effects2b.hdr", "effects2bh.dat", "effects2bh.hdr",
)
SM2 = {name.lower() for name in SM2_NAMES}
SOUND_BANK = re.compile(r"(?i)^sounds(?:\.(\d+))?\.vfs$")
RATE22 = re.compile(r"(?i)^(.*)#22\.ogg$")
HEX_BIN = re.compile(r"(?i)^[0-9a-f]{16}\.bin$")
HEX_ERR = re.compile(r"(?i)^[0-9a-f]{16}\.err$")
EXACT_RETIRED = {"shaderpack.bin", "shaderpack.txt", "shadercache/index.txt", "shadercache/apk"}
PATTERN_BIN = "shadercache/[0-9a-f]{16}.bin"
PATTERN_ERR = "shadercache/[0-9a-f]{16}.err"
IMMUTABLE_PREFIXES = ("d:/!!!to_upload",)
CHUNK = 1024 * 1024


class Failure(Exception):
    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


class Cancelled(Failure):
    def __init__(self):
        super().__init__("cancelled", "cancelled")


class VFile:
    def __init__(self, name, size, offset, unknown3, zero, unknown1, unknown2):
        self.name = name
        self.size = size
        self.offset = offset
        self.unknown3 = unknown3
        self.zero = zero
        self.unknown1 = unknown1
        self.unknown2 = unknown2

    def meta(self):
        return (self.unknown3, self.zero, self.unknown1, self.unknown2)


class VDir:
    def __init__(self, name):
        self.name = name
        self.files = []
        self.dirs = []


def _norm(path):
    return str(path).replace("\\", "/").lower()


def immutable_source(path):
    text = _norm(Path(path))
    for prefix in IMMUTABLE_PREFIXES:
        if text == prefix or text.startswith(prefix + "/"):
            return True
    return False


def _attrs(path):
    try:
        return path.lstat().st_file_attributes
    except (AttributeError, OSError):
        return 0


def is_linkish(path):
    path = Path(path)
    try:
        if path.is_symlink() or path.is_junction():
            return True
    except OSError:
        return True
    return bool(_attrs(path) & 0x400)


def require_inside(root, path):
    root = Path(root)
    path = Path(path)
    root_text = _norm(root)
    current = path
    seen = []
    while True:
        if is_linkish(current):
            raise Failure("unsafe", "refusing a link or junction")
        seen.append(current)
        if current == current.parent:
            break
        current = current.parent
    text = _norm(path)
    if text != root_text and not text.startswith(root_text + "/"):
        raise Failure("unsafe", "path is outside the installation")
    try:
        root_resolved = _norm(root.resolve())
        if path.exists():
            resolved = _norm(path.resolve())
            if resolved != root_resolved and not resolved.startswith(root_resolved + "/"):
                raise Failure("unsafe", "path resolves outside the installation")
    except Failure:
        raise
    except OSError as exc:
        raise Failure("unsafe", str(exc)) from exc


def _child(directory, name):
    directory = Path(directory)
    direct = directory / name
    if direct.exists() or direct.is_symlink():
        return direct
    try:
        for entry in directory.iterdir():
            if entry.name.lower() == name.lower():
                return entry
    except OSError:
        return direct
    return direct


def install_data(root):
    root = Path(root)
    require_inside(root, root)
    data = _child(root, "data")
    info = _child(data, "info.xml")
    require_inside(root, info)
    if not info.is_file():
        raise Failure("unsafe", "not a game installation")
    return data


def _read_name(handle):
    raw = handle.read(1)
    if len(raw) != 1:
        raise Failure("malformed", "truncated sound archive")
    length = raw[0]
    name = handle.read(length)
    if len(name) != length:
        raise Failure("malformed", "truncated sound archive")
    return name.decode("latin1")


def _parse_dir(handle, name):
    node = VDir(name)
    try:
        counts = handle.read(8)
        if len(counts) != 8:
            raise Failure("malformed", "truncated sound archive")
        dir_count, file_count = struct.unpack("<2I", counts)
        for _ in range(file_count):
            file_name = _read_name(handle)
            meta = handle.read(24)
            if len(meta) != 24:
                raise Failure("malformed", "truncated sound archive")
            size, unknown3, offset, zero, unknown1, unknown2 = struct.unpack("<6I", meta)
            node.files.append(VFile(file_name, size, offset, unknown3, zero, unknown1, unknown2))
        for _ in range(dir_count):
            dir_name = _read_name(handle)
            node.dirs.append(_parse_dir(handle, dir_name))
    except Failure:
        raise
    except (OSError, struct.error) as exc:
        raise Failure("malformed", "truncated sound archive") from exc
    return node


def parse_container(path):
    path = Path(path)
    try:
        handle = path.open("rb")
    except OSError as exc:
        raise Failure("io", str(exc)) from exc
    with handle:
        if handle.read(4) != b"LP2C":
            raise Failure("malformed", "not a sound archive")
        root = _parse_dir(handle, "")
        directory_end = handle.tell()
    return root, directory_end


def _walk_files(node, prefix, out):
    base = prefix
    for item in node.files:
        out.append((base + item.name, item, node))
    for child in node.dirs:
        _walk_files(child, base + child.name + "\\", out)


def archive_files(root):
    found = []
    _walk_files(root, "", found)
    return found


def _encode_name(name):
    raw = name.encode("latin1")
    if len(raw) > 255:
        raise Failure("malformed", "sound name is too long")
    return bytes((len(raw),)) + raw


def _write_dir(node, out):
    out.extend(struct.pack("<2I", len(node.dirs), len(node.files)))
    for item in node.files:
        out.extend(_encode_name(item.name))
        out.extend(struct.pack("<6I", item.size & 0xFFFFFFFF, item.unknown3 & 0xFFFFFFFF,
                               item.offset & 0xFFFFFFFF, item.zero & 0xFFFFFFFF,
                               item.unknown1 & 0xFFFFFFFF, item.unknown2 & 0xFFFFFFFF))
    for child in node.dirs:
        out.extend(_encode_name(child.name))
        _write_dir(child, out)


def directory_bytes(root):
    out = bytearray(b"LP2C")
    _write_dir(root, out)
    return bytes(out)


def counterpart_name(name):
    match = RATE22.match(name)
    if not match:
        return None
    return match.group(1) + "#44.ogg"


def _components(name):
    parts = name.replace("\\", "/").split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        return None
    return parts


def sound_banks(data):
    banks = []
    try:
        entries = list(Path(data).iterdir())
    except OSError as exc:
        raise Failure("io", str(exc)) from exc
    for entry in entries:
        match = SOUND_BANK.match(entry.name)
        if not match or not entry.is_file():
            continue
        number = int(match.group(1)) if match.group(1) else -1
        banks.append((number, entry.name.lower(), entry))
    banks.sort()
    return [entry for _, _, entry in banks]


def _sounds_dir(directory):
    """A real Sounds directory, or None when that directory is absent.

    A link is refused. The caller must not fall through to another tree after
    a link: following it would read or delete files outside the installation.
    """
    folder = _child(directory, "Sounds")
    if is_linkish(folder):
        raise Failure("unsafe", "refusing a link or junction")
    if folder.is_dir():
        return folder
    return None


def _root_sounds(install):
    """Case-insensitive Sounds directory directly under the game root."""
    try:
        entries = list(Path(install).iterdir())
    except OSError as exc:
        raise Failure("io", str(exc)) from exc
    for entry in entries:
        if entry.name.lower() != "sounds":
            continue
        if is_linkish(entry):
            raise Failure("unsafe", "refusing a link or junction")
        if entry.is_dir():
            return entry
    return None


def _loose_roots(install, data):
    """Loose trees the engine reads.

    data/Sounds wins completely over a game-root Sounds directory (the
    translation overlay). The two trees are not merged. data/overrides/Sounds
    is always applied. Linked directories are not walked.
    """
    roots = []
    sounds = _sounds_dir(data)
    if sounds is not None:
        roots.append(sounds)
    else:
        root_sounds = _root_sounds(install)
        if root_sounds is not None:
            roots.append(root_sounds)
    overrides = _child(data, "overrides")
    if is_linkish(overrides):
        raise Failure("unsafe", "refusing a link or junction")
    if overrides.is_dir():
        extra = _sounds_dir(overrides)
        if extra is not None:
            roots.append(extra)
    return roots


def _loose_file(folder, relative):
    parts = _components(relative)
    if parts is None:
        return None
    current = folder
    for part in parts:
        current = _child(current, part)
        if is_linkish(current):
            return None
    return current if current.is_file() else None


def _contained(file_size, item):
    end = item.offset + item.size
    return item.offset >= 0 and end >= item.offset and end <= file_size


def _index_banks(banks):
    indexed = []
    names = {}
    for path in banks:
        tree, directory_end = parse_container(path)
        size = path.stat().st_size
        for relative, item, _node in archive_files(tree):
            key = relative.lower()
            names.setdefault(key, []).append((path, item, size))
        indexed.append((path, tree, directory_end, size))
    return indexed, names


def _loose_index(root):
    root = Path(root)
    data = install_data(root)
    found = {}
    for folder in _loose_roots(root, data):
        require_inside(root, folder)
        for dirpath, dirnames, filenames in os.walk(folder):
            current = Path(dirpath)
            if is_linkish(current):
                dirnames[:] = []
                continue
            kept_dirs = []
            for name in dirnames:
                child = current / name
                if is_linkish(child):
                    continue
                require_inside(root, child)
                kept_dirs.append(name)
            dirnames[:] = kept_dirs
            for name in filenames:
                file = current / name
                if is_linkish(file) or not file.is_file():
                    continue
                require_inside(root, file)
                relative = file.relative_to(folder).as_posix().replace("/", "\\")
                found.setdefault(relative.lower(), file)
    return found


def _clone(node, drop):
    copied = VDir(node.name)
    for item in node.files:
        if id(item) in drop:
            continue
        copied.files.append(VFile(item.name, item.size, 0, item.unknown3, item.zero, item.unknown1, item.unknown2))
    for child in node.dirs:
        copied.dirs.append(_clone(child, drop))
    return copied


def plan_sounds(root):
    root = Path(root)
    data = install_data(root)
    banks = sound_banks(data)
    indexed, names = _index_banks(banks) if banks else ([], {})
    loose = _loose_index(root)
    removals = []
    unique = []
    for path, tree, _directory_end, size in indexed:
        for relative, item, _node in archive_files(tree):
            if not RATE22.match(relative):
                continue
            other = counterpart_name(relative).lower()
            proven = False
            for _bank, twin, bank_size in names.get(other, []):
                if _contained(bank_size, twin) and twin.size > 0:
                    proven = True
                    break
            twin_file = loose.get(other)
            if twin_file is not None and twin_file.stat().st_size > 0:
                proven = True
            if proven:
                removals.append((path, relative, item))
            else:
                unique.append(relative)
    loose_removals = []
    seen_unique = {name.lower() for name in unique}
    for relative, file in sorted(loose.items()):
        if not RATE22.match(relative):
            continue
        other = counterpart_name(relative).lower()
        proven = _bank_contains(names, other) or (other in loose and loose[other].stat().st_size > 0)
        if proven:
            loose_removals.append(file)
        elif relative not in seen_unique:
            unique.append(relative)
            seen_unique.add(relative)
    drop_ids = {}
    for path, _relative, item in removals:
        drop_ids.setdefault(path, set()).add(id(item))
    bank_plans = []
    reclaim = 0
    for path, tree, _directory_end, size in indexed:
        drop = drop_ids.get(path, set())
        if not drop:
            continue
        kept_items = [item for _rel, item, _node in archive_files(tree) if id(item) not in drop]
        _validate_spans(kept_items, size)
        kept = _clone(tree, drop)
        seen = set()
        payload = 0
        for item in kept_items:
            key = (item.offset, item.size)
            if key in seen:
                continue
            seen.add(key)
            payload += item.size
        new_size = len(directory_bytes(kept)) + payload
        if new_size > size:
            raise Failure("malformed", "replacement would grow the sound archive")
        freed = size - new_size
        reclaim += freed
        bank_plans.append({"path": path, "tree": tree, "drop": drop, "freed": freed, "new_size": new_size})
    for file in loose_removals:
        reclaim += file.stat().st_size
    return {
        "bytes": reclaim,
        "files": len(removals) + len(loose_removals),
        "unique": unique,
        "banks": bank_plans,
        "loose": loose_removals,
        "had_banks": bool(indexed),
        "high_audio": high_audio_only(root),
    }


def _owner_folder(root, data, file):
    for folder in _loose_roots(root, data):
        try:
            Path(file).relative_to(folder)
            return folder
        except ValueError:
            continue
    return data


def _bank_contains(names, key):
    for _path, item, size in names.get(key, []):
        if _contained(size, item) and item.size > 0:
            return True
    return False


def cache_dir(root):
    void = _child(Path(root), "Void")
    cache = _child(void, "Cache")
    return cache


def plan_shaders(root, app_files=None):
    root = Path(root)
    install_data(root)
    cache = cache_dir(root)
    files = []
    if cache.is_dir() and not is_linkish(cache):
        require_inside(root, cache)
        for entry in cache.iterdir():
            if entry.name.lower() not in SM2:
                continue
            require_inside(root, entry)
            if is_linkish(entry) or not entry.is_file():
                raise Failure("unsafe", "refusing a link or junction")
            files.append(entry)
    retired = retired_outputs(app_files)
    files.extend(retired)
    return {"bytes": sum(item.stat().st_size for item in files), "files": files}


def retired_rules(marker):
    rules = set()
    text = marker.read_text(encoding="utf-8")
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line in EXACT_RETIRED or line in (PATTERN_BIN, PATTERN_ERR):
            rules.add(line)
    return rules


def retired_outputs(app_files):
    if app_files is None:
        return []
    root = Path(app_files)
    if immutable_source(root) or is_linkish(root) or not root.is_dir():
        return []
    marker = root / RETIRED_MARKER
    if not marker.is_file() or is_linkish(marker):
        return []
    rules = retired_rules(marker)
    found = []
    for name in ("shaderpack.bin", "shaderpack.txt"):
        if name in rules:
            file = root / name
            if file.is_file() and not is_linkish(file):
                found.append(file)
    cache = root / "shadercache"
    if not cache.is_dir() or is_linkish(cache):
        return found
    wanted = set()
    if "shadercache/index.txt" in rules:
        wanted.add("index.txt")
    if "shadercache/apk" in rules:
        wanted.add("apk")
    allow_bin = PATTERN_BIN in rules
    allow_err = PATTERN_ERR in rules
    for entry in cache.iterdir():
        if not entry.is_file() or is_linkish(entry):
            continue
        lower = entry.name.lower()
        if lower in wanted or (allow_bin and HEX_BIN.match(entry.name)) or (allow_err and HEX_ERR.match(entry.name)):
            found.append(entry)
    return found


def _in_use(path):
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.windll.kernel32
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value or handle == -1:
        return kernel.GetLastError() == 32
    kernel.CloseHandle(handle)
    return False


def _check_idle(paths, game_running):
    if game_running:
        raise Failure("running", "the game is running")
    for path in paths:
        if path.exists() and _in_use(path):
            raise Failure("running", "a sound file is in use")


def _free_space(path):
    return shutil.disk_usage(path).free


def _fsync(handle):
    handle.flush()
    os.fsync(handle.fileno())


def _hash_range(source, item):
    digest = hashlib.sha256()
    remaining = item.size
    source.seek(item.offset)
    while remaining:
        block = source.read(min(CHUNK, remaining))
        if len(block) != min(CHUNK, remaining):
            raise Failure("malformed", "a retained sound is truncated")
        digest.update(block)
        remaining -= len(block)
    return digest.hexdigest()


def _copy_range(source, out, item, control, done, total):
    remaining = item.size
    source.seek(item.offset)
    digest = hashlib.sha256()
    while remaining:
        if control is not None and control():
            raise Cancelled()
        block = source.read(min(CHUNK, remaining))
        if len(block) != min(CHUNK, remaining):
            raise Failure("malformed", "a retained sound is truncated")
        out.write(block)
        digest.update(block)
        remaining -= len(block)
        done[0] += len(block)
        if control is not None and hasattr(control, "progress"):
            control.progress(done[0], total)
    return digest.hexdigest()


def _retained_records(tree):
    records = []

    def walk(node, prefix):
        for index, item in enumerate(node.files):
            records.append((prefix + item.name, index, item))
        for child in node.dirs:
            walk(child, prefix + child.name + "\\")

    walk(tree, "")
    return records


def _validate_spans(items, file_size):
    spans = []
    for item in items:
        if not _contained(file_size, item):
            raise Failure("malformed", "a retained sound is outside the archive")
        spans.append((item.offset, item.offset + item.size))
    spans.sort()
    previous = None
    for start, end in spans:
        if previous is not None and start < previous[1] and (start, end) != previous:
            raise Failure("malformed", "retained sounds overlap")
        previous = (start, end)


def write_replacement(source_path, tree, drop, dest, control, done, total):
    kept = _clone(tree, drop)
    directory = directory_bytes(kept)
    if len(directory) > 0xFFFFFFFF:
        raise Failure("malformed", "sound archive is too large")
    originals = [item for _rel, item, _node in archive_files(tree) if id(item) not in drop]
    for item in originals:
        if not _contained(source_path.stat().st_size, item):
            raise Failure("malformed", "a retained sound is truncated")
    offset = len(directory)
    digests = [None] * len(originals)
    with source_path.open("rb") as source, dest.open("wb") as out:
        out.write(directory)
        kept_files = [item for _rel, item, _node in archive_files(kept)]
        # Payloads follow the original offset order so equal ranges stay shared.
        order = sorted(range(len(originals)), key=lambda index: (originals[index].offset, originals[index].size, index))
        placed = {}
        for index in order:
            item = originals[index]
            key = (item.offset, item.size)
            if key in placed:
                kept_files[index].offset, digests[index] = placed[key]
                continue
            if offset > 0xFFFFFFFF:
                raise Failure("malformed", "sound archive is too large")
            kept_files[index].offset = offset
            digest = _copy_range(source, out, item, control, done, total)
            digests[index] = digest
            placed[key] = (offset, digest)
            offset += item.size
        _fsync(out)
    # Offsets live in the directory header. Rewriting it must not move payloads.
    rewritten = directory_bytes(kept)
    if len(rewritten) != len(directory):
        raise Failure("malformed", "sound archive directory changed size")
    with dest.open("r+b") as out:
        out.seek(0)
        out.write(rewritten)
        _fsync(out)
    return kept, digests, offset


def _file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            block = handle.read(CHUNK)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _verify_replacement(source_path, original, dest, drop, kept, digests):
    size = dest.stat().st_size
    parsed, _end = parse_container(dest)
    dropped = [relative for relative, item, _node in archive_files(original) if id(item) in drop]
    left = [record for record in _retained_records(original) if id(record[2]) not in drop]
    right = _retained_records(parsed)
    if len(left) != len(right) or len(left) != len(digests):
        raise Failure("malformed", "replacement dropped or added a sound")
    present = {relative.lower() for relative, _item, _node in archive_files(parsed)}
    for relative in dropped:
        if relative.lower() in present:
            raise Failure("malformed", "a removed sound is still present")
    with dest.open("rb") as handle, source_path.open("rb") as source:
        for (lname, _lindex, litem), (rname, _rindex, ritem), digest in zip(left, right, digests):
            if lname != rname or litem.meta() != ritem.meta() or litem.size != ritem.size:
                raise Failure("malformed", "replacement changed a retained sound")
            if not _contained(size, ritem):
                raise Failure("malformed", "replacement offset is outside the archive")
            if _hash_range(handle, ritem) != digest or _hash_range(source, litem) != digest:
                raise Failure("malformed", "replacement changed a retained sound")
    _validate_spans([item for _name, _index, item in right], size)
    return _file_hash(dest)


def _journal_path(data):
    return Path(data) / AUDIO_JOURNAL


def _read_journal(path):
    if not path.is_file() or is_linkish(path):
        return None
    fields = {"bank": [], "loose": [], "proof": [], "unknown": False, "proof_before_done": False}
    saw_proof = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key in ("bank", "loose"):
            if saw_proof:
                fields["proof_before_done"] = True
            fields[key].append(value)
        elif key == "proof":
            saw_proof = True
            fields["proof"].append(value)
        elif key in ("version", "kind", "state"):
            fields[key] = value
        else:
            fields["unknown"] = True
    return fields


def _loose_token_ok(token):
    """Install-relative loose #22 path: data/Sounds, data/overrides/Sounds, or root Sounds."""
    if not token or re.match(r"^[A-Za-z]:", token) or token[:1] in ("/", "\\"):
        return False
    parts = token.replace("\\", "/").split("/")
    if len(parts) < 2 or any(part in ("", ".", "..") for part in parts):
        return False
    if not RATE22.match(parts[-1]):
        return False
    lower = [part.lower() for part in parts]
    if lower[0] == "data" and lower[1] == "sounds" and len(parts) >= 3:
        return True
    if lower[0] == "data" and len(parts) >= 4 and lower[1] == "overrides" and lower[2] == "sounds":
        return True
    return lower[0] == "sounds"


def _install_token(root, file):
    """Forward-slash path relative to the install. Does not resolve links or subst targets."""
    root_abs = Path(os.path.abspath(root))
    file_abs = Path(os.path.abspath(file))
    try:
        relative = file_abs.relative_to(root_abs)
    except ValueError as exc:
        raise Failure("unsafe", "path is outside the installation") from exc
    token = relative.as_posix()
    if not _loose_token_ok(token):
        raise Failure("unsafe", "path is outside the installation")
    return token


def _resolve_loose(root, token):
    if not _loose_token_ok(token):
        raise Failure("malformed", "sound cleanup journal is corrupt")
    current = Path(root)
    for part in token.replace("\\", "/").split("/"):
        current = current / part
        if is_linkish(current):
            raise Failure("unsafe", "refusing a link or junction")
    require_inside(root, current)
    return current


def _journal_bank(root, data, name):
    if not isinstance(name, str) or any(mark in name for mark in ("/", "\\", ":")) or not SOUND_BANK.match(name):
        raise Failure("malformed", "sound cleanup journal is corrupt")
    path = _child(data, name)
    if path.name.lower() != name.lower() or path.parent != Path(data):
        raise Failure("malformed", "sound cleanup journal is corrupt")
    if is_linkish(path):
        raise Failure("unsafe", "refusing a link or junction")
    require_inside(root, path)
    return path


def _validate_proofs(journal):
    """Proof lines exist only on a committed journal, one per bank, in bank order."""
    if journal.get("unknown") or journal.get("proof_before_done"):
        raise Failure("malformed", "sound cleanup journal is corrupt")
    banks = journal.get("bank", [])
    proofs = journal.get("proof", [])
    state = journal.get("state")
    if state in ("prepared", "swapping"):
        if proofs:
            raise Failure("malformed", "sound cleanup journal is corrupt")
        return []
    if state != "committed":
        raise Failure("malformed", "sound cleanup journal is corrupt")
    if len(proofs) != len(banks):
        raise Failure("malformed", "sound cleanup journal is corrupt")
    parsed = []
    for name, raw in zip(banks, proofs):
        match = re.fullmatch(r"(\S+) ([0-9a-f]{64}) ([0-9]+)", raw or "")
        if match is None or match.group(1) != name or len(match.group(3)) > 19:
            raise Failure("malformed", "sound cleanup journal is corrupt")
        size = int(match.group(3))
        if size > 2**63 - 1:
            raise Failure("malformed", "sound cleanup journal is corrupt")
        parsed.append((name, match.group(2), size))
    return parsed


def _require_journal(journal):
    if not journal or journal.get("version") != JOURNAL_VERSION or journal.get("kind") != "audio":
        raise Failure("malformed", "sound cleanup journal is corrupt")
    if journal.get("state") not in ("prepared", "swapping", "committed"):
        raise Failure("malformed", "sound cleanup journal is corrupt")
    banks = journal.get("bank", [])
    loose = journal.get("loose", [])
    if not banks and not loose:
        raise Failure("malformed", "sound cleanup journal is corrupt")
    if len({name.lower() for name in banks}) != len(banks):
        raise Failure("malformed", "sound cleanup journal is corrupt")
    if len({token.lower() for token in loose}) != len(loose):
        raise Failure("malformed", "sound cleanup journal is corrupt")
    journal["parsed_proof"] = _validate_proofs(journal)


def _banks_from_journal(root, data, journal):
    return [_journal_bank(root, data, name) for name in journal.get("bank", [])]


def _loose_from_journal(root, journal):
    return [_resolve_loose(root, token) for token in journal.get("loose", [])]


def _write_journal(path, state, banks, loose, root, proofs=None):
    if state == "committed":
        if proofs is None or len(proofs) != len(list(banks)):
            raise Failure("malformed", "sound cleanup journal is corrupt")
    elif proofs:
        raise Failure("malformed", "sound cleanup journal is corrupt")
    temporary = path.with_name(path.name + ".tmp")
    body = "version=%s\nkind=audio\nstate=%s\n" % (JOURNAL_VERSION, state)
    names = []
    for bank in banks:
        name = Path(bank).name
        if any(mark in name for mark in ("/", "\\", ":")) or not SOUND_BANK.match(name):
            raise Failure("malformed", "sound cleanup journal is corrupt")
        names.append(name)
        body += "bank=%s\n" % name
    for file in loose:
        body += "loose=%s\n" % _install_token(root, file)
    for name, proof in zip(names, proofs or []):
        proof_name, digest, size = proof
        if proof_name != name or not re.fullmatch(r"[0-9a-f]{64}", digest) or not isinstance(size, int) or size < 0:
            raise Failure("malformed", "sound cleanup journal is corrupt")
        body += "proof=%s %s %d\n" % (proof_name, digest, size)
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(body)
        _fsync(handle)
    os.replace(temporary, path)


def _receipt_path(bank):
    return Path(str(bank) + ".port-receipt")


def _next_path(bank):
    return Path(str(bank) + ".port-next")


def _bak_path(bank):
    return Path(str(bank) + ".port-bak")


def _write_receipt(bank, digest, size):
    path = _receipt_path(bank)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("version=1\nsha256=%s\nsize=%d\n" % (digest, size))
        _fsync(handle)


def _read_receipt(bank):
    path = _receipt_path(bank)
    if not path.is_file() or is_linkish(path):
        return None
    fields = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            fields[key] = value
    if fields.get("version") != "1" or not re.fullmatch(r"[0-9a-f]{64}", fields.get("sha256", "")):
        return None
    return fields


def _remove_file(path):
    path = Path(path)
    if path.exists() or path.is_symlink():
        if is_linkish(path):
            raise Failure("unsafe", "refusing a link or junction")
        path.unlink()


def _cleanup_prepared(banks):
    for bank in banks:
        for extra in (_next_path(bank), _receipt_path(bank)):
            if extra.exists() and not is_linkish(extra):
                extra.unlink()


def _restore_after_swap(banks, loose):
    """Put the original banks and loose files back. The prepared copy stays at .port-next."""
    for bank in banks:
        bak, nxt = _bak_path(bank), _next_path(bank)
        if bak.exists() and bank.exists() and not nxt.exists():
            os.replace(bank, nxt)
            os.replace(bak, bank)
        elif bak.exists() and not bank.exists():
            os.replace(bak, bank)
    for file in loose:
        removed = Path(str(file) + ".port-bak")
        if removed.exists() and not Path(file).exists():
            os.replace(removed, file)


def _receipt_ok(bank, path):
    receipt = _read_receipt(bank)
    path = Path(path)
    if receipt is None or not path.is_file() or is_linkish(path):
        return False
    try:
        size = int(receipt["size"])
    except (TypeError, ValueError):
        return False
    return _file_hash(path) == receipt["sha256"] and size == path.stat().st_size


def _classify_bank(root, bank):
    slots = (bank, _bak_path(bank), _next_path(bank))
    for extra in slots:
        if is_linkish(extra):
            raise Failure("unsafe", "refusing a link or junction")
        if extra.exists():
            require_inside(root, extra)
    original, bak, nxt = (path.is_file() for path in slots)
    if original and bak and nxt:
        raise Failure("io", "sound cleanup was interrupted")
    if not original and not bak and not nxt:
        raise Failure("io", "sound cleanup was interrupted")
    if not original and bak and nxt:
        return "place-next"
    if not original and bak and not nxt:
        return "restore"
    if original and not bak and nxt:
        return "swap"
    if original and bak and not nxt:
        return "swapped"
    if original and not bak and not nxt:
        return "original"
    raise Failure("io", "sound cleanup was interrupted")


def _classify_loose(root, loose):
    kinds = []
    for file in loose:
        bak = Path(str(file) + ".port-bak")
        if is_linkish(file) or is_linkish(bak):
            raise Failure("unsafe", "refusing a link or junction")
        if file.exists():
            require_inside(root, file)
        if bak.exists():
            require_inside(root, bak)
        has_file, has_bak = file.is_file(), bak.is_file()
        if has_file and has_bak:
            raise Failure("io", "sound cleanup was interrupted")
        if has_file:
            kinds.append("rename")
        elif has_bak:
            kinds.append("renamed")
        else:
            kinds.append("gone")
    return kinds


def _restore_original_files(banks, loose):
    """Put every bank and loose file back on the original generation."""
    for bank in banks:
        bak, nxt = _bak_path(bank), _next_path(bank)
        if is_linkish(bank) or is_linkish(bak) or is_linkish(nxt):
            raise Failure("unsafe", "refusing a link or junction")
        if not bank.exists() and bak.is_file():
            os.replace(bak, bank)
        elif bank.is_file() and bak.is_file() and not nxt.exists():
            os.replace(bank, nxt)
            os.replace(bak, bank)
    for file in loose:
        removed = Path(str(file) + ".port-bak")
        if is_linkish(file) or is_linkish(removed):
            raise Failure("unsafe", "refusing a link or junction")
        if removed.is_file() and not file.exists():
            os.replace(removed, file)


def _fail_closed(root, data, banks, loose):
    _restore_original_files(banks, loose)
    _write_journal(_journal_path(data), "prepared", banks, loose, root)
    raise Failure("malformed", "replacement changed a retained sound")


def _abandon_pruned(root, data, banks, loose):
    """The pruned copy is gone. Leave the original files and do not write the marker."""
    _restore_original_files(banks, loose)
    for bank in banks:
        if not bank.is_file():
            raise Failure("io", "sound cleanup was interrupted")
    for file in loose:
        if not Path(file).is_file():
            raise Failure("io", "sound cleanup was interrupted")
    for bank in banks:
        for extra in (_bak_path(bank), _next_path(bank), _receipt_path(bank)):
            if extra.exists() or extra.is_symlink():
                _remove_file(extra)
    for file in loose:
        removed = Path(str(file) + ".port-bak")
        if removed.exists() or removed.is_symlink():
            _remove_file(removed)
    _remove_file(_journal_path(data))
    return False


def _marker_current(data):
    path = Path(data) / AUDIO_MARKER
    if not path.is_file() or is_linkish(path):
        return False
    try:
        return path.read_text(encoding="utf-8") == "44100\n"
    except (OSError, UnicodeError):
        return False


def _unlink_present(path, hook):
    """Remove a file that is still there. The hook runs only after the unlink."""
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return
    _remove_file(path)
    if hook:
        hook("after-unlink", path)


def _delete_verified_backups(root, data, banks, loose, hook):
    """Delete backups of a sealed commit. A leftover .port-next is not a backup."""
    for bank in banks:
        _unlink_present(_bak_path(bank), hook)
        _unlink_present(_receipt_path(bank), hook)
    for file in loose:
        removed = Path(str(file) + ".port-bak")
        if removed.exists() or removed.is_symlink():
            require_inside(root, removed)
        _unlink_present(removed, hook)
    _unlink_present(_journal_path(data), hook)


def _commit_verified(root, data, banks, loose, proofs, hook):
    """Record per-bank hashes before the marker and before any backup is deleted."""
    journal = _journal_path(data)
    _write_journal(journal, "committed", banks, loose, root, proofs)
    if hook:
        hook("committed", journal)
    if not _marker_current(data):
        _write_marker(data)
    _delete_verified_backups(root, data, banks, loose, hook)


def _proof_matches(path, digest, size):
    path = Path(path)
    if not path.is_file() or is_linkish(path):
        return False
    try:
        actual = path.stat().st_size
    except OSError:
        return False
    return actual == size and _file_hash(path) == digest


def _finish_committed(root, data, banks, loose, proofs, hook):
    """Finish a sealed commit. A cleaned bank is not rolled back."""
    kinds = [_classify_bank(root, bank) for bank in banks]
    loose_kinds = _classify_loose(root, loose)
    for kind in kinds:
        if kind not in ("swapped", "original"):
            raise Failure("malformed", "sound cleanup journal is corrupt")
    for kind in loose_kinds:
        if kind not in ("renamed", "gone"):
            raise Failure("malformed", "sound cleanup journal is corrupt")
    for bank, proof in zip(banks, proofs):
        _name, digest, size = proof
        if not _proof_matches(bank, digest, size):
            raise Failure("malformed", "replacement changed a retained sound")
    if not _marker_current(data):
        _write_marker(data)
    _delete_verified_backups(root, data, banks, loose, hook)
    return True


def _finish_audio_swap(root, data, banks, loose, hook):
    kinds = [_classify_bank(root, bank) for bank in banks]
    loose_kinds = _classify_loose(root, loose)
    proof_failed = False
    needs_original = False
    for bank, kind in zip(banks, kinds):
        if kind in ("restore", "original"):
            needs_original = True
        elif kind in ("swap", "place-next"):
            if not _receipt_ok(bank, _next_path(bank)):
                proof_failed = True
        elif kind == "swapped":
            if not _receipt_ok(bank, bank):
                proof_failed = True
        else:
            raise Failure("io", "sound cleanup was interrupted")
    if proof_failed:
        _fail_closed(root, data, banks, loose)
    if needs_original:
        return _abandon_pruned(root, data, banks, loose)
    for bank, kind in zip(banks, kinds):
        if kind == "swap":
            os.replace(bank, _bak_path(bank))
            os.replace(_next_path(bank), bank)
        elif kind == "place-next":
            os.replace(_next_path(bank), bank)
    for file, kind in zip(loose, loose_kinds):
        if kind == "rename":
            os.replace(file, Path(str(file) + ".port-bak"))
    if hook:
        hook("recovered", root)
    proofs = []
    for bank in banks:
        receipt = _read_receipt(bank)
        if receipt is None or not _receipt_ok(bank, bank):
            _fail_closed(root, data, banks, loose)
        proofs.append((Path(bank).name, receipt["sha256"], int(receipt["size"])))
    _commit_verified(root, data, banks, loose, proofs, hook)
    return True


def _require_prepared_idle(root, banks):
    for bank in banks:
        if is_linkish(bank) or not bank.is_file():
            raise Failure("io", "sound cleanup was interrupted")
        bak, nxt = _bak_path(bank), _next_path(bank)
        if is_linkish(bak) or is_linkish(nxt):
            raise Failure("unsafe", "refusing a link or junction")
        if bak.exists():
            raise Failure("io", "sound cleanup was interrupted")
        if nxt.exists():
            require_inside(root, nxt)


def recover_for_launch(root, hook=None):
    """Make sound banks consistent before the game opens them.

    No journal: return without reading an archive. A prepared copy stays
    prepared and is not swapped in. Swapping work is finished only after every
    live bank matches its receipt, and only then is the commit sealed. A lost
    prepared copy is rolled back and does not write the 44100 marker. A
    committed journal already holds per-bank hashes; recovery checks those
    proofs and deletes leftover backups. The marker alone is not a commit proof.
    """
    root = Path(root)
    if immutable_source(root):
        raise Failure("immutable", "refusing an immutable source tree")
    data = install_data(root)
    journal_path = _journal_path(data)
    if is_linkish(journal_path):
        raise Failure("unsafe", "refusing a link or junction")
    if not journal_path.is_file():
        return False
    try:
        journal = _read_journal(journal_path)
    except (OSError, UnicodeError) as exc:
        raise Failure("malformed", "sound cleanup journal is corrupt") from exc
    _require_journal(journal)
    banks = _banks_from_journal(root, data, journal)
    loose = _loose_from_journal(root, journal)
    if journal.get("state") == "prepared":
        _require_prepared_idle(root, banks)
        return False
    if journal.get("state") == "committed":
        return _finish_committed(root, data, banks, loose, journal.get("parsed_proof", []), hook)
    return _finish_audio_swap(root, data, banks, loose, hook)


def recover_audio(root, hook=None):
    """Same recovery apply uses. Launch calls recover_for_launch directly."""
    return recover_for_launch(root, hook)


def discard_audio(root):
    root = Path(root)
    if immutable_source(root):
        raise Failure("immutable", "refusing an immutable source tree")
    data = install_data(root)
    journal_path = _journal_path(data)
    if is_linkish(journal_path):
        raise Failure("unsafe", "refusing a link or junction")
    if not journal_path.is_file():
        return False
    journal = _read_journal(journal_path)
    _require_journal(journal)
    if journal.get("state") != "prepared":
        raise Failure("io", "sound cleanup already replaced a bank")
    banks = _banks_from_journal(root, data, journal)
    _loose_from_journal(root, journal)
    for bank in banks:
        if _bak_path(bank).exists() or not bank.exists():
            raise Failure("io", "sound cleanup already replaced a bank")
    _cleanup_prepared(banks)
    _remove_file(journal_path)
    return True


def _write_marker(data):
    path = Path(data) / AUDIO_MARKER
    if path.exists() and is_linkish(path):
        raise Failure("unsafe", "refusing a link or junction")
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("44100\n")
        _fsync(handle)
    os.replace(temporary, path)


def apply_sounds(root, control=None, hook=None, free_space=None, game_running=False):
    if game_running:
        raise Failure("running", "the game is running")
    root = Path(root)
    if immutable_source(root):
        raise Failure("immutable", "refusing an immutable source tree")
    data = install_data(root)
    if recover_for_launch(root, hook):
        return {"freed": 0, "resumed": True}
    journal = _read_journal(_journal_path(data))
    if journal and journal.get("state") == "prepared":
        _require_journal(journal)
        banks = _banks_from_journal(root, data, journal)
        loose = _loose_from_journal(root, journal)
        return _commit_sounds(root, data, banks, control, hook, game_running, planned_bytes=None, loose=loose)
    for bank in sound_banks(data):
        if _bak_path(bank).exists():
            continue
        for extra in (_next_path(bank), _receipt_path(bank)):
            if extra.exists() and not is_linkish(extra):
                extra.unlink()
    planned = plan_sounds(root)
    if not planned["banks"] and not planned["loose"]:
        if not planned["unique"] and planned["had_banks"]:
            _write_marker(data)
        return {"freed": 0, "resumed": False, "unique": planned["unique"]}
    needed = sum(item["new_size"] for item in planned["banks"]) + (1 << 20)
    free = (free_space or _free_space)(data)
    if free < needed:
        raise Failure("space", "not enough free space")
    paths = [item["path"] for item in planned["banks"]] + planned["loose"]
    _check_idle(paths, game_running)
    for item in planned["banks"]:
        require_inside(root, item["path"])
    for file in planned["loose"]:
        require_inside(root, file)
    total = sum(item.size for bank in planned["banks"] for _rel, item, _node in archive_files(bank["tree"])
                if id(item) not in bank["drop"])
    done = [0]
    built = []
    partial = []
    try:
        for bank in planned["banks"]:
            dest = _next_path(bank["path"])
            partial.append(dest)
            if dest.exists():
                _remove_file(dest)
            kept, hashes, _size = write_replacement(bank["path"], bank["tree"], bank["drop"], dest, control, done, total)
            digest = _verify_replacement(bank["path"], bank["tree"], dest, bank["drop"], kept, hashes)
            _write_receipt(bank["path"], digest, dest.stat().st_size)
            built.append(bank["path"])
            if hook:
                hook("next-validated", bank["path"])
        _write_journal(_journal_path(data), "prepared", [item["path"] for item in planned["banks"]], planned["loose"], root)
    except BaseException:
        if not _journal_path(data).exists():
            for dest in partial:
                if dest.exists() and not is_linkish(dest):
                    dest.unlink()
            _cleanup_prepared(built)
        raise
    result = _commit_sounds(root, data, [item["path"] for item in planned["banks"]], control, hook, game_running,
                            planned_bytes=planned["bytes"], loose=planned["loose"])
    result["unique"] = planned["unique"]
    return result


def _commit_sounds(root, data, banks, control, hook, game_running, planned_bytes, loose=None):
    loose = loose or []
    for bank in banks:
        receipt = _read_receipt(bank)
        nxt = _next_path(bank)
        if receipt is None or not nxt.is_file() or is_linkish(nxt) or _file_hash(nxt) != receipt["sha256"]:
            raise Failure("malformed", "prepared sound archive failed its check")
        if int(receipt["size"]) != nxt.stat().st_size:
            raise Failure("malformed", "prepared sound archive failed its check")
    if control is not None and control():
        discard_audio(root) if _read_journal(_journal_path(data)) else _cleanup_prepared(banks)
        raise Cancelled()
    _check_idle(list(banks) + loose, game_running)
    if hook:
        hook("before-swap", banks)
    _write_journal(_journal_path(data), "swapping", banks, loose, root)
    for bank in banks:
        os.replace(bank, _bak_path(bank))
        if hook:
            hook("after-rename-away", bank)
        os.replace(_next_path(bank), bank)
    for file in loose:
        removed = Path(str(file) + ".port-bak")
        os.replace(file, removed)
    if hook:
        hook("after-swap", banks)
    for bank in banks:
        receipt = _read_receipt(bank)
        if _file_hash(bank) != receipt["sha256"] or int(receipt["size"]) != bank.stat().st_size:
            _restore_after_swap(banks, loose)
            _write_journal(_journal_path(data), "prepared", banks, loose, root)
            raise Failure("malformed", "replacement changed a retained sound")
    freed = 0
    for bank in banks:
        bak = _bak_path(bank)
        freed += bak.stat().st_size - bank.stat().st_size
    for file in loose:
        removed = Path(str(file) + ".port-bak")
        freed += removed.stat().st_size
    if planned_bytes is not None and freed != planned_bytes:
        # Directory shrinkage is included in both numbers. A mismatch means a
        # file changed between the plan and the swap. Restore before deleting
        # the originals.
        _restore_after_swap(banks, loose)
        _write_journal(_journal_path(data), "prepared", banks, loose, root)
        raise Failure("io", "sound files changed during removal")
    proofs = []
    for bank in banks:
        receipt = _read_receipt(bank)
        if receipt is None:
            raise Failure("malformed", "prepared sound archive failed its check")
        proofs.append((Path(bank).name, receipt["sha256"], int(receipt["size"])))
    _commit_verified(root, data, banks, loose, proofs, hook)
    return {"freed": freed, "resumed": False}


def _shader_journal(data):
    return Path(data) / SHADER_JOURNAL


def _recover_shaders(root, data):
    journal = _shader_journal(data)
    if not journal.is_file() or is_linkish(journal):
        return 0
    if "state=moved" not in journal.read_text(encoding="utf-8"):
        return 0
    holding = cache_dir(root) / ".port-removed"
    freed = 0
    if holding.exists():
        if is_linkish(holding) or not holding.is_dir():
            raise Failure("unsafe", "refusing a link or junction")
        for entry in list(holding.iterdir()):
            if is_linkish(entry) or not entry.is_file():
                raise Failure("unsafe", "refusing a link or junction")
            freed += entry.stat().st_size
            entry.unlink()
        try:
            holding.rmdir()
        except OSError:
            pass
    _remove_file(journal)
    return freed


def apply_shaders(root, app_files=None, control=None, game_running=False):
    if game_running:
        raise Failure("running", "the game is running")
    root = Path(root)
    if immutable_source(root):
        raise Failure("immutable", "refusing an immutable source tree")
    data = install_data(root)
    recovered = _recover_shaders(root, data)
    planned = plan_shaders(root, app_files)
    files = planned["files"]
    if not files:
        return {"freed": recovered}
    _check_idle(files, game_running)
    for file in files:
        require_inside(root if _under(root, file) else Path(app_files), file)
    holding = cache_dir(root) / ".port-removed"
    if holding.exists() and is_linkish(holding):
        raise Failure("unsafe", "refusing a link or junction")
    moved = []
    try:
        holding.mkdir(exist_ok=True)
        for index, file in enumerate(files):
            if control is not None and control():
                raise Cancelled()
            if _under(cache_dir(root), file):
                dest = holding / file.name
                os.replace(file, dest)
                moved.append((file, dest))
            else:
                moved.append((file, None))
            if control is not None and hasattr(control, "progress"):
                control.progress(index + 1, len(files))
        _shader_journal(data).write_text("version=1\nstate=moved\n", encoding="utf-8")
        freed = 0
        for original, dest in moved:
            target = dest if dest is not None else original
            if is_linkish(target):
                raise Failure("unsafe", "refusing a link or junction")
            freed += target.stat().st_size
            target.unlink()
        if holding.exists():
            try:
                holding.rmdir()
            except OSError:
                pass
        _remove_file(_shader_journal(data))
        return {"freed": freed + recovered}
    except BaseException:
        for original, dest in moved:
            if dest is not None and dest.exists() and not original.exists():
                os.replace(dest, original)
        if holding.exists():
            try:
                holding.rmdir()
            except OSError:
                pass
        if _shader_journal(data).exists():
            _remove_file(_shader_journal(data))
        raise


def _under(root, path):
    text = _norm(path)
    root_text = _norm(root)
    return text == root_text or text.startswith(root_text + "/")


def high_audio_only(root):
    try:
        data = install_data(root)
    except Failure:
        return False
    marker = data / AUDIO_MARKER
    return (marker.is_file() and not is_linkish(marker)) or without_low_sounds(Path(root), data)


def without_low_sounds(root, data):
    """A bank or the loose folder has #44.ogg sounds and no #22.ogg (data published without them)."""
    if (data / AUDIO_JOURNAL).exists():
        return False   # an unfinished cleanup can still be rolled back
    try:
        sources = []
        for bank in sound_banks(data):
            try:
                sources.append([name for name, _item, _node in archive_files(parse_container(bank)[0])])
            except Failure:
                continue   # a damaged bank proves nothing
        for folder in _loose_roots(root, data):
            sources.append([path.name for path in folder.rglob("*")])
    except (Failure, OSError):
        return False
    for names in sources:
        lowered = [name.lower() for name in names]
        if any(name.endswith("#44.ogg") for name in lowered) and not any(name.endswith("#22.ogg") for name in lowered):
            return True
    return False


def clamp_sound_rate(rate, high_audio):
    resolved = 22 if rate < 33 else 44
    return 44 if high_audio else resolved


def plan_report(root, app_files=None):
    sounds = plan_sounds(root)
    shaders = plan_shaders(root, app_files)
    return {
        "sounds_reclaimable": sounds["bytes"],
        "sounds_files": sounds["files"],
        "sounds_unique": len(sounds["unique"]),
        "unique_names": sounds["unique"],
        "shaders_reclaimable": shaders["bytes"],
        "shader_files": [item.name for item in shaders["files"]],
        "high_audio": sounds["high_audio"],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("plan", "sounds", "shaders", "recover", "discard"))
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--app-files", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "plan" or (args.action in ("sounds", "shaders") and not args.apply):
            report = plan_report(args.game, args.app_files)
            print("sounds_reclaimable: %d" % report["sounds_reclaimable"])
            print("sounds_files: %d" % report["sounds_files"])
            print("sounds_unique: %d" % report["sounds_unique"])
            for name in report["unique_names"]:
                print("unique: %s" % name)
            print("shaders_reclaimable: %d" % report["shaders_reclaimable"])
            for name in report["shader_files"]:
                print("shader: %s" % name)
            print("high_audio: %s" % ("yes" if report["high_audio"] else "no"))
            return 0
        if args.action == "recover":
            print("recovered: %s" % ("yes" if recover_for_launch(args.game) else "no"))
            return 0
        if args.action == "discard":
            discard_audio(args.game)
            return 0
        if args.action == "sounds":
            result = apply_sounds(args.game)
        else:
            result = apply_shaders(args.game, args.app_files)
        print("freed: %d" % result["freed"])
        return 0
    except Failure as exc:
        print("error: %s" % exc.code, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
