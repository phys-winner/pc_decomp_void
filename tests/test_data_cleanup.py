"""Fixtures and a read-only measurement of the real sound banks and shader caches."""
import hashlib
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import data_cleanup as dc

SOURCES = (
    Path(r"D:/!!!to_upload/the void/work-russian"),
    Path(r"D:/!!!to_upload/the void/work-polish"),
)


def _file(name, payload, **meta):
    item = dc.VFile(name, len(payload), 0, meta.get("u3", 11), meta.get("zero", 0),
                    meta.get("u1", 22), meta.get("u2", 33))
    item.payload = payload
    return item


def _pack(path, root):
    files = [item for _name, item, _node in dc.archive_files(root)]
    directory = dc.directory_bytes(root)
    offset = len(directory)
    blobs = []
    for item in files:
        blob = item.payload
        item.size = len(blob)
        item.offset = offset
        blobs.append(blob)
        offset += len(blob)
    directory = dc.directory_bytes(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.write(directory)
        for blob in blobs:
            handle.write(blob)


def _install(folder):
    data = folder / "data"
    data.mkdir(parents=True)
    (data / "info.xml").write_text("<Info><Game EngTitle=\"Turgor\" /></Info>", encoding="utf-8")
    return data


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="data-cleanup-", dir=ROOT / "build")
        self.root = Path(self._tmp.name) / "game"
        self.data = _install(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _sample_bank(self, name="Sounds.vfs"):
        root = dc.VDir("")
        root.files.append(_file("physics.xml", b"<physics/>"))
        root.files.append(_file("ui#22.ogg", b"low-ui"))
        root.files.append(_file("ui#44.ogg", b"high-ui-bytes"))
        root.files.append(_file("only#22.ogg", b"unique-low"))
        root.files.append(_file("Foo#22.ogg", b"low-foo"))
        root.files.append(_file("foo#44.ogg", b"HIGH-FOO"))
        nested = dc.VDir("voices")
        nested.files.append(_file("line#22.ogg", b"low-line"))
        nested.files.append(_file("line#44.ogg", b"high-line"))
        nested.files.append(_file("note.txt", b"keep-note"))
        empty = dc.VDir("empty")
        root.dirs.extend((nested, empty))
        _pack(self.data / name, root)
        return root

    def test_paired_unique_metadata_and_hashes(self):
        self._sample_bank()
        before = {item.name: item.meta() for _n, item, _d in dc.archive_files(dc.parse_container(self.data / "Sounds.vfs")[0])}
        plan = dc.plan_sounds(self.root)
        self.assertEqual(plan["files"], 3)
        self.assertEqual([name.lower() for name in plan["unique"]], ["only#22.ogg"])
        original = _sha(self.data / "Sounds.vfs")
        result = dc.apply_sounds(self.root)
        self.assertGreater(result["freed"], 0)
        self.assertEqual(result["freed"], plan["bytes"])
        tree, end = dc.parse_container(self.data / "Sounds.vfs")
        names = [item[0] for item in dc.archive_files(tree)]
        self.assertEqual(names, ["physics.xml", "ui#44.ogg", "only#22.ogg", "foo#44.ogg",
                                 "voices\\line#44.ogg", "voices\\note.txt"])
        self.assertEqual([child.name for child in tree.dirs], ["voices", "empty"])
        self.assertEqual(tree.dirs[1].files, [])
        parsed = {item.name: item for _n, item, _d in dc.archive_files(tree)}
        self.assertEqual(parsed["ui#44.ogg"].meta(), before["ui#44.ogg"])
        self.assertEqual(parsed["physics.xml"].meta(), before["physics.xml"])
        payload = self.data.joinpath("Sounds.vfs").read_bytes()
        self.assertEqual(payload[parsed["ui#44.ogg"].offset:parsed["ui#44.ogg"].offset + parsed["ui#44.ogg"].size], b"high-ui-bytes")
        self.assertEqual(payload[parsed["foo#44.ogg"].offset:parsed["foo#44.ogg"].offset + parsed["foo#44.ogg"].size], b"HIGH-FOO")
        self.assertTrue((self.data / dc.AUDIO_MARKER).read_text(encoding="utf-8").startswith("44100"))
        self.assertNotEqual(_sha(self.data / "Sounds.vfs"), original)
        again = dc.plan_sounds(self.root)
        self.assertEqual(again["bytes"], 0)
        self.assertEqual([name.lower() for name in again["unique"]], ["only#22.ogg"])

    def test_numbered_bank_and_loose_override(self):
        bank = dc.VDir("")
        bank.files.append(_file("from-number#22.ogg", b"low-number"))
        bank.files.append(_file("from-loose#22.ogg", b"low-loose"))
        bank.files.append(_file("stay#44.ogg", b"high-stay"))
        _pack(self.data / "Sounds.vfs", bank)
        numbered = dc.VDir("")
        numbered.files.append(_file("from-number#44.ogg", b"high-number"))
        numbered.files.append(_file("extra#22.ogg", b"unique-number"))
        _pack(self.data / "sounds.001.vfs", numbered)
        loose = self.data / "Sounds"
        loose.mkdir()
        (loose / "from-loose#44.ogg").write_bytes(b"high-loose")
        override = self.data / "overrides" / "Sounds"
        override.mkdir(parents=True)
        (override / "from-loose#22.ogg").write_bytes(b"override-low")
        (override / "from-loose#44.ogg").write_bytes(b"override-high")
        plan = dc.plan_sounds(self.root)
        self.assertIn("extra#22.ogg", plan["unique"])
        self.assertGreaterEqual(plan["files"], 3)
        dc.apply_sounds(self.root)
        main, _ = dc.parse_container(self.data / "Sounds.vfs")
        other, _ = dc.parse_container(self.data / "sounds.001.vfs")
        self.assertEqual([item[0] for item in dc.archive_files(main)], ["stay#44.ogg"])
        self.assertEqual([item[0] for item in dc.archive_files(other)], ["from-number#44.ogg", "extra#22.ogg"])
        self.assertFalse((override / "from-loose#22.ogg").exists())
        self.assertEqual((override / "from-loose#44.ogg").read_bytes(), b"override-high")
        self.assertEqual((loose / "from-loose#44.ogg").read_bytes(), b"high-loose")

    def test_effects_archive_and_non_ogg_are_kept(self):
        bank = dc.VDir("")
        bank.files.append(_file("keep#22.txt", b"not-audio"))
        bank.files.append(_file("keep#22.txt#44.ogg", b"odd"))
        _pack(self.data / "Sounds.vfs", bank)
        effects = self.data / "Effects.vfs"
        _pack(effects, bank)
        before = effects.read_bytes()
        plan = dc.plan_sounds(self.root)
        self.assertEqual(plan["files"], 0)
        self.assertEqual(plan["unique"], [])
        dc.apply_sounds(self.root)
        self.assertEqual(effects.read_bytes(), before)
        names = [item[0] for item in dc.archive_files(dc.parse_container(self.data / "Sounds.vfs")[0])]
        self.assertEqual(names, ["keep#22.txt", "keep#22.txt#44.ogg"])

    def test_truncated_and_overlap_refuse(self):
        self._sample_bank()
        target = self.data / "Sounds.vfs"
        original = target.read_bytes()
        target.write_bytes(original[:20])
        with self.assertRaises(dc.Failure) as raised:
            dc.plan_sounds(self.root)
        self.assertEqual(raised.exception.code, "malformed")
        self.assertEqual(target.read_bytes(), original[:20])
        target.write_bytes(original)
        tree, _ = dc.parse_container(target)
        files = [item for _n, item, _d in dc.archive_files(tree)]
        files[0].offset = files[1].offset
        files[0].size = files[1].size + 1
        # Rebuild a container whose retained files overlap and both stay.
        root = dc.VDir("")
        root.files.append(_file("a.bin", b"abcdef"))
        root.files.append(_file("b.bin", b"cdef"))
        root.files.append(_file("tone#22.ogg", b"low"))
        root.files.append(_file("tone#44.ogg", b"high"))
        _pack(target, root)
        tree, _end = dc.parse_container(target)
        tree.files[1].offset = tree.files[0].offset + 2
        tree.files[1].size = 4
        payloads = target.read_bytes()[_end:]
        target.write_bytes(dc.directory_bytes(tree) + payloads)
        with self.assertRaises(dc.Failure) as raised:
            dc.plan_sounds(self.root)
        self.assertEqual(raised.exception.code, "malformed")

    def test_cancel_and_crash_recovery(self):
        self._sample_bank()
        target = self.data / "Sounds.vfs"
        original = _sha(target)

        class Stop:
            def __init__(self):
                self.seen = 0
            def __call__(self):
                return self.seen > 0
            def progress(self, done, total):
                self.seen += 1

        with self.assertRaises(dc.Cancelled):
            dc.apply_sounds(self.root, control=Stop())
        self.assertEqual(_sha(target), original)
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())

        def crash(phase, _detail):
            if phase == "after-rename-away":
                raise RuntimeError("interrupted")

        with self.assertRaises(RuntimeError):
            dc.apply_sounds(self.root, hook=crash)
        self.assertFalse(target.exists())
        self.assertTrue(dc._bak_path(target).exists())
        resumed = dc.apply_sounds(self.root)
        self.assertTrue(resumed["resumed"])
        self.assertTrue(target.exists())
        self.assertFalse(dc._bak_path(target).exists())
        names = [item[0] for item in dc.archive_files(dc.parse_container(target)[0])]
        self.assertIn("only#22.ogg", names)
        self.assertNotIn("ui#22.ogg", names)
        self.assertTrue((self.data / dc.AUDIO_MARKER).is_file())

    def test_space_running_and_prepared_discard(self):
        self._sample_bank()
        target = self.data / "Sounds.vfs"
        original = target.read_bytes()
        with self.assertRaises(dc.Failure) as raised:
            dc.apply_sounds(self.root, free_space=lambda _path: 0)
        self.assertEqual(raised.exception.code, "space")
        with self.assertRaises(dc.Failure) as raised:
            dc.apply_sounds(self.root, game_running=True)
        self.assertEqual(raised.exception.code, "running")
        self.assertEqual(target.read_bytes(), original)

        def pause(phase, _detail):
            if phase == "before-swap":
                raise RuntimeError("pause")

        with self.assertRaises(RuntimeError):
            dc.apply_sounds(self.root, hook=pause)
        self.assertEqual(target.read_bytes(), original)
        self.assertTrue(dc._next_path(target).is_file())
        self.assertTrue(dc.discard_audio(self.root))
        self.assertFalse(dc._next_path(target).exists())
        self.assertEqual(target.read_bytes(), original)

    def test_junction_and_symlink_are_refused(self):
        if os.name != "nt":
            self.skipTest("junctions are a Windows reparse")
        import _winapi
        outside = Path(self._tmp.name) / "outside"
        outside.mkdir()
        secret = outside / "secret.ogg"
        secret.write_bytes(b"do-not-touch")
        (self.root / "Void").mkdir()
        linked = self.root / "external"
        _winapi.CreateJunction(str(outside), str(linked))
        with self.assertRaises(dc.Failure):
            dc.require_inside(self.root, linked / "secret.ogg")
        self.assertEqual(secret.read_bytes(), b"do-not-touch")
        cache = self.root / "Void" / "Cache"
        _winapi.CreateJunction(str(outside), str(cache))
        (outside / "effects20.dat").write_bytes(b"linked-cache")
        self.assertEqual(dc.plan_shaders(self.root)["bytes"], 0)
        self.assertEqual((outside / "effects20.dat").read_bytes(), b"linked-cache")

    def test_shader_allowlist_and_retired_outputs(self):
        cache = self.root / "Void" / "Cache"
        cache.mkdir(parents=True)
        kept = {"effects30.dat": b"sm3", "effects30.hdr": b"h", "custom.dat": b"c", "vs3_0.db": b"vs",
                "ps3_0.db": b"ps", "mod.shader": b"mod", "effects20.dat.backup": b"backup"}
        for name, payload in kept.items():
            (cache / name).write_bytes(payload)
        (cache / "effects20.dat").write_bytes(b"sm2-dat")
        (cache / "EFFECTS20.HDR").write_bytes(b"sm2-hdr")
        app = Path(self._tmp.name) / "app"
        packaged = app / "shadercache"
        packaged.mkdir(parents=True)
        (packaged / "0123456789abcdef.bin").write_bytes(b"answer")
        (packaged / "notes.txt").write_bytes(b"keep")
        (app / "shaderpack.bin").write_bytes(b"pack")
        (app / "shaderlearned").mkdir()
        (app / "shaderlearned" / "0123456789abcdef.bin").write_bytes(b"learned")
        self.assertEqual([item.name.lower() for item in dc.plan_shaders(self.root, app)["files"]],
                         ["effects20.dat", "effects20.hdr"])
        (app / dc.RETIRED_MARKER).write_text(
            "shaderpack.bin\nshadercache/[0-9a-f]{16}.bin\nshadercache/not-a-real-rule\n", encoding="utf-8")
        names = sorted(item.name for item in dc.plan_shaders(self.root, app)["files"])
        self.assertEqual(names, ["0123456789abcdef.bin", "EFFECTS20.HDR", "effects20.dat", "shaderpack.bin"])
        freed = dc.apply_shaders(self.root, app)["freed"]
        self.assertEqual(freed, len(b"sm2-dat") + len(b"sm2-hdr") + len(b"answer") + len(b"pack"))
        for name, payload in kept.items():
            self.assertEqual((cache / name).read_bytes(), payload, name)
        self.assertEqual((packaged / "notes.txt").read_bytes(), b"keep")
        self.assertEqual((app / "shaderlearned" / "0123456789abcdef.bin").read_bytes(), b"learned")
        self.assertFalse((cache / "effects20.dat").exists())

    def test_shader_cancel_restores(self):
        cache = self.root / "Void" / "Cache"
        cache.mkdir(parents=True)
        (cache / "effects20.dat").write_bytes(b"sm2")
        (cache / "effects30.dat").write_bytes(b"sm3")

        class Stop:
            def __call__(self):
                return True
            def progress(self, done, total):
                pass

        with self.assertRaises(dc.Cancelled):
            dc.apply_shaders(self.root, control=Stop())
        self.assertEqual((cache / "effects20.dat").read_bytes(), b"sm2")
        self.assertEqual((cache / "effects30.dat").read_bytes(), b"sm3")

    def _reset(self):
        if self.root.exists():
            shutil.rmtree(self.root)
        self.data = _install(self.root)

    def _two_bank_fixture(self):
        self._reset()
        main = dc.VDir("")
        main.files.append(_file("tone#22.ogg", b"low-tone"))
        main.files.append(_file("tone#44.ogg", b"high-tone"))
        main.files.append(_file("keep.txt", b"keep"))
        _pack(self.data / "Sounds.vfs", main)
        numbered = dc.VDir("")
        numbered.files.append(_file("bell#22.ogg", b"low-bell"))
        numbered.files.append(_file("bell#44.ogg", b"high-bell"))
        _pack(self.data / "sounds.001.vfs", numbered)
        loose = self.data / "Sounds"
        loose.mkdir()
        (loose / "wind#22.ogg").write_bytes(b"low-wind")
        (loose / "wind#44.ogg").write_bytes(b"high-wind")
        originals = {
            self.data / "Sounds.vfs": (self.data / "Sounds.vfs").read_bytes(),
            self.data / "sounds.001.vfs": (self.data / "sounds.001.vfs").read_bytes(),
        }
        return originals

    def _assert_pruned(self):
        main, _end = dc.parse_container(self.data / "Sounds.vfs")
        other, _end = dc.parse_container(self.data / "sounds.001.vfs")
        main_files = {item.name: item for _name, item, _node in dc.archive_files(main)}
        other_files = {item.name: item for _name, item, _node in dc.archive_files(other)}
        self.assertEqual(set(main_files), {"tone#44.ogg", "keep.txt"})
        self.assertEqual(set(other_files), {"bell#44.ogg"})
        main_bytes = (self.data / "Sounds.vfs").read_bytes()
        other_bytes = (self.data / "sounds.001.vfs").read_bytes()
        tone = main_files["tone#44.ogg"]
        bell = other_files["bell#44.ogg"]
        self.assertEqual(main_bytes[tone.offset:tone.offset + tone.size], b"high-tone")
        self.assertEqual(other_bytes[bell.offset:bell.offset + bell.size], b"high-bell")
        self.assertFalse((self.data / "Sounds" / "wind#22.ogg").exists())
        self.assertEqual((self.data / "Sounds" / "wind#44.ogg").read_bytes(), b"high-wind")
        self.assertTrue(dc.high_audio_only(self.root))
        self.assertEqual(dc.clamp_sound_rate(22, True), 44)
        self.assertFalse((self.data / dc.AUDIO_JOURNAL).exists())
        self.assertFalse(list(self.data.glob("*.port-bak")))
        self.assertFalse(list(self.data.glob("*.port-next")))

    def test_running_game_does_not_recover_pending_deletions(self):
        self._two_bank_fixture()

        def stop(name, _detail):
            if name == "after-swap":
                raise RuntimeError("crash")

        with self.assertRaises(RuntimeError):
            dc.apply_sounds(self.root, hook=stop)
        journal = self.data / dc.AUDIO_JOURNAL
        before = journal.read_bytes()
        with self.assertRaises(dc.Failure) as raised:
            dc.apply_sounds(self.root, game_running=True)
        self.assertEqual(raised.exception.code, "running")
        self.assertEqual(journal.read_bytes(), before)
        self.assertTrue((self.data / "Sounds.vfs.port-bak").is_file())
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())

        holding = self.root / "Void/Cache/.port-removed"
        holding.mkdir(parents=True)
        removed = holding / "effects20.dat"
        removed.write_bytes(b"old shader")
        shader_journal = self.data / dc.SHADER_JOURNAL
        shader_journal.write_text("version=1\nstate=moved\n", encoding="utf-8")
        with self.assertRaises(dc.Failure) as raised:
            dc.apply_shaders(self.root, game_running=True)
        self.assertEqual(raised.exception.code, "running")
        self.assertTrue(shader_journal.is_file())
        self.assertEqual(removed.read_bytes(), b"old shader")

    def test_launch_recovers_interrupted_swaps(self):
        self._two_bank_fixture()
        (self.data / "Sounds.vfs").write_bytes(b"LP2C-truncated")
        self.assertFalse(dc.recover_for_launch(self.root))
        self.assertEqual((self.data / "Sounds.vfs").read_bytes(), b"LP2C-truncated")
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())

        def crash(stop_at):
            saved = self._two_bank_fixture()

            def hook(name, _detail):
                if name == "after-rename-away":
                    hook.banks += 1
                    if stop_at > 0 and hook.banks == stop_at:
                        raise RuntimeError("crash")
                if stop_at == 0 and name == "after-swap":
                    raise RuntimeError("crash")
                if stop_at == -1 and name == "before-swap":
                    raise RuntimeError("crash")

            hook.banks = 0
            with self.assertRaises(RuntimeError):
                dc.apply_sounds(self.root, hook=hook)
            return saved

        saved = crash(-1)
        journal_path = self.data / dc.AUDIO_JOURNAL
        journal = journal_path.read_text(encoding="utf-8")
        self.assertIn("version=3\n", journal)
        self.assertIn("state=prepared\n", journal)
        self.assertIn("loose=data/Sounds/wind#22.ogg\n", journal)
        self.assertNotIn("proof=", journal)
        self.assertNotIn("..", journal)
        journal_path.write_text(journal + "proof=Sounds.vfs " + ("0" * 64) + " 1\n", encoding="utf-8")
        with self.assertRaises(dc.Failure) as raised:
            dc.recover_for_launch(self.root)
        self.assertEqual(raised.exception.code, "malformed")
        self.assertEqual((self.data / "Sounds.vfs").read_bytes(), saved[self.data / "Sounds.vfs"])
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())
        journal_path.write_text(journal, encoding="utf-8")
        self.assertFalse(dc.recover_for_launch(self.root))
        self.assertEqual((self.data / "Sounds.vfs").read_bytes(), saved[self.data / "Sounds.vfs"])
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())
        self.assertFalse(dc.recover_for_launch(self.root))

        for stop_at in (1, 2, 0):
            crash(stop_at)
            journal_path = self.data / dc.AUDIO_JOURNAL
            self.assertFalse((self.data / dc.AUDIO_MARKER).exists())
            if stop_at == 1:
                text = journal_path.read_text(encoding="utf-8")
                self.assertIn("state=swapping\n", text)
                self.assertNotIn("proof=", text)
                self.assertFalse((self.data / "Sounds.vfs").exists())
                self.assertTrue((self.data / "Sounds.vfs.port-bak").is_file())
                bak = (self.data / "Sounds.vfs.port-bak").read_bytes()
                self.assertTrue((self.data / "sounds.001.vfs").is_file())
                self.assertTrue((self.data / "Sounds" / "wind#22.ogg").is_file())
                journal_path.write_text(text.replace("state=swapping\n", "state=committed\n"), encoding="utf-8")
                with self.assertRaises(dc.Failure) as raised:
                    dc.recover_for_launch(self.root)
                self.assertEqual(raised.exception.code, "malformed")
                self.assertFalse((self.data / "Sounds.vfs").exists())
                self.assertEqual((self.data / "Sounds.vfs.port-bak").read_bytes(), bak)
                self.assertTrue((self.data / "sounds.001.vfs").is_file())
                self.assertEqual((self.data / "Sounds" / "wind#22.ogg").read_bytes(), b"low-wind")
                self.assertFalse((self.data / dc.AUDIO_MARKER).exists())
                journal_path.write_text(text, encoding="utf-8")
            self.assertTrue(dc.recover_for_launch(self.root))
            self._assert_pruned()
            self.assertFalse(dc.recover_for_launch(self.root))

        saved = crash(1)
        (self.data / "Sounds.vfs.port-next").unlink()
        self.assertFalse(dc.recover_for_launch(self.root))
        self.assertEqual((self.data / "Sounds.vfs").read_bytes(), saved[self.data / "Sounds.vfs"])
        self.assertEqual((self.data / "sounds.001.vfs").read_bytes(), saved[self.data / "sounds.001.vfs"])
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())
        self.assertFalse(dc.high_audio_only(self.root))
        self.assertEqual(dc.clamp_sound_rate(22, dc.high_audio_only(self.root)), 22)
        main_names = [item[0] for item in dc.archive_files(dc.parse_container(self.data / "Sounds.vfs")[0])]
        other_names = [item[0] for item in dc.archive_files(dc.parse_container(self.data / "sounds.001.vfs")[0])]
        self.assertIn("tone#22.ogg", main_names)
        self.assertIn("bell#22.ogg", other_names)
        self.assertEqual((self.data / "Sounds" / "wind#22.ogg").read_bytes(), b"low-wind")
        self.assertFalse(dc.recover_for_launch(self.root))

    def test_corrupt_and_linked_journals_are_refused(self):
        self._sample_bank()
        target = self.data / "Sounds.vfs"
        original = target.read_bytes()
        outside = Path(self._tmp.name) / "outside#22.ogg"
        outside.write_bytes(b"keep")
        journal = self.data / dc.AUDIO_JOURNAL
        journal.write_text("version=1\nkind=audio\nstate=swapping\nbank=Sounds.vfs\n", encoding="utf-8")
        with self.assertRaises(dc.Failure) as raised:
            dc.recover_for_launch(self.root)
        self.assertEqual(raised.exception.code, "malformed")
        self.assertEqual(target.read_bytes(), original)
        journal.write_text("version=3\nkind=audio\nstate=swapping\nloose=../outside#22.ogg\n", encoding="utf-8")
        with self.assertRaises(dc.Failure) as raised:
            dc.recover_for_launch(self.root)
        self.assertEqual(raised.exception.code, "malformed")
        self.assertEqual(outside.read_bytes(), b"keep")
        journal.write_text("version=3\nkind=audio\nstate=swapping\nloose=C:/Windows/note#22.ogg\n", encoding="utf-8")
        with self.assertRaises(dc.Failure):
            dc.recover_for_launch(self.root)
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())
        self.assertEqual(target.read_bytes(), original)
        if os.name == "nt":
            import _winapi
            linked_outside = Path(self._tmp.name) / "linked-sounds"
            linked_outside.mkdir()
            secret = linked_outside / "tone#22.ogg"
            secret.write_bytes(b"secret")
            sounds = self.data / "Sounds"
            _winapi.CreateJunction(str(linked_outside), str(sounds))
            journal.write_text("version=3\nkind=audio\nstate=swapping\nloose=data/Sounds/tone#22.ogg\n", encoding="utf-8")
            with self.assertRaises(dc.Failure) as raised:
                dc.recover_for_launch(self.root)
            self.assertEqual(raised.exception.code, "unsafe")
            self.assertEqual(secret.read_bytes(), b"secret")
            self.assertFalse((self.data / dc.AUDIO_MARKER).exists())

    def test_root_sounds_and_data_precedence(self):
        bank = dc.VDir("")
        bank.files.append(_file("tone#22.ogg", b"low"))
        bank.files.append(_file("only#22.ogg", b"unique"))
        _pack(self.data / "Sounds.vfs", bank)
        root_sounds = self.root / "SOUNDS"
        root_sounds.mkdir()
        (root_sounds / "tone#44.ogg").write_bytes(b"high")
        (root_sounds / "wind#22.ogg").write_bytes(b"low-wind")
        (root_sounds / "wind#44.ogg").write_bytes(b"high-wind")
        seen = {}

        def pause(phase, _detail):
            if phase == "before-swap":
                seen["journal"] = (self.data / dc.AUDIO_JOURNAL).read_text(encoding="utf-8")
                raise RuntimeError("pause")

        with self.assertRaises(RuntimeError):
            dc.apply_sounds(self.root, hook=pause)
        self.assertIn("version=3\n", seen["journal"])
        self.assertIn("loose=SOUNDS/wind#22.ogg\n", seen["journal"])
        self.assertNotIn("data/SOUNDS", seen["journal"])
        self.assertFalse(dc.recover_for_launch(self.root))
        self.assertTrue((root_sounds / "wind#22.ogg").is_file())
        dc.apply_sounds(self.root)
        names = [item[0] for item in dc.archive_files(dc.parse_container(self.data / "Sounds.vfs")[0])]
        self.assertEqual(names, ["only#22.ogg"])
        self.assertFalse((root_sounds / "wind#22.ogg").exists())
        self.assertEqual((root_sounds / "wind#44.ogg").read_bytes(), b"high-wind")
        self.assertTrue(dc.high_audio_only(self.root))

        self._reset()
        bank = dc.VDir("")
        bank.files.append(_file("tone#22.ogg", b"low"))
        _pack(self.data / "Sounds.vfs", bank)
        data_sounds = self.data / "Sounds"
        data_sounds.mkdir()
        (data_sounds / "other#44.ogg").write_bytes(b"other")
        root_sounds = self.root / "SOUNDS"
        root_sounds.mkdir()
        (root_sounds / "tone#44.ogg").write_bytes(b"root-high")
        (root_sounds / "tone#22.ogg").write_bytes(b"root-low")
        plan = dc.plan_sounds(self.root)
        self.assertEqual(plan["files"], 0)
        self.assertIn("tone#22.ogg", [name.lower() for name in plan["unique"]])
        dc.apply_sounds(self.root)
        self.assertEqual((root_sounds / "tone#22.ogg").read_bytes(), b"root-low")
        self.assertEqual((root_sounds / "tone#44.ogg").read_bytes(), b"root-high")
        names = [item[0] for item in dc.archive_files(dc.parse_container(self.data / "Sounds.vfs")[0])]
        self.assertEqual(names, ["tone#22.ogg"])
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())

    def _stamp(self, path):
        path = Path(path)
        stat = path.stat()
        return (stat.st_mtime_ns, stat.st_size, path.read_bytes())

    def _apply_until_unlink(self, stop):
        real = dc._remove_file
        seen = []

        def wrapped(path):
            path = Path(path)
            existed = path.exists() or path.is_symlink()
            real(path)
            if existed:
                seen.append(path.name)
                if len(seen) == stop:
                    raise RuntimeError("unlink")

        dc._remove_file = wrapped
        try:
            with self.assertRaises(RuntimeError) as raised:
                dc.apply_sounds(self.root)
            self.assertEqual(str(raised.exception), "unlink")
        finally:
            dc._remove_file = real
        return seen

    def _assert_bank_kept(self, path, expected):
        tree, _end = dc.parse_container(path)
        found = {}
        for name, item, _node in dc.archive_files(tree):
            payload = path.read_bytes()[item.offset:item.offset + item.size]
            found[name] = (item.meta(), payload)
        self.assertEqual(found, expected)

    def _finish_tail(self, stop, total, kept, bank_meta):
        if stop < total:
            self.assertTrue((self.data / dc.AUDIO_JOURNAL).is_file())
            self.assertTrue(dc.recover_for_launch(self.root))
        else:
            self.assertFalse((self.data / dc.AUDIO_JOURNAL).exists())
            self.assertFalse(dc.recover_for_launch(self.root))
        self.assertFalse(dc.recover_for_launch(self.root))
        self.assertEqual((self.data / dc.AUDIO_MARKER).read_bytes(), b"44100\n")
        self.assertFalse(list(self.data.rglob("*.port-bak")))
        self.assertFalse(list(self.data.rglob("*.port-receipt")))
        self.assertFalse(list(self.data.rglob("*.port-next")))
        self.assertFalse((self.data / dc.AUDIO_JOURNAL).exists())
        for path, stamp in kept.items():
            self.assertEqual(self._stamp(path), stamp, str(path))
        for path, meta in bank_meta.items():
            self._assert_bank_kept(path, meta)
        self.assertTrue(dc.high_audio_only(self.root))

    def test_commit_tail_unlink_boundaries(self):
        bank_order = [
            "Sounds.vfs.port-bak", "Sounds.vfs.port-receipt",
            "sounds.001.vfs.port-bak", "sounds.001.vfs.port-receipt",
            "wind#22.ogg.port-bak", dc.AUDIO_JOURNAL,
        ]
        for preexisting in (False, True):
            for stop in range(1, len(bank_order) + 1):
                originals = self._two_bank_fixture()
                (self.data / "Sounds" / "keep-note.txt").write_bytes(b"leave-me")
                marker = self.data / dc.AUDIO_MARKER
                if preexisting:
                    marker.write_bytes(b"44100\n")
                kept = {
                    self.data / "Sounds" / "wind#44.ogg": self._stamp(self.data / "Sounds" / "wind#44.ogg"),
                    self.data / "Sounds" / "keep-note.txt": self._stamp(self.data / "Sounds" / "keep-note.txt"),
                    self.data / "info.xml": self._stamp(self.data / "info.xml"),
                }
                if preexisting:
                    kept[marker] = self._stamp(marker)
                bank_meta = {
                    self.data / "Sounds.vfs": {
                        "tone#44.ogg": ((11, 0, 22, 33), b"high-tone"),
                        "keep.txt": ((11, 0, 22, 33), b"keep"),
                    },
                    self.data / "sounds.001.vfs": {
                        "bell#44.ogg": ((11, 0, 22, 33), b"high-bell"),
                    },
                }
                seen = self._apply_until_unlink(stop)
                self.assertEqual(seen, bank_order[:stop])
                journal = self.data / dc.AUDIO_JOURNAL
                if stop < len(bank_order):
                    text = journal.read_text(encoding="utf-8")
                    self.assertIn("version=3\n", text)
                    self.assertIn("state=committed\n", text)
                    self.assertNotIn("state=swapping\n", text)
                    for path in (self.data / "Sounds.vfs", self.data / "sounds.001.vfs"):
                        self.assertIn("proof=%s %s %d\n" % (path.name, _sha(path), path.stat().st_size), text)
                    self.assertFalse((self.data / "Sounds" / "wind#22.ogg").exists())
                self.assertEqual((self.data / "Sounds.vfs").read_bytes() == originals[self.data / "Sounds.vfs"], False)
                self._finish_tail(stop, len(bank_order), kept, bank_meta)
                self.assertFalse((self.data / "Sounds" / "wind#22.ogg").exists())
                self.assertFalse((self.data / "Sounds" / "wind#22.ogg.port-bak").exists())

        bank_only = bank_order[:4] + [dc.AUDIO_JOURNAL]
        for stop in range(1, len(bank_only) + 1):
            self._two_bank_fixture()
            shutil.rmtree(self.data / "Sounds")
            kept = {self.data / "info.xml": self._stamp(self.data / "info.xml")}
            bank_meta = {
                self.data / "Sounds.vfs": {
                    "tone#44.ogg": ((11, 0, 22, 33), b"high-tone"),
                    "keep.txt": ((11, 0, 22, 33), b"keep"),
                },
                self.data / "sounds.001.vfs": {
                    "bell#44.ogg": ((11, 0, 22, 33), b"high-bell"),
                },
            }
            seen = self._apply_until_unlink(stop)
            self.assertEqual(seen, bank_only[:stop])
            if stop == 1:
                text = (self.data / dc.AUDIO_JOURNAL).read_text(encoding="utf-8")
                self.assertNotIn("loose=", text)
                self.assertIn("proof=Sounds.vfs ", text)
                self.assertIn("proof=sounds.001.vfs ", text)
            self._finish_tail(stop, len(bank_only), kept, bank_meta)

        loose_order = ["wind#22.ogg.port-bak", dc.AUDIO_JOURNAL]
        for stop in range(1, len(loose_order) + 1):
            self._reset()
            sounds = self.root / "SOUNDS"
            sounds.mkdir()
            (sounds / "wind#22.ogg").write_bytes(b"low-wind")
            (sounds / "wind#44.ogg").write_bytes(b"high-wind")
            (sounds / "note.txt").write_bytes(b"overlay-note")
            kept = {
                sounds / "wind#44.ogg": self._stamp(sounds / "wind#44.ogg"),
                sounds / "note.txt": self._stamp(sounds / "note.txt"),
                self.data / "info.xml": self._stamp(self.data / "info.xml"),
            }
            seen = self._apply_until_unlink(stop)
            self.assertEqual(seen, loose_order[:stop])
            if stop < len(loose_order):
                text = (self.data / dc.AUDIO_JOURNAL).read_text(encoding="utf-8")
                self.assertIn("version=3\n", text)
                self.assertIn("state=committed\n", text)
                self.assertIn("loose=SOUNDS/wind#22.ogg\n", text)
                self.assertNotIn("proof=", text)
                self.assertNotIn("bank=", text)
            self._finish_tail(stop, len(loose_order), kept, {})
            self.assertFalse((sounds / "wind#22.ogg").exists())
            self.assertFalse((sounds / "wind#22.ogg.port-bak").exists())
            self.assertEqual((sounds / "wind#44.ogg").read_bytes(), b"high-wind")

        self._two_bank_fixture()
        seen = self._apply_until_unlink(1)
        self.assertEqual(seen, ["Sounds.vfs.port-bak"])
        self.assertTrue((self.data / "Sounds.vfs.port-receipt").is_file())
        self.assertTrue((self.data / "sounds.001.vfs.port-bak").is_file())
        real = dc._remove_file
        seen = []

        def wrapped(path):
            path = Path(path)
            existed = path.exists() or path.is_symlink()
            real(path)
            if existed:
                seen.append(path.name)
                if len(seen) == 1:
                    raise RuntimeError("recover-unlink")

        dc._remove_file = wrapped
        try:
            with self.assertRaises(RuntimeError) as raised:
                dc.recover_for_launch(self.root)
            self.assertEqual(str(raised.exception), "recover-unlink")
        finally:
            dc._remove_file = real
        self.assertEqual(seen, ["Sounds.vfs.port-receipt"])
        self.assertTrue((self.data / dc.AUDIO_JOURNAL).is_file())
        self.assertIn("state=committed\n", (self.data / dc.AUDIO_JOURNAL).read_text(encoding="utf-8"))
        self.assertTrue(dc.recover_for_launch(self.root))
        self.assertFalse(dc.recover_for_launch(self.root))
        self._assert_pruned()

        originals = self._two_bank_fixture()

        def corrupt_proof(name, detail):
            if name != "committed":
                return
            text = Path(detail).read_text(encoding="utf-8")
            line = "proof=Sounds.vfs "
            at = text.index(line) + len(line)
            flipped = "1" if text[at] == "0" else "0"
            Path(detail).write_text(text[:at] + flipped + text[at + 1:], encoding="utf-8")
            raise RuntimeError("sealed")

        with self.assertRaises(RuntimeError):
            dc.apply_sounds(self.root, hook=corrupt_proof)
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())
        self.assertEqual((self.data / "Sounds.vfs.port-bak").read_bytes(), originals[self.data / "Sounds.vfs"])
        self.assertEqual((self.data / "sounds.001.vfs.port-bak").read_bytes(), originals[self.data / "sounds.001.vfs"])
        self.assertEqual((self.data / "Sounds" / "wind#22.ogg.port-bak").read_bytes(), b"low-wind")
        self.assertFalse((self.data / "Sounds" / "wind#22.ogg").exists())
        with self.assertRaises(dc.Failure) as raised:
            dc.recover_for_launch(self.root)
        self.assertEqual(raised.exception.code, "malformed")
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())
        self.assertEqual((self.data / "Sounds.vfs.port-bak").read_bytes(), originals[self.data / "Sounds.vfs"])
        self.assertEqual((self.data / "sounds.001.vfs.port-bak").read_bytes(), originals[self.data / "sounds.001.vfs"])
        self.assertEqual((self.data / "Sounds" / "wind#22.ogg.port-bak").read_bytes(), b"low-wind")
        self.assertTrue((self.data / dc.AUDIO_JOURNAL).is_file())
        main, _end = dc.parse_container(self.data / "Sounds.vfs")
        self.assertEqual({item[0] for item in dc.archive_files(main)}, {"tone#44.ogg", "keep.txt"})

        originals = self._two_bank_fixture()
        marker = self.data / dc.AUDIO_MARKER
        marker.write_bytes(b"44100\n")
        marker_stamp = self._stamp(marker)

        def corrupt_live(name, _detail):
            if name != "committed":
                return
            live = self.data / "Sounds.vfs"
            raw = bytearray(live.read_bytes())
            raw[-1] ^= 0x01
            live.write_bytes(raw)
            raise RuntimeError("sealed")

        with self.assertRaises(RuntimeError):
            dc.apply_sounds(self.root, hook=corrupt_live)
        with self.assertRaises(dc.Failure) as raised:
            dc.recover_for_launch(self.root)
        self.assertEqual(raised.exception.code, "malformed")
        self.assertEqual(self._stamp(marker), marker_stamp)
        self.assertEqual((self.data / "Sounds.vfs.port-bak").read_bytes(), originals[self.data / "Sounds.vfs"])
        self.assertTrue((self.data / "sounds.001.vfs.port-bak").is_file())
        self.assertTrue((self.data / dc.AUDIO_JOURNAL).is_file())

        self._two_bank_fixture()

        def truncate_journal(name, detail):
            if name != "committed":
                return
            Path(detail).write_bytes(b"version=3\nkind=audio\nstate=committed\nbank=Sou")
            raise RuntimeError("sealed")

        with self.assertRaises(RuntimeError):
            dc.apply_sounds(self.root, hook=truncate_journal)
        with self.assertRaises(dc.Failure) as raised:
            dc.recover_for_launch(self.root)
        self.assertEqual(raised.exception.code, "malformed")
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())
        self.assertTrue((self.data / "Sounds.vfs.port-bak").is_file())
        self.assertEqual((self.data / "Sounds" / "wind#22.ogg.port-bak").read_bytes(), b"low-wind")

        self._two_bank_fixture()

        def restore_loose(name, _detail):
            if name != "committed":
                return
            os.replace(self.data / "Sounds" / "wind#22.ogg.port-bak", self.data / "Sounds" / "wind#22.ogg")
            raise RuntimeError("sealed")

        with self.assertRaises(RuntimeError):
            dc.apply_sounds(self.root, hook=restore_loose)
        with self.assertRaises(dc.Failure) as raised:
            dc.recover_for_launch(self.root)
        self.assertEqual(raised.exception.code, "malformed")
        self.assertEqual((self.data / "Sounds" / "wind#22.ogg").read_bytes(), b"low-wind")
        self.assertFalse((self.data / dc.AUDIO_MARKER).exists())
        self.assertTrue((self.data / "Sounds.vfs.port-bak").is_file())

    def test_real_editions_are_read_only(self):
        missing = [path for path in SOURCES if not (path / "data" / "Sounds.vfs").is_file()]
        if missing:
            self.skipTest("original sound banks are not on this machine")
        stamps = {}
        for source in SOURCES:
            for relative in ("data/Sounds.vfs", "data/sounds.001.vfs", "data/Effects.vfs", "Void/Cache/effects20.dat",
                             "Void/Cache/effects30.dat", "Void/Cache/vs3_0.db"):
                file = source / relative
                if file.is_file():
                    stamps[file] = (file.stat().st_mtime_ns, file.stat().st_size)
        reports = []
        for source in SOURCES:
            report = dc.plan_report(source)
            reports.append((source.name, report))
            print("%s sounds_reclaimable=%d files=%d unique=%d shaders_reclaimable=%d shader_files=%d" % (
                source.name, report["sounds_reclaimable"], report["sounds_files"], report["sounds_unique"],
                report["shaders_reclaimable"], len(report["shader_files"])))
            self.assertEqual(report["sounds_unique"], 0)
            self.assertGreater(report["sounds_reclaimable"], 0)
            self.assertGreater(report["shaders_reclaimable"], 0)
            self.assertTrue(any(name.lower() == "effects20.dat" for name in report["shader_files"]))
            self.assertFalse(any(name.lower() in {"effects30.dat", "vs3_0.db", "custom.dat"} for name in report["shader_files"]))
        for source in SOURCES:
            with self.assertRaises(dc.Failure) as raised:
                dc.apply_sounds(source)
            self.assertEqual(raised.exception.code, "immutable")
            with self.assertRaises(dc.Failure) as raised:
                dc.apply_shaders(source)
            self.assertEqual(raised.exception.code, "immutable")
            with self.assertRaises(dc.Failure) as raised:
                dc.recover_for_launch(source)
            self.assertEqual(raised.exception.code, "immutable")
        for file, (mtime, size) in stamps.items():
            self.assertEqual(file.stat().st_mtime_ns, mtime)
            self.assertEqual(file.stat().st_size, size)
        self.assertEqual(dc.clamp_sound_rate(22, False), 22)
        self.assertEqual(dc.clamp_sound_rate(22, True), 44)
        self.assertEqual(dc.clamp_sound_rate(44, True), 44)

    def test_data_without_low_sounds_needs_no_marker(self):
        def bank(*names):
            root = dc.VDir("")
            root.files.extend(_file(name, name.encode()) for name in names)
            _pack(self.root / "data" / "Sounds.vfs", root)

        _install(self.root) if not (self.root / "data").is_dir() else None
        (self.root / "data/info.xml").write_text("<Info />", encoding="utf-8")
        bank("a#44.ogg", "physics.xml")
        self.assertFalse((self.root / "data" / dc.AUDIO_MARKER).exists())
        self.assertTrue(dc.high_audio_only(self.root))
        self.assertTrue(dc.plan_sounds(self.root)["high_audio"])
        bank("a#44.ogg", "a#22.ogg")
        self.assertFalse(dc.high_audio_only(self.root))
        (self.root / "SOUNDS").mkdir()
        (self.root / "SOUNDS/a#44.ogg").write_bytes(b"1")
        self.assertTrue(dc.high_audio_only(self.root))


if __name__ == "__main__":
    unittest.main(verbosity=2)
