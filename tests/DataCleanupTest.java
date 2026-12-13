package org.thevoid.port;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Fixtures for sound-bank and shader cleanup. Real editions are planned read-only. */
public final class DataCleanupTest {
    private static int checks;

    public static void main(String[] args) throws Exception {
        File build = new File("build");
        if (!build.isDirectory()) throw new IOException("build directory is missing");
        Path temp = Files.createTempDirectory(build.toPath(), "data-cleanup-java-");
        try {
            File root = new File(temp.toFile(), "game");
            paired(root);
            numbered(root);
            effects(root);
            truncated(root);
            zeroCounterpart(root);
            sharedRange(root);
            cancelAndCrash(root);
            spaceRunningDiscard(root);
            outsideSounds(root);
            launchRecovery(root);
            runningRecovery(root);
            commitTail(root);
            junction(temp.toFile(), root);
            inheritedLinks(temp.toFile(), root);
            appDataAlias();
            shaders(temp.toFile(), root);
            lock(root);
            withoutLow(root);
            rates(temp.toFile());
            realEditions();
        } finally {
            deleteTree(temp.toFile());
        }
        System.out.println("PASS " + checks);
    }

    private static DataCleanup.VDir bankOf(String... names) {
        DataCleanup.VDir top = new DataCleanup.VDir("");
        DataCleanup.VDir sub = new DataCleanup.VDir("voices");
        top.dirs.add(sub);
        for (String name : names)
            (name.startsWith("v") ? sub : top).files.add(DataCleanup.file(name, name.getBytes(StandardCharsets.UTF_8), 1, 0, 2, 3));
        return top;
    }

    /** Data published without 22 kHz sounds: no cleanup ran and no marker exists. */
    private static void withoutLow(File root) throws Exception {
        reset(root);
        File data = install(root);
        File bank = new File(data, "Sounds.vfs");
        DataCleanup.pack(bank, bankOf("a#44.ogg", "v#44.ogg", "physics.xml"));
        check(!new File(data, DataCleanup.AUDIO_MARKER).exists(), "no marker");
        check(DataCleanup.highAudioOnly(root), "bank without 22");
        check(DataCleanup.clampSoundRate(22, DataCleanup.highAudioOnly(root)) == 44, "low preference plays 44");
        DataCleanup.Report report = DataCleanup.plan(root, null);
        check(report.highAudio && report.soundBytes == 0 && report.soundFiles == 0, "nothing to clean");
        check(!new File(data, DataCleanup.AUDIO_MARKER).exists(), "detection writes nothing");

        DataCleanup.pack(bank, bankOf("a#44.ogg", "a#22.ogg"));
        check(!DataCleanup.highAudioOnly(root), "full bank");
        DataCleanup.pack(bank, bankOf("a#44.ogg", "v#44.ogg", "v#22.ogg"));
        check(!DataCleanup.highAudioOnly(root), "22 in a subfolder");
        DataCleanup.pack(bank, bankOf("physics.xml"));
        check(!DataCleanup.highAudioOnly(root), "no rated sounds");

        DataCleanup.pack(bank, bankOf("a#44.ogg", "a#22.ogg"));
        File loose = new File(root, "SOUNDS");
        check(loose.mkdirs(), "loose folder");
        Files.write(new File(loose, "a#44.ogg").toPath(), new byte[] {1});
        check(DataCleanup.highAudioOnly(root), "translation without 22 over a full bank");
        Files.write(new File(loose, "a#22.ogg").toPath(), new byte[] {1});
        check(!DataCleanup.highAudioOnly(root), "full translation over a full bank");
        DataCleanup.pack(bank, bankOf("a#44.ogg"));
        check(DataCleanup.highAudioOnly(root), "full translation over a bank without 22");

        byte[] whole = Files.readAllBytes(bank.toPath());
        Files.write(bank.toPath(), Arrays.copyOf(whole, 20));
        Files.delete(new File(loose, "a#22.ogg").toPath());
        Files.delete(new File(loose, "a#44.ogg").toPath());
        check(!DataCleanup.highAudioOnly(root), "truncated bank");
    }

    private static void paired(File root) throws Exception {
        reset(root);
        File data = install(root);
        DataCleanup.VDir bank = sample();
        DataCleanup.pack(new File(data, "Sounds.vfs"), bank);
        Map<String, long[]> before = meta(new File(data, "Sounds.vfs"));
        DataCleanup.Report plan = DataCleanup.plan(root, null);
        check(plan.soundFiles == 3, "paired files " + plan.soundFiles);
        check(plan.unique.size() == 1 && plan.unique.get(0).equalsIgnoreCase("only#22.ogg"), "unique " + plan.unique);
        byte[] original = Files.readAllBytes(new File(data, "Sounds.vfs").toPath());
        DataCleanup.Result result = DataCleanup.applySounds(root, null, null, null, false);
        check(result.freed == plan.soundBytes && result.freed > 0, "freed " + result.freed + " plan " + plan.soundBytes);
        DataCleanup.Parsed parsed = DataCleanup.parseContainer(new File(data, "Sounds.vfs"));
        List<DataCleanup.Entry> entries = DataCleanup.archiveFiles(parsed.root);
        check(names(entries).equals(Arrays.asList("physics.xml", "ui#44.ogg", "only#22.ogg", "foo#44.ogg",
            "voices\\line#44.ogg", "voices\\note.txt")), "names " + names(entries));
        check(parsed.root.dirs.size() == 2 && parsed.root.dirs.get(0).name.equals("voices")
            && parsed.root.dirs.get(1).name.equals("empty") && parsed.root.dirs.get(1).files.isEmpty(), "dirs");
        byte[] payload = Files.readAllBytes(new File(data, "Sounds.vfs").toPath());
        Map<String, DataCleanup.VFile> files = new HashMap<>();
        for (DataCleanup.Entry entry : entries) files.put(entry.file.name, entry.file);
        check(slice(payload, files.get("ui#44.ogg")).equals("high-ui-bytes"), "ui payload");
        check(slice(payload, files.get("foo#44.ogg")).equals("HIGH-FOO"), "foo payload");
        check(slice(payload, files.get("only#22.ogg")).equals("unique-low"), "unique payload");
        check(metaOf(files.get("ui#44.ogg"), before.get("ui#44.ogg")), "ui meta");
        check(metaOf(files.get("physics.xml"), before.get("physics.xml")), "physics meta");
        for (DataCleanup.Entry entry : entries) {
            String hash = sha(sliceBytes(payload, entry.file));
            check(hash.equals(sha(expectedPayload(entry.name).getBytes("UTF-8"))), "hash " + entry.name);
        }
        String marker = new String(Files.readAllBytes(new File(data, DataCleanup.AUDIO_MARKER).toPath()), "UTF-8");
        check(marker.startsWith("44100"), "marker");
        check(!Arrays.equals(payload, original), "archive changed");
        DataCleanup.Report again = DataCleanup.plan(root, null);
        check(again.soundBytes == 0 && again.unique.size() == 1, "second plan");
        check(DataCleanup.highAudioOnly(root), "marker counts");
    }

    private static void numbered(File root) throws Exception {
        reset(root);
        File data = install(root);
        DataCleanup.VDir bank = dir("");
        bank.files.add(file("from-number#22.ogg", "low-number"));
        bank.files.add(file("from-loose#22.ogg", "low-loose"));
        bank.files.add(file("stay#44.ogg", "high-stay"));
        DataCleanup.pack(new File(data, "Sounds.vfs"), bank);
        DataCleanup.VDir numbered = dir("");
        numbered.files.add(file("from-number#44.ogg", "high-number"));
        numbered.files.add(file("extra#22.ogg", "unique-number"));
        DataCleanup.pack(new File(data, "sounds.001.vfs"), numbered);
        File loose = new File(data, "Sounds");
        loose.mkdirs();
        Files.write(new File(loose, "from-loose#44.ogg").toPath(), "high-loose".getBytes("UTF-8"));
        File override = new File(data, "overrides/Sounds");
        override.mkdirs();
        Files.write(new File(override, "from-loose#22.ogg").toPath(), "override-low".getBytes("UTF-8"));
        Files.write(new File(override, "from-loose#44.ogg").toPath(), "override-high".getBytes("UTF-8"));
        DataCleanup.Report plan = DataCleanup.plan(root, null);
        check(plan.unique.contains("extra#22.ogg"), "numbered unique " + plan.unique);
        check(plan.soundFiles >= 3, "numbered files");
        DataCleanup.applySounds(root, null, null, null, false);
        List<DataCleanup.Entry> main = DataCleanup.archiveFiles(DataCleanup.parseContainer(new File(data, "Sounds.vfs")).root);
        List<DataCleanup.Entry> other = DataCleanup.archiveFiles(DataCleanup.parseContainer(new File(data, "sounds.001.vfs")).root);
        check(names(main).equals(Arrays.asList("stay#44.ogg")), "main kept");
        check(names(other).equals(Arrays.asList("from-number#44.ogg", "extra#22.ogg")), "numbered kept");
        check(!new File(override, "from-loose#22.ogg").exists(), "override removed");
        check(new String(Files.readAllBytes(new File(override, "from-loose#44.ogg").toPath()), "UTF-8").equals("override-high"), "override high");
        check(new String(Files.readAllBytes(new File(loose, "from-loose#44.ogg").toPath()), "UTF-8").equals("high-loose"), "loose high");
    }

    private static void effects(File root) throws Exception {
        reset(root);
        File data = install(root);
        DataCleanup.VDir bank = dir("");
        bank.files.add(file("keep#22.txt", "not-audio"));
        bank.files.add(file("keep#22.txt#44.ogg", "odd"));
        DataCleanup.pack(new File(data, "Sounds.vfs"), bank);
        File effects = new File(data, "Effects.vfs");
        DataCleanup.pack(effects, bank);
        byte[] before = Files.readAllBytes(effects.toPath());
        DataCleanup.Report plan = DataCleanup.plan(root, null);
        check(plan.soundFiles == 0 && plan.unique.isEmpty(), "txt is not a 22 kHz sound");
        DataCleanup.applySounds(root, null, null, null, false);
        check(Arrays.equals(Files.readAllBytes(effects.toPath()), before), "effects archive");
        check(names(DataCleanup.archiveFiles(DataCleanup.parseContainer(new File(data, "Sounds.vfs")).root))
            .equals(Arrays.asList("keep#22.txt", "keep#22.txt#44.ogg")), "odd names");
        check(new File(data, DataCleanup.AUDIO_MARKER).isFile(), "marker with no 22 kHz sounds");
    }

    private static void truncated(File root) throws Exception {
        reset(root);
        File data = install(root);
        File target = new File(data, "Sounds.vfs");
        DataCleanup.pack(target, sample());
        byte[] original = Files.readAllBytes(target.toPath());
        try (FileOutputStream out = new FileOutputStream(target)) { out.write(original, 0, 20); }
        try {
            DataCleanup.plan(root, null);
            throw new AssertionError("truncated archive accepted");
        } catch (DataCleanup.Failure e) {
            check("malformed".equals(e.code), e.code);
        }
        check(target.length() == 20, "truncated bytes");
        DataCleanup.VDir overlap = dir("");
        overlap.files.add(file("a.bin", "abcdef"));
        overlap.files.add(file("b.bin", "cdef"));
        overlap.files.add(file("tone#22.ogg", "low"));
        overlap.files.add(file("tone#44.ogg", "high"));
        DataCleanup.pack(target, overlap);
        DataCleanup.Parsed parsed = DataCleanup.parseContainer(target);
        parsed.root.files.get(1).offset = parsed.root.files.get(0).offset + 2;
        parsed.root.files.get(1).size = 4;
        byte[] all = Files.readAllBytes(target.toPath());
        byte[] payloads = Arrays.copyOfRange(all, (int) parsed.directoryEnd, all.length);
        byte[] directory = DataCleanup.directoryBytes(parsed.root);
        try (FileOutputStream out = new FileOutputStream(target)) {
            out.write(directory);
            out.write(payloads);
        }
        try {
            DataCleanup.plan(root, null);
            throw new AssertionError("overlap accepted");
        } catch (DataCleanup.Failure e) {
            check("malformed".equals(e.code), e.code);
        }
    }

    private static void zeroCounterpart(File root) throws Exception {
        reset(root);
        File data = install(root);
        DataCleanup.VDir bank = dir("");
        bank.files.add(file("tone#22.ogg", "low"));
        bank.files.add(file("tone#44.ogg", ""));
        DataCleanup.pack(new File(data, "Sounds.vfs"), bank);
        DataCleanup.Report plan = DataCleanup.plan(root, null);
        check(plan.soundFiles == 0 && plan.unique.size() == 1, "empty 44 kHz copy " + plan.unique);
        DataCleanup.applySounds(root, null, null, null, false);
        check(!new File(data, DataCleanup.AUDIO_MARKER).exists(), "unique-only must not write the marker");
    }

    private static void sharedRange(File root) throws Exception {
        reset(root);
        File data = install(root);
        DataCleanup.VDir bank = dir("");
        DataCleanup.VFile low = file("tone#22.ogg", "low");
        DataCleanup.VFile high = file("tone#44.ogg", "HIGH");
        DataCleanup.VFile alias = file("alias#44.ogg", "HIGH");
        bank.files.add(low);
        bank.files.add(high);
        bank.files.add(alias);
        byte[] directory = DataCleanup.directoryBytes(bank);
        high.offset = directory.length;
        high.size = 4;
        alias.offset = directory.length;
        alias.size = 4;
        low.offset = directory.length + 4;
        low.size = 3;
        directory = DataCleanup.directoryBytes(bank);
        File target = new File(data, "Sounds.vfs");
        try (FileOutputStream out = new FileOutputStream(target)) {
            out.write(directory);
            out.write("HIGH".getBytes("UTF-8"));
            out.write("low".getBytes("UTF-8"));
        }
        long before = target.length();
        DataCleanup.Report plan = DataCleanup.plan(root, null);
        DataCleanup.Result result = DataCleanup.applySounds(root, null, null, null, false);
        check(result.freed == plan.soundBytes, "shared freed");
        check(target.length() == before - result.freed, "size");
        DataCleanup.Parsed parsed = DataCleanup.parseContainer(target);
        DataCleanup.VFile tone = null, other = null;
        for (DataCleanup.Entry entry : DataCleanup.archiveFiles(parsed.root)) {
            if (entry.name.equals("tone#44.ogg")) tone = entry.file;
            if (entry.name.equals("alias#44.ogg")) other = entry.file;
            check(!entry.name.equals("tone#22.ogg"), "low removed");
        }
        check(tone != null && other != null && tone.offset == other.offset && tone.size == 4, "shared offset");
        byte[] payload = Files.readAllBytes(target.toPath());
        check("HIGH".equals(slice(payload, tone)) && "HIGH".equals(slice(payload, other)), "shared bytes");
    }

    private static void cancelAndCrash(File root) throws Exception {
        reset(root);
        File data = install(root);
        File target = new File(data, "Sounds.vfs");
        DataCleanup.pack(target, sample());
        String original = sha(Files.readAllBytes(target.toPath()));
        final int[] seen = new int[1];
        DataCleanup.Control stop = new DataCleanup.Control() {
            public boolean cancelled() { return seen[0] > 0; }
            public void progress(long done, long total) { seen[0]++; }
        };
        try {
            DataCleanup.applySounds(root, stop, null, null, false);
            throw new AssertionError("cancel accepted");
        } catch (DataCleanup.Cancelled expected) { }
        check(sha(Files.readAllBytes(target.toPath())).equals(original), "cancel changed the bank");
        check(!new File(data, DataCleanup.AUDIO_MARKER).exists(), "cancel wrote a marker");
        DataCleanup.Phase crash = new DataCleanup.Phase() {
            public void on(String name, File detail) {
                if ("after-rename-away".equals(name)) throw new RuntimeException("interrupted");
            }
        };
        try {
            DataCleanup.applySounds(root, null, crash, null, false);
            throw new AssertionError("crash accepted");
        } catch (RuntimeException expected) {
            check("interrupted".equals(expected.getMessage()), expected.getMessage());
        }
        check(!target.exists() && new File(target.getPath() + ".port-bak").isFile(), "renamed away");
        DataCleanup.Result resumed = DataCleanup.applySounds(root, null, null, null, false);
        check(resumed.resumed && target.isFile() && !new File(target.getPath() + ".port-bak").exists(), "resume");
        List<String> names = names(DataCleanup.archiveFiles(DataCleanup.parseContainer(target).root));
        check(names.contains("only#22.ogg") && !names.contains("ui#22.ogg"), "resumed names " + names);
        check(new File(data, DataCleanup.AUDIO_MARKER).isFile(), "resumed marker");
    }

    private static void spaceRunningDiscard(File root) throws Exception {
        reset(root);
        File data = install(root);
        File target = new File(data, "Sounds.vfs");
        DataCleanup.pack(target, sample());
        byte[] original = Files.readAllBytes(target.toPath());
        try {
            DataCleanup.applySounds(root, null, null, new DataCleanup.FreeSpace() {
                public long bytes(File path) { return 0; }
            }, false);
            throw new AssertionError("no space accepted");
        } catch (DataCleanup.Failure e) { check("space".equals(e.code), e.code); }
        try {
            DataCleanup.applySounds(root, null, null, null, true);
            throw new AssertionError("running game accepted");
        } catch (DataCleanup.Failure e) { check("running".equals(e.code), e.code); }
        check(Arrays.equals(Files.readAllBytes(target.toPath()), original), "refused apply wrote");
        DataCleanup.Phase pause = new DataCleanup.Phase() {
            public void on(String name, File detail) {
                if ("before-swap".equals(name)) throw new RuntimeException("pause");
            }
        };
        try {
            DataCleanup.applySounds(root, null, pause, null, false);
            throw new AssertionError("pause accepted");
        } catch (RuntimeException expected) { }
        check(Arrays.equals(Files.readAllBytes(target.toPath()), original), "prepared changed the bank");
        check(new File(target.getPath() + ".port-next").isFile(), "prepared copy");
        check(DataCleanup.discardPrepared(root), "discard");
        check(!new File(target.getPath() + ".port-next").exists(), "discard left the copy");
        check(Arrays.equals(Files.readAllBytes(target.toPath()), original), "discard changed the bank");
    }

    private static void outsideSounds(File root) throws Exception {
        reset(root);
        File data = install(root);
        DataCleanup.VDir bank = dir("");
        bank.files.add(file("tone#22.ogg", "low"));
        bank.files.add(file("only#22.ogg", "unique"));
        DataCleanup.pack(new File(data, "Sounds.vfs"), bank);
        File sounds = new File(root, "SOUNDS");
        sounds.mkdirs();
        Files.write(new File(sounds, "tone#44.ogg").toPath(), "high".getBytes("UTF-8"));
        Files.write(new File(sounds, "wind#22.ogg").toPath(), "low-wind".getBytes("UTF-8"));
        Files.write(new File(sounds, "wind#44.ogg").toPath(), "high-wind".getBytes("UTF-8"));
        final String[] seen = new String[1];
        final File journalFile = new File(data, DataCleanup.AUDIO_JOURNAL);
        DataCleanup.Phase pause = new DataCleanup.Phase() {
            public void on(String name, File detail) throws IOException {
                if ("before-swap".equals(name)) {
                    seen[0] = new String(Files.readAllBytes(journalFile.toPath()), "UTF-8");
                    throw new RuntimeException("pause");
                }
            }
        };
        try {
            DataCleanup.applySounds(root, null, pause, null, false);
            throw new AssertionError("pause accepted");
        } catch (RuntimeException expected) {
            check("pause".equals(expected.getMessage()), String.valueOf(expected));
        }
        check(seen[0].contains("version=3\n") && seen[0].contains("loose=SOUNDS/wind#22.ogg\n"), seen[0]);
        check(!seen[0].contains("data/SOUNDS"), seen[0]);
        check(!DataCleanup.recoverForLaunch(root), "prepared launch swapped");
        check(new File(sounds, "wind#22.ogg").isFile(), "prepared removed a root sound");
        DataCleanup.applySounds(root, null, null, null, false);
        List<String> kept = names(DataCleanup.archiveFiles(DataCleanup.parseContainer(new File(data, "Sounds.vfs")).root));
        check(kept.equals(Arrays.asList("only#22.ogg")), "root paired " + kept);
        check(!new File(sounds, "wind#22.ogg").exists(), "root 22 removed");
        check("high-wind".equals(new String(Files.readAllBytes(new File(sounds, "wind#44.ogg").toPath()), "UTF-8")), "root 44");
        check(DataCleanup.highAudioOnly(root), "root marker");

        reset(root);
        data = install(root);
        bank = dir("");
        bank.files.add(file("tone#22.ogg", "low"));
        DataCleanup.pack(new File(data, "Sounds.vfs"), bank);
        new File(data, "Sounds").mkdirs();
        Files.write(new File(data, "Sounds/other#44.ogg").toPath(), "other".getBytes("UTF-8"));
        sounds = new File(root, "SOUNDS");
        sounds.mkdirs();
        Files.write(new File(sounds, "tone#44.ogg").toPath(), "root-high".getBytes("UTF-8"));
        Files.write(new File(sounds, "tone#22.ogg").toPath(), "root-low".getBytes("UTF-8"));
        DataCleanup.Report plan = DataCleanup.plan(root, null);
        check(plan.soundFiles == 0, "data wins files " + plan.soundFiles);
        check(plan.unique.size() == 1 && plan.unique.get(0).equalsIgnoreCase("tone#22.ogg"), "data wins unique " + plan.unique);
        DataCleanup.applySounds(root, null, null, null, false);
        check("root-low".equals(new String(Files.readAllBytes(new File(sounds, "tone#22.ogg").toPath()), "UTF-8")), "inactive root 22");
        check("root-high".equals(new String(Files.readAllBytes(new File(sounds, "tone#44.ogg").toPath()), "UTF-8")), "inactive root 44");
        kept = names(DataCleanup.archiveFiles(DataCleanup.parseContainer(new File(data, "Sounds.vfs")).root));
        check(kept.equals(Arrays.asList("tone#22.ogg")), "bank kept " + kept);
        check(!new File(data, DataCleanup.AUDIO_MARKER).exists(), "data wins marker");
    }

    private static void launchRecovery(File root) throws Exception {
        reset(root);
        File data = install(root);
        Files.write(new File(data, "Sounds.vfs").toPath(), "LP2C-truncated".getBytes("UTF-8"));
        check(!DataCleanup.recoverForLaunch(root), "no journal scanned");
        check("LP2C-truncated".equals(new String(Files.readAllBytes(new File(data, "Sounds.vfs").toPath()), "UTF-8")), "truncated untouched");
        check(!new File(data, DataCleanup.AUDIO_MARKER).exists(), "no journal marker");

        byte[][] saved = crashAt(root, -1);
        File preparedJournal = new File(root, "data/" + DataCleanup.AUDIO_JOURNAL);
        String journal = new String(Files.readAllBytes(preparedJournal.toPath()), "UTF-8");
        check(journal.contains("version=3\n") && journal.contains("state=prepared\n"), journal);
        check(journal.contains("loose=data/Sounds/wind#22.ogg\n") && !journal.contains("proof=") && !journal.contains(".."), journal);
        Files.write(preparedJournal.toPath(), (journal + "proof=Sounds.vfs " + zeros(64) + " 1\n").getBytes("UTF-8"));
        try {
            DataCleanup.recoverForLaunch(root);
            throw new AssertionError("prepared proof accepted");
        } catch (DataCleanup.Failure e) { check("malformed".equals(e.code), e.code); }
        check(Arrays.equals(Files.readAllBytes(new File(root, "data/Sounds.vfs").toPath()), saved[0]), "prepared proof wrote");
        check(!new File(root, "data/" + DataCleanup.AUDIO_MARKER).exists(), "prepared proof marker");
        Files.write(preparedJournal.toPath(), journal.getBytes("UTF-8"));
        check(!DataCleanup.recoverForLaunch(root), "prepared finished on launch");
        check(Arrays.equals(Files.readAllBytes(new File(root, "data/Sounds.vfs").toPath()), saved[0]), "prepared changed the bank");
        check(!new File(root, "data/" + DataCleanup.AUDIO_MARKER).exists(), "prepared marker");
        check(!DataCleanup.recoverForLaunch(root), "prepared was not idempotent");

        for (int stopAt : new int[] {1, 2, 0}) {
            crashAt(root, stopAt);
            check(!new File(root, "data/" + DataCleanup.AUDIO_MARKER).exists(), "crash wrote a marker");
            if (stopAt == 1) {
                File journalFile = new File(root, "data/" + DataCleanup.AUDIO_JOURNAL);
                String text = new String(Files.readAllBytes(journalFile.toPath()), "UTF-8");
                check(text.contains("state=swapping\n") && !text.contains("proof="), text);
                byte[] bak = Files.readAllBytes(new File(root, "data/Sounds.vfs.port-bak").toPath());
                Files.write(journalFile.toPath(), text.replace("state=swapping\n", "state=committed\n").getBytes("UTF-8"));
                try {
                    DataCleanup.recoverForLaunch(root);
                    throw new AssertionError("proof-less committed accepted");
                } catch (DataCleanup.Failure e) { check("malformed".equals(e.code), e.code); }
                check(!new File(root, "data/Sounds.vfs").exists(), "proof-less committed placed the bank");
                check(Arrays.equals(Files.readAllBytes(new File(root, "data/Sounds.vfs.port-bak").toPath()), bak), "proof-less committed deleted the backup");
                check(new File(root, "data/sounds.001.vfs").isFile(), "second bank still live");
                check("low-wind".equals(new String(Files.readAllBytes(new File(root, "data/Sounds/wind#22.ogg").toPath()), "UTF-8")), "loose not yet renamed");
                check(!new File(root, "data/" + DataCleanup.AUDIO_MARKER).exists(), "proof-less committed marker");
                Files.write(journalFile.toPath(), text.getBytes("UTF-8"));
            }
            check(DataCleanup.recoverForLaunch(root), "launch did not finish stop " + stopAt);
            assertPruned(root);
            check(!DataCleanup.recoverForLaunch(root), "second launch was not a no-op");
        }

        saved = crashAt(root, 1);
        new File(root, "data/Sounds.vfs.port-next").delete();
        check(!DataCleanup.recoverForLaunch(root), "lost copy was committed");
        check(Arrays.equals(Files.readAllBytes(new File(root, "data/Sounds.vfs").toPath()), saved[0]), "lost copy bank");
        check(Arrays.equals(Files.readAllBytes(new File(root, "data/sounds.001.vfs").toPath()), saved[1]), "lost copy numbered");
        check(!DataCleanup.highAudioOnly(root), "lost copy marker");
        check(DataCleanup.clampSoundRate(22, DataCleanup.highAudioOnly(root)) == 22, "lost copy rate");
        List<String> main = names(DataCleanup.archiveFiles(DataCleanup.parseContainer(new File(root, "data/Sounds.vfs")).root));
        List<String> other = names(DataCleanup.archiveFiles(DataCleanup.parseContainer(new File(root, "data/sounds.001.vfs")).root));
        check(main.contains("tone#22.ogg") && other.contains("bell#22.ogg"), "original names " + main + other);
        check("low-wind".equals(new String(Files.readAllBytes(new File(root, "data/Sounds/wind#22.ogg").toPath()), "UTF-8")), "loose restored");
        check(!DataCleanup.recoverForLaunch(root), "lost copy retry");

        reset(root);
        data = install(root);
        DataCleanup.pack(new File(data, "Sounds.vfs"), sample());
        byte[] original = Files.readAllBytes(new File(data, "Sounds.vfs").toPath());
        File outside = new File(root.getParentFile(), "outside#22.ogg");
        Files.write(outside.toPath(), "keep".getBytes("UTF-8"));
        Files.write(new File(data, DataCleanup.AUDIO_JOURNAL).toPath(),
            "version=1\nkind=audio\nstate=swapping\nbank=Sounds.vfs\n".getBytes("UTF-8"));
        try {
            DataCleanup.recoverForLaunch(root);
            throw new AssertionError("version 1 accepted");
        } catch (DataCleanup.Failure e) { check("malformed".equals(e.code), e.code); }
        check(Arrays.equals(Files.readAllBytes(new File(data, "Sounds.vfs").toPath()), original), "version 1 wrote");
        Files.write(new File(data, DataCleanup.AUDIO_JOURNAL).toPath(),
            "version=3\nkind=audio\nstate=swapping\nloose=../outside#22.ogg\n".getBytes("UTF-8"));
        try {
            DataCleanup.recoverForLaunch(root);
            throw new AssertionError("escape accepted");
        } catch (DataCleanup.Failure e) { check("malformed".equals(e.code), e.code); }
        check("keep".equals(new String(Files.readAllBytes(outside.toPath()), "UTF-8")), "escape touched");
        Files.write(new File(data, DataCleanup.AUDIO_JOURNAL).toPath(),
            "version=3\nkind=audio\nstate=swapping\nloose=C:/Windows/note#22.ogg\n".getBytes("UTF-8"));
        try {
            DataCleanup.recoverForLaunch(root);
            throw new AssertionError("drive path accepted");
        } catch (DataCleanup.Failure e) { check("malformed".equals(e.code), e.code); }
        check(!new File(data, DataCleanup.AUDIO_MARKER).exists(), "corrupt marker");
        File linkedOutside = new File(root.getParentFile(), "linked-sounds");
        linkedOutside.mkdirs();
        File secret = new File(linkedOutside, "tone#22.ogg");
        Files.write(secret.toPath(), "secret".getBytes("UTF-8"));
        mklink(new File(data, "Sounds"), linkedOutside);
        Files.write(new File(data, DataCleanup.AUDIO_JOURNAL).toPath(),
            "version=3\nkind=audio\nstate=swapping\nloose=data/Sounds/tone#22.ogg\n".getBytes("UTF-8"));
        try {
            DataCleanup.recoverForLaunch(root);
            throw new AssertionError("linked sounds accepted");
        } catch (DataCleanup.Failure e) { check("unsafe".equals(e.code), e.code); }
        check("secret".equals(new String(Files.readAllBytes(secret.toPath()), "UTF-8")), "linked secret");
        check(!new File(data, DataCleanup.AUDIO_MARKER).exists(), "linked marker");
    }

    private static void runningRecovery(File root) throws Exception {
        crashAt(root, 0);
        File data = new File(root, "data");
        File journal = new File(data, DataCleanup.AUDIO_JOURNAL);
        byte[] before = Files.readAllBytes(journal.toPath());
        try {
            DataCleanup.applySounds(root, null, null, null, true);
            throw new AssertionError("running game allowed sound recovery");
        } catch (DataCleanup.Failure e) { check("running".equals(e.code), e.code); }
        check(Arrays.equals(before, Files.readAllBytes(journal.toPath())), "running game changed journal");
        check(new File(data, "Sounds.vfs.port-bak").isFile(), "running game removed backup");
        check(!DataCleanup.highAudioOnly(root), "running game wrote marker");

        File holding = new File(root, "Void/Cache/.port-removed");
        holding.mkdirs();
        File shader = new File(holding, "effects20.dat");
        Files.write(shader.toPath(), new byte[] {1, 2, 3});
        File shaderJournal = new File(data, DataCleanup.SHADER_JOURNAL);
        Files.write(shaderJournal.toPath(), "state=moved\n".getBytes("UTF-8"));
        try {
            DataCleanup.applyShaders(root, null, null, true);
            throw new AssertionError("running game allowed shader recovery");
        } catch (DataCleanup.Failure e) { check("running".equals(e.code), e.code); }
        check(shaderJournal.isFile() && shader.isFile(), "running game removed pending shaders");
    }

    private static byte[][] crashAt(File root, final int stopAt) throws Exception {
        byte[][] saved = twoBanks(root);
        final int[] seen = new int[1];
        DataCleanup.Phase hook = new DataCleanup.Phase() {
            public void on(String name, File detail) {
                if ("after-rename-away".equals(name)) {
                    seen[0]++;
                    if (stopAt > 0 && seen[0] == stopAt) throw new RuntimeException("crash");
                }
                if (stopAt == 0 && "after-swap".equals(name)) throw new RuntimeException("crash");
                if (stopAt < 0 && "before-swap".equals(name)) throw new RuntimeException("crash");
            }
        };
        try {
            DataCleanup.applySounds(root, null, hook, null, false);
            throw new AssertionError("crash accepted");
        } catch (RuntimeException expected) {
            check("crash".equals(expected.getMessage()), String.valueOf(expected));
        }
        return saved;
    }

    private static byte[][] twoBanks(File root) throws Exception {
        reset(root);
        File data = install(root);
        DataCleanup.VDir main = dir("");
        main.files.add(file("tone#22.ogg", "low-tone"));
        main.files.add(file("tone#44.ogg", "high-tone"));
        main.files.add(file("keep.txt", "keep"));
        DataCleanup.pack(new File(data, "Sounds.vfs"), main);
        DataCleanup.VDir numbered = dir("");
        numbered.files.add(file("bell#22.ogg", "low-bell"));
        numbered.files.add(file("bell#44.ogg", "high-bell"));
        DataCleanup.pack(new File(data, "sounds.001.vfs"), numbered);
        File loose = new File(data, "Sounds");
        loose.mkdirs();
        Files.write(new File(loose, "wind#22.ogg").toPath(), "low-wind".getBytes("UTF-8"));
        Files.write(new File(loose, "wind#44.ogg").toPath(), "high-wind".getBytes("UTF-8"));
        return new byte[][] {
            Files.readAllBytes(new File(data, "Sounds.vfs").toPath()),
            Files.readAllBytes(new File(data, "sounds.001.vfs").toPath())
        };
    }

    private static void assertPruned(File root) throws Exception {
        File data = new File(root, "data");
        DataCleanup.Parsed main = DataCleanup.parseContainer(new File(data, "Sounds.vfs"));
        DataCleanup.Parsed other = DataCleanup.parseContainer(new File(data, "sounds.001.vfs"));
        List<DataCleanup.Entry> mainEntries = DataCleanup.archiveFiles(main.root);
        List<DataCleanup.Entry> otherEntries = DataCleanup.archiveFiles(other.root);
        check(names(mainEntries).equals(Arrays.asList("tone#44.ogg", "keep.txt")), "pruned main " + names(mainEntries));
        check(names(otherEntries).equals(Arrays.asList("bell#44.ogg")), "pruned numbered " + names(otherEntries));
        byte[] mainBytes = Files.readAllBytes(new File(data, "Sounds.vfs").toPath());
        byte[] otherBytes = Files.readAllBytes(new File(data, "sounds.001.vfs").toPath());
        DataCleanup.VFile tone = null, bell = null;
        for (DataCleanup.Entry entry : mainEntries) if (entry.name.equals("tone#44.ogg")) tone = entry.file;
        for (DataCleanup.Entry entry : otherEntries) if (entry.name.equals("bell#44.ogg")) bell = entry.file;
        check(tone != null && "high-tone".equals(slice(mainBytes, tone)), "tone payload");
        check(bell != null && "high-bell".equals(slice(otherBytes, bell)), "bell payload");
        check(!new File(data, "Sounds/wind#22.ogg").exists(), "wind removed");
        check("high-wind".equals(new String(Files.readAllBytes(new File(data, "Sounds/wind#44.ogg").toPath()), "UTF-8")), "wind kept");
        check(DataCleanup.highAudioOnly(root), "pruned marker");
        check(DataCleanup.clampSoundRate(22, true) == 44, "pruned rate");
        check(!new File(data, DataCleanup.AUDIO_JOURNAL).exists(), "journal left");
        check(!new File(data, "Sounds.vfs.port-bak").exists() && !new File(data, "Sounds.vfs.port-next").exists(), "bank leftovers");
        check(!new File(data, "sounds.001.vfs.port-bak").exists() && !new File(data, "Sounds/wind#22.ogg.port-bak").exists(), "other leftovers");
    }

    private static void commitTail(File root) throws Exception {
        String[] both = new String[] {
            "Sounds.vfs.port-bak", "Sounds.vfs.port-receipt",
            "sounds.001.vfs.port-bak", "sounds.001.vfs.port-receipt",
            "wind#22.ogg.port-bak", DataCleanup.AUDIO_JOURNAL
        };
        for (boolean preexisting : new boolean[] {false, true}) {
            for (int stop = 1; stop <= both.length; stop++) {
                twoBanks(root);
                File data = new File(root, "data");
                Files.write(new File(data, "Sounds/keep-note.txt").toPath(), "leave-me".getBytes("UTF-8"));
                File marker = new File(data, DataCleanup.AUDIO_MARKER);
                if (preexisting) Files.write(marker.toPath(), "44100\n".getBytes("UTF-8"));
                long[] keptTime = new long[] {
                    new File(data, "Sounds/wind#44.ogg").lastModified(),
                    new File(data, "Sounds/keep-note.txt").lastModified(),
                    new File(data, "info.xml").lastModified(),
                    preexisting ? marker.lastModified() : 0L
                };
                byte[] wind44 = Files.readAllBytes(new File(data, "Sounds/wind#44.ogg").toPath());
                byte[] note = Files.readAllBytes(new File(data, "Sounds/keep-note.txt").toPath());
                byte[] info = Files.readAllBytes(new File(data, "info.xml").toPath());
                List<String> seen = applyUntilUnlink(root, stop);
                check(seen.equals(Arrays.asList(both).subList(0, stop)), "unlink order " + seen);
                if (stop < both.length) {
                    String text = new String(Files.readAllBytes(new File(data, DataCleanup.AUDIO_JOURNAL).toPath()), "UTF-8");
                    check(text.contains("version=3\n") && text.contains("state=committed\n") && !text.contains("state=swapping\n"), text);
                    for (String name : new String[] {"Sounds.vfs", "sounds.001.vfs"}) {
                        File live = new File(data, name);
                        String proof = "proof=" + name + " " + sha(Files.readAllBytes(live.toPath())) + " " + live.length() + "\n";
                        check(text.contains(proof), "missing " + proof + " in " + text);
                    }
                    check(!new File(data, "Sounds/wind#22.ogg").exists(), "loose restored before recover");
                }
                finishTail(root, stop, both.length);
                check(Arrays.equals(Files.readAllBytes(new File(data, "Sounds/wind#44.ogg").toPath()), wind44), "wind 44 bytes");
                check(new File(data, "Sounds/wind#44.ogg").lastModified() == keptTime[0], "wind 44 mtime");
                check(Arrays.equals(Files.readAllBytes(new File(data, "Sounds/keep-note.txt").toPath()), note), "note bytes");
                check(new File(data, "Sounds/keep-note.txt").lastModified() == keptTime[1], "note mtime");
                check(Arrays.equals(Files.readAllBytes(new File(data, "info.xml").toPath()), info), "info bytes");
                check(new File(data, "info.xml").lastModified() == keptTime[2], "info mtime");
                if (preexisting) {
                    check(Arrays.equals(Files.readAllBytes(marker.toPath()), "44100\n".getBytes("UTF-8")), "old marker body");
                    check(marker.lastModified() == keptTime[3], "old marker mtime");
                }
                check(!new File(data, "Sounds/wind#22.ogg").exists() && !new File(data, "Sounds/wind#22.ogg.port-bak").exists(), "low wind purged");
                Map<String, long[]> mainMeta = meta(new File(data, "Sounds.vfs"));
                Map<String, long[]> otherMeta = meta(new File(data, "sounds.001.vfs"));
                check(Arrays.equals(mainMeta.get("tone#44.ogg"), new long[] {11, 0, 22, 33}), "tone meta");
                check(Arrays.equals(mainMeta.get("keep.txt"), new long[] {11, 0, 22, 33}), "keep meta");
                check(Arrays.equals(otherMeta.get("bell#44.ogg"), new long[] {11, 0, 22, 33}), "bell meta");
                check(mainMeta.size() == 2 && otherMeta.size() == 1, "pruned meta names");
                assertPruned(root);
            }
        }

        String[] banksOnly = new String[] {
            "Sounds.vfs.port-bak", "Sounds.vfs.port-receipt",
            "sounds.001.vfs.port-bak", "sounds.001.vfs.port-receipt",
            DataCleanup.AUDIO_JOURNAL
        };
        for (int stop = 1; stop <= banksOnly.length; stop++) {
            twoBanks(root);
            File sounds = new File(root, "data/Sounds");
            deleteTree(sounds);
            List<String> seen = applyUntilUnlink(root, stop);
            check(seen.equals(Arrays.asList(banksOnly).subList(0, stop)), "bank unlink " + seen);
            if (stop == 1) {
                String text = new String(Files.readAllBytes(new File(root, "data/" + DataCleanup.AUDIO_JOURNAL).toPath()), "UTF-8");
                check(!text.contains("loose=") && text.contains("proof=Sounds.vfs ") && text.contains("proof=sounds.001.vfs "), text);
            }
            finishTail(root, stop, banksOnly.length);
            check(!new File(root, "data/Sounds").exists(), "banks-only created sounds");
            File data = new File(root, "data");
            List<String> main = names(DataCleanup.archiveFiles(DataCleanup.parseContainer(new File(data, "Sounds.vfs")).root));
            List<String> other = names(DataCleanup.archiveFiles(DataCleanup.parseContainer(new File(data, "sounds.001.vfs")).root));
            check(main.equals(Arrays.asList("tone#44.ogg", "keep.txt")) && other.equals(Arrays.asList("bell#44.ogg")), "banks-only names");
            check(DataCleanup.highAudioOnly(root), "banks-only marker");
        }

        String[] looseOnly = new String[] {"wind#22.ogg.port-bak", DataCleanup.AUDIO_JOURNAL};
        for (int stop = 1; stop <= looseOnly.length; stop++) {
            reset(root);
            install(root);
            File sounds = new File(root, "SOUNDS");
            sounds.mkdirs();
            Files.write(new File(sounds, "wind#22.ogg").toPath(), "low-wind".getBytes("UTF-8"));
            Files.write(new File(sounds, "wind#44.ogg").toPath(), "high-wind".getBytes("UTF-8"));
            Files.write(new File(sounds, "note.txt").toPath(), "overlay-note".getBytes("UTF-8"));
            long noteTime = new File(sounds, "note.txt").lastModified();
            long highTime = new File(sounds, "wind#44.ogg").lastModified();
            List<String> seen = applyUntilUnlink(root, stop);
            check(seen.equals(Arrays.asList(looseOnly).subList(0, stop)), "loose unlink " + seen);
            if (stop < looseOnly.length) {
                String text = new String(Files.readAllBytes(new File(root, "data/" + DataCleanup.AUDIO_JOURNAL).toPath()), "UTF-8");
                check(text.contains("version=3\n") && text.contains("state=committed\n"), text);
                check(text.contains("loose=SOUNDS/wind#22.ogg\n") && !text.contains("proof=") && !text.contains("bank="), text);
            }
            finishTail(root, stop, looseOnly.length);
            check(!new File(sounds, "wind#22.ogg").exists() && !new File(sounds, "wind#22.ogg.port-bak").exists(), "root low purged");
            check("high-wind".equals(new String(Files.readAllBytes(new File(sounds, "wind#44.ogg").toPath()), "UTF-8")), "root 44");
            check(new File(sounds, "wind#44.ogg").lastModified() == highTime, "root 44 mtime");
            check("overlay-note".equals(new String(Files.readAllBytes(new File(sounds, "note.txt").toPath()), "UTF-8")), "root note");
            check(new File(sounds, "note.txt").lastModified() == noteTime, "root note mtime");
        }

        twoBanks(root);
        List<String> first = applyUntilUnlink(root, 1);
        check(first.equals(Arrays.asList("Sounds.vfs.port-bak")), "recovery setup " + first);
        check(new File(root, "data/Sounds.vfs.port-receipt").isFile(), "receipt still present");
        final List<String> recovered = new ArrayList<>();
        try {
            DataCleanup.recoverForLaunch(root, new DataCleanup.Phase() {
                public void on(String name, File detail) {
                    if (!"after-unlink".equals(name)) return;
                    recovered.add(detail.getName());
                    if (recovered.size() == 1) throw new RuntimeException("recover-unlink");
                }
            });
            throw new AssertionError("recovery tail accepted");
        } catch (RuntimeException expected) {
            check("recover-unlink".equals(expected.getMessage()), String.valueOf(expected));
        }
        check(recovered.equals(Arrays.asList("Sounds.vfs.port-receipt")), "recovery unlinked " + recovered);
        check(new File(root, "data/" + DataCleanup.AUDIO_JOURNAL).isFile(), "recovery removed the journal early");
        String mid = new String(Files.readAllBytes(new File(root, "data/" + DataCleanup.AUDIO_JOURNAL).toPath()), "UTF-8");
        check(mid.contains("state=committed\n"), mid);
        check(DataCleanup.recoverForLaunch(root), "public recover finished the tail");
        check(!DataCleanup.recoverForLaunch(root), "second launch after recovery tail");
        assertPruned(root);

        byte[][] saved = twoBanks(root);
        try {
            DataCleanup.applySounds(root, null, new DataCleanup.Phase() {
                public void on(String name, File detail) throws IOException {
                    if (!"committed".equals(name)) return;
                    String text = new String(Files.readAllBytes(detail.toPath()), "UTF-8");
                    String line = "proof=Sounds.vfs ";
                    int at = text.indexOf(line) + line.length();
                    char flip = text.charAt(at) == '0' ? '1' : '0';
                    Files.write(detail.toPath(), (text.substring(0, at) + flip + text.substring(at + 1)).getBytes("UTF-8"));
                    throw new RuntimeException("sealed");
                }
            }, null, false);
            throw new AssertionError("corrupt proof sealed");
        } catch (RuntimeException expected) {
            check("sealed".equals(expected.getMessage()), String.valueOf(expected));
        }
        check(!new File(root, "data/" + DataCleanup.AUDIO_MARKER).exists(), "corrupt proof wrote a marker");
        check(Arrays.equals(Files.readAllBytes(new File(root, "data/Sounds.vfs.port-bak").toPath()), saved[0]), "corrupt proof bak");
        check(Arrays.equals(Files.readAllBytes(new File(root, "data/sounds.001.vfs.port-bak").toPath()), saved[1]), "corrupt proof numbered bak");
        check("low-wind".equals(new String(Files.readAllBytes(new File(root, "data/Sounds/wind#22.ogg.port-bak").toPath()), "UTF-8")), "corrupt proof loose");
        check(!new File(root, "data/Sounds/wind#22.ogg").exists(), "corrupt proof restored loose");
        try {
            DataCleanup.recoverForLaunch(root);
            throw new AssertionError("corrupt proof recovered");
        } catch (DataCleanup.Failure e) { check("malformed".equals(e.code), e.code); }
        check(!new File(root, "data/" + DataCleanup.AUDIO_MARKER).exists(), "corrupt proof marker on recover");
        check(Arrays.equals(Files.readAllBytes(new File(root, "data/Sounds.vfs.port-bak").toPath()), saved[0]), "recover deleted original");
        check(new File(root, "data/" + DataCleanup.AUDIO_JOURNAL).isFile(), "corrupt proof deleted the journal");

        saved = twoBanks(root);
        File marker = new File(root, "data/" + DataCleanup.AUDIO_MARKER);
        Files.write(marker.toPath(), "44100\n".getBytes("UTF-8"));
        long markerTime = marker.lastModified();
        try {
            DataCleanup.applySounds(root, null, new DataCleanup.Phase() {
                public void on(String name, File detail) throws IOException {
                    if (!"committed".equals(name)) return;
                    File live = new File(root, "data/Sounds.vfs");
                    byte[] raw = Files.readAllBytes(live.toPath());
                    raw[raw.length - 1] ^= 0x01;
                    Files.write(live.toPath(), raw);
                    throw new RuntimeException("sealed");
                }
            }, null, false);
            throw new AssertionError("live tamper sealed");
        } catch (RuntimeException expected) {
            check("sealed".equals(expected.getMessage()), String.valueOf(expected));
        }
        try {
            DataCleanup.recoverForLaunch(root);
            throw new AssertionError("tampered bank recovered");
        } catch (DataCleanup.Failure e) { check("malformed".equals(e.code), e.code); }
        check(marker.lastModified() == markerTime, "preexisting marker rewritten");
        check(Arrays.equals(Files.readAllBytes(marker.toPath()), "44100\n".getBytes("UTF-8")), "preexisting marker body");
        check(Arrays.equals(Files.readAllBytes(new File(root, "data/Sounds.vfs.port-bak").toPath()), saved[0]), "tampered bank deleted original");
        check(new File(root, "data/sounds.001.vfs.port-bak").isFile(), "numbered backup deleted");
        check(new File(root, "data/" + DataCleanup.AUDIO_JOURNAL).isFile(), "tampered journal deleted");

        twoBanks(root);
        try {
            DataCleanup.applySounds(root, null, new DataCleanup.Phase() {
                public void on(String name, File detail) throws IOException {
                    if (!"committed".equals(name)) return;
                    Files.write(detail.toPath(), "version=3\nkind=audio\nstate=committed\nbank=Sou".getBytes("UTF-8"));
                    throw new RuntimeException("sealed");
                }
            }, null, false);
            throw new AssertionError("truncated seal accepted");
        } catch (RuntimeException expected) {
            check("sealed".equals(expected.getMessage()), String.valueOf(expected));
        }
        try {
            DataCleanup.recoverForLaunch(root);
            throw new AssertionError("truncated journal recovered");
        } catch (DataCleanup.Failure e) { check("malformed".equals(e.code), e.code); }
        check(!new File(root, "data/" + DataCleanup.AUDIO_MARKER).exists(), "truncated marker");
        check(new File(root, "data/Sounds.vfs.port-bak").isFile(), "truncated deleted original");
        check("low-wind".equals(new String(Files.readAllBytes(new File(root, "data/Sounds/wind#22.ogg.port-bak").toPath()), "UTF-8")), "truncated loose");

        twoBanks(root);
        try {
            DataCleanup.applySounds(root, null, new DataCleanup.Phase() {
                public void on(String name, File detail) throws IOException {
                    if (!"committed".equals(name)) return;
                    File bak = new File(root, "data/Sounds/wind#22.ogg.port-bak");
                    Files.move(bak.toPath(), new File(root, "data/Sounds/wind#22.ogg").toPath());
                    throw new RuntimeException("sealed");
                }
            }, null, false);
            throw new AssertionError("loose restore sealed");
        } catch (RuntimeException expected) {
            check("sealed".equals(expected.getMessage()), String.valueOf(expected));
        }
        try {
            DataCleanup.recoverForLaunch(root);
            throw new AssertionError("live low file deleted");
        } catch (DataCleanup.Failure e) { check("malformed".equals(e.code), e.code); }
        check("low-wind".equals(new String(Files.readAllBytes(new File(root, "data/Sounds/wind#22.ogg").toPath()), "UTF-8")), "low file removed");
        check(!new File(root, "data/" + DataCleanup.AUDIO_MARKER).exists(), "loose-live marker");
        check(new File(root, "data/Sounds.vfs.port-bak").isFile(), "loose-live backup");
    }

    private static List<String> applyUntilUnlink(File root, final int stop) throws Exception {
        final List<String> seen = new ArrayList<>();
        try {
            DataCleanup.applySounds(root, null, new DataCleanup.Phase() {
                public void on(String name, File detail) {
                    if (!"after-unlink".equals(name)) return;
                    seen.add(detail.getName());
                    if (seen.size() == stop) throw new RuntimeException("unlink");
                }
            }, null, false);
            throw new AssertionError("unlink crash accepted");
        } catch (RuntimeException expected) {
            check("unlink".equals(expected.getMessage()), String.valueOf(expected));
        }
        return seen;
    }

    private static void finishTail(File root, int stop, int total) throws Exception {
        File journal = new File(root, "data/" + DataCleanup.AUDIO_JOURNAL);
        if (stop < total) {
            check(journal.isFile(), "journal missing before recover");
            check(DataCleanup.recoverForLaunch(root), "tail recover failed at " + stop);
        } else {
            check(!journal.exists(), "journal survived its own unlink");
            check(!DataCleanup.recoverForLaunch(root), "deleted journal was reopened");
        }
        check(!DataCleanup.recoverForLaunch(root), "second launch was not a no-op at " + stop);
        File marker = new File(root, "data/" + DataCleanup.AUDIO_MARKER);
        check(Arrays.equals(Files.readAllBytes(marker.toPath()), "44100\n".getBytes("UTF-8")), "marker body");
        check(!new File(root, "data/" + DataCleanup.AUDIO_JOURNAL).exists(), "journal left after tail");
        check(!new File(root, "data/Sounds.vfs.port-bak").exists() && !new File(root, "data/Sounds.vfs.port-receipt").exists(), "main leftovers");
        check(!new File(root, "data/sounds.001.vfs.port-bak").exists() && !new File(root, "data/sounds.001.vfs.port-next").exists(), "numbered leftovers");
    }

    private static String zeros(int count) {
        char[] raw = new char[count];
        Arrays.fill(raw, '0');
        return new String(raw);
    }

    private static void junction(File temp, File root) throws Exception {
        reset(root);
        install(root);
        File outside = new File(temp, "outside");
        outside.mkdirs();
        File secret = new File(outside, "secret.ogg");
        Files.write(secret.toPath(), "do-not-touch".getBytes("UTF-8"));
        new File(root, "Void").mkdirs();
        File linked = new File(root, "external");
        mklink(linked, outside);
        try {
            DataCleanup.requireInside(root, new File(linked, "secret.ogg"));
            throw new AssertionError("junction accepted");
        } catch (DataCleanup.Failure expected) { }
        check(new String(Files.readAllBytes(secret.toPath()), "UTF-8").equals("do-not-touch"), "secret");
        File cacheLink = new File(root, "Void/Cache");
        mklink(cacheLink, outside);
        Files.write(new File(outside, "effects20.dat").toPath(), "linked-cache".getBytes("UTF-8"));
        DataCleanup.Report plan = DataCleanup.plan(root, null);
        check(plan.shaderBytes == 0, "junction cache counted");
        check(new String(Files.readAllBytes(new File(outside, "effects20.dat").toPath()), "UTF-8").equals("linked-cache"), "outside cache");
        File escaped = new File(root, "../" + secret.getName());
        try {
            DataCleanup.requireInside(root, escaped);
            throw new AssertionError("parent escape accepted");
        } catch (DataCleanup.Failure expected) { }
    }

    /** Ancestor reparse versus the current component. A storage alias is not a junction, so the
     *  alias exemption is checked on Android; here every custom link must still be refused. */
    private static void inheritedLinks(File temp, File root) throws Exception {
        reset(root);
        File data = install(root);
        File missingJournal = new File(data, DataCleanup.AUDIO_JOURNAL);
        File missingNext = new File(data, "Sounds.vfs.port-next");
        check(!missingJournal.exists() && !DataCleanup.linkish(missingJournal), "missing journal is a link");
        check(!missingNext.exists() && !DataCleanup.linkish(missingNext), "missing next is a link");
        check(!DataCleanup.recoverForLaunch(root), "missing journal was recovered");
        File real = new File(temp, "link-real");
        File nested = new File(real, "nested");
        nested.mkdirs();
        File plain = new File(nested, "plain.txt");
        Files.write(plain.toPath(), "plain-bytes".getBytes("UTF-8"));
        File canary = new File(real, "canary.txt");
        Files.write(canary.toPath(), "CANARY-LINKS".getBytes("UTF-8"));
        check(!DataCleanup.linkish(plain), "real file is a link");
        File parentLink = new File(root, "parent-link");
        mklink(parentLink, real);
        File inherited = new File(parentLink, "nested/plain.txt");
        check(DataCleanup.linkish(parentLink), "ancestor junction was not a link");
        check(DataCleanup.linkish(inherited), "direct linkish followed an ancestor junction");
        check(!DataCleanup.linkish(plain), "current file became a link");
        refuse(root, inherited, "inherited junction");
        check(new String(Files.readAllBytes(canary.toPath()), "UTF-8").equals("CANARY-LINKS"), "inherited canary");
        File inner = new File(real, "inner-link");
        File pocket = new File(temp, "link-pocket");
        pocket.mkdirs();
        File pocketSecret = new File(pocket, "secret.txt");
        Files.write(pocketSecret.toPath(), "pocket".getBytes("UTF-8"));
        mklink(inner, pocket);
        File current = new File(parentLink, "inner-link");
        check(DataCleanup.linkish(current), "current junction under an ancestor was allowed");
        refuse(root, new File(current, "secret.txt"), "current junction");
        check(new String(Files.readAllBytes(pocketSecret.toPath()), "UTF-8").equals("pocket"), "current canary");
        File goneTarget = new File(temp, "gone-target");
        goneTarget.mkdirs();
        File broken = new File(data, "broken-junction");
        mklink(broken, goneTarget);
        if (!goneTarget.delete()) throw new IOException("could not remove junction target");
        check(DataCleanup.linkish(broken), "broken junction was not a link");
        refuse(root, broken, "broken junction");
        File linkedRoot = new File(temp, "linked-root");
        File rootTarget = new File(temp, "root-target");
        install(rootTarget);
        File rootCanary = new File(rootTarget, "canary.txt");
        Files.write(rootCanary.toPath(), "ROOT-CANARY".getBytes("UTF-8"));
        mklink(linkedRoot, rootTarget);
        refuse(linkedRoot, linkedRoot, "linked root");
        refuse(linkedRoot, new File(linkedRoot, "data/info.xml"), "linked root info");
        check(new String(Files.readAllBytes(rootCanary.toPath()), "UTF-8").equals("ROOT-CANARY"), "root canary");
        File above = new File(temp, "above-link");
        mklink(above, rootTarget);
        File throughParent = new File(above, "data/info.xml");
        check(DataCleanup.linkish(throughParent), "custom parent link was invisible");
        refuse(new File(above, "game-not-used"), throughParent, "custom parent");
        check(new String(Files.readAllBytes(rootCanary.toPath()), "UTF-8").equals("ROOT-CANARY"), "parent canary");
        File sounds = new File(data, "Sounds");
        mklink(sounds, pocket);
        try {
            DataCleanup.plan(root, null);
            throw new AssertionError("sounds junction accepted");
        } catch (DataCleanup.Failure expected) {
            check("unsafe".equals(expected.code), "sounds " + expected.code);
        }
        check(new String(Files.readAllBytes(pocketSecret.toPath()), "UTF-8").equals("pocket"), "sounds canary");
        File nest = new File(root, "nest");
        nest.mkdirs();
        File named = new File(nest, "sdcard");
        mklink(named, pocket);
        check(DataCleanup.linkish(named), "child named sdcard was trusted");
        refuse(root, new File(named, "secret.txt"), "child sdcard");
        check(new String(Files.readAllBytes(pocketSecret.toPath()), "UTF-8").equals("pocket"), "sdcard canary");
    }

    /** The app-data pair is allowed only together, and only as those two exact nodes. */
    private static void appDataAlias() {
        check(DataCleanup.osOwnedAlias("/sdcard", false), "sdcard alias");
        check(DataCleanup.osOwnedAlias("/mnt/sdcard", false), "mnt alias");
        check(DataCleanup.osOwnedAlias("/storage/self", false), "self alias");
        check(DataCleanup.osOwnedAlias("/storage/self/primary", false), "primary alias");
        check(DataCleanup.osOwnedAlias("/data/user/0", true), "user 0 when targets agree");
        check(DataCleanup.osOwnedAlias("/data/data", true), "data when targets agree");
        check(!DataCleanup.osOwnedAlias("/data/user/0", false), "user 0 without agreement");
        check(!DataCleanup.osOwnedAlias("/data/data", false), "data without agreement");
        check(!DataCleanup.osOwnedAlias("/data/user/10", true), "other user");
        check(!DataCleanup.osOwnedAlias("/data/user", true), "user parent");
        check(!DataCleanup.osOwnedAlias("/data", true), "data parent");
        check(!DataCleanup.osOwnedAlias("/data/user/0/org.thevoid.port", true), "package under the alias");
        check(!DataCleanup.osOwnedAlias("/sdcard/TheVoid", false), "descendant of sdcard");
    }

    private static void refuse(File root, File path, String label) throws Exception {
        try {
            DataCleanup.requireInside(root, path);
            throw new AssertionError(label + " accepted");
        } catch (DataCleanup.Failure expected) {
            check("unsafe".equals(expected.code), label + " " + expected.code);
        }
    }

    private static void shaders(File temp, File root) throws Exception {
        reset(root);
        install(root);
        File cache = new File(root, "Void/Cache");
        cache.mkdirs();
        Map<String, byte[]> kept = new HashMap<>();
        kept.put("effects30.dat", "sm3".getBytes("UTF-8"));
        kept.put("effects30.hdr", "h".getBytes("UTF-8"));
        kept.put("custom.dat", "c".getBytes("UTF-8"));
        kept.put("vs3_0.db", "vs".getBytes("UTF-8"));
        kept.put("ps3_0.db", "ps".getBytes("UTF-8"));
        kept.put("mod.shader", "mod".getBytes("UTF-8"));
        kept.put("effects20.dat.backup", "backup".getBytes("UTF-8"));
        for (Map.Entry<String, byte[]> entry : kept.entrySet())
            Files.write(new File(cache, entry.getKey()).toPath(), entry.getValue());
        Files.write(new File(cache, "effects20.dat").toPath(), "sm2-dat".getBytes("UTF-8"));
        Files.write(new File(cache, "EFFECTS20.HDR").toPath(), "sm2-hdr".getBytes("UTF-8"));
        File app = new File(temp, "app");
        File packaged = new File(app, "shadercache");
        packaged.mkdirs();
        Files.write(new File(packaged, "0123456789abcdef.bin").toPath(), "answer".getBytes("UTF-8"));
        Files.write(new File(packaged, "notes.txt").toPath(), "keep".getBytes("UTF-8"));
        Files.write(new File(app, "shaderpack.bin").toPath(), "pack".getBytes("UTF-8"));
        File learned = new File(app, "shaderlearned");
        learned.mkdirs();
        Files.write(new File(learned, "0123456789abcdef.bin").toPath(), "learned".getBytes("UTF-8"));
        Set<String> sm2 = new HashSet<>();
        for (File file : DataCleanup.planShaders(root, app)) sm2.add(file.getName().toLowerCase());
        check(sm2.equals(new HashSet<>(Arrays.asList("effects20.dat", "effects20.hdr"))), "sm2 " + sm2);
        Files.write(new File(app, DataCleanup.RETIRED_MARKER).toPath(),
            "shaderpack.bin\nshadercache/[0-9a-f]{16}.bin\nshadercache/not-a-real-rule\n".getBytes("UTF-8"));
        Set<String> names = new HashSet<>();
        for (File file : DataCleanup.planShaders(root, app)) names.add(file.getName());
        check(names.equals(new HashSet<>(Arrays.asList("0123456789abcdef.bin", "EFFECTS20.HDR", "effects20.dat", "shaderpack.bin"))),
            "retired " + names);
        DataCleanup.Result freed = DataCleanup.applyShaders(root, app, null, false);
        check(freed.freed == "sm2-dat".length() + "sm2-hdr".length() + "answer".length() + "pack".length(), "shader freed " + freed.freed);
        for (Map.Entry<String, byte[]> entry : kept.entrySet())
            check(Arrays.equals(Files.readAllBytes(new File(cache, entry.getKey()).toPath()), entry.getValue()), entry.getKey());
        check(Arrays.equals(Files.readAllBytes(new File(packaged, "notes.txt").toPath()), "keep".getBytes("UTF-8")), "notes");
        check(Arrays.equals(Files.readAllBytes(new File(learned, "0123456789abcdef.bin").toPath()), "learned".getBytes("UTF-8")), "learned");
        check(!new File(cache, "effects20.dat").exists(), "sm2 removed");
        Files.write(new File(cache, "effects20.dat").toPath(), "sm2".getBytes("UTF-8"));
        Files.write(new File(cache, "effects30.dat").toPath(), "sm3".getBytes("UTF-8"));
        DataCleanup.Control stop = new DataCleanup.Control() {
            public boolean cancelled() { return true; }
            public void progress(long done, long total) { }
        };
        try {
            DataCleanup.applyShaders(root, null, stop, false);
            throw new AssertionError("shader cancel accepted");
        } catch (DataCleanup.Cancelled expected) { }
        check(new String(Files.readAllBytes(new File(cache, "effects20.dat").toPath()), "UTF-8").equals("sm2"), "shader cancel");
        check(new String(Files.readAllBytes(new File(cache, "effects30.dat").toPath()), "UTF-8").equals("sm3"), "shader keep");
    }

    private static void lock(File root) throws Exception {
        reset(root);
        File data = install(root);
        File target = new File(data, "Sounds.vfs");
        DataCleanup.pack(target, sample());
        try (java.io.RandomAccessFile raf = new java.io.RandomAccessFile(target, "rw");
             FileChannel channel = raf.getChannel();
             FileLock held = channel.lock(0L, Long.MAX_VALUE, false)) {
            check(held != null && DataCleanup.inUse(target), "exclusive lock was not reported");
        }
    }

    private static void rates(File temp) throws Exception {
        check(DataCleanup.clampSoundRate(22, true) == 44, "clamp 22");
        check(DataCleanup.clampSoundRate(22, false) == 22, "keep 22");
        check(DataCleanup.clampSoundRate(44, true) == 44, "keep 44");
        check(DataCleanup.clampSoundRate(0, false) == 22, "low default");
        check(DataCleanup.clampSoundRate(99, false) == 44, "high default");
        File empty = new File(temp, "empty");
        empty.mkdirs();
        check(!DataCleanup.highAudioOnly(empty), "non-install");
        check(DataCleanup.immutableSource(new File("D:/!!!to_upload/the void/work-russian")), "immutable");
        check(!DataCleanup.immutableSource(new File(temp, "game")), "workspace is mutable");
    }

    private static void realEditions() throws Exception {
        File[] sources = {
            new File("D:/!!!to_upload/the void/work-russian"),
            new File("D:/!!!to_upload/the void/work-polish")
        };
        long[] sounds = {374563970L, 413018699L};
        int[] files = {1672, 1489};
        for (File source : sources)
            if (!new File(source, "data/Sounds.vfs").isFile()) {
                System.out.println("SKIP real editions");
                return;
            }
        Map<File, long[]> stamps = new HashMap<>();
        String[] relative = {"data/Sounds.vfs", "data/sounds.001.vfs", "data/Effects.vfs", "Void/Cache/effects20.dat",
            "Void/Cache/effects30.dat", "Void/Cache/vs3_0.db"};
        for (File source : sources) {
            for (String name : relative) {
                File file = new File(source, name);
                if (!file.isFile()) continue;
                stamps.put(file, new long[] {Files.getLastModifiedTime(file.toPath()).toMillis(), file.length()});
            }
        }
        for (int i = 0; i < sources.length; i++) {
            DataCleanup.Report report = DataCleanup.plan(sources[i], null);
            System.out.println(sources[i].getName() + " sounds_reclaimable=" + report.soundBytes
                + " files=" + report.soundFiles + " unique=" + report.unique.size()
                + " shaders_reclaimable=" + report.shaderBytes + " shader_files=" + report.shaderFiles);
            check(report.soundBytes == sounds[i], sources[i].getName() + " sounds " + report.soundBytes);
            check(report.soundFiles == files[i] && report.unique.isEmpty(), sources[i].getName() + " files");
            check(report.shaderBytes == 33802806L && report.shaderFiles == 12, sources[i].getName() + " shaders " + report.shaderBytes);
            try {
                DataCleanup.applySounds(sources[i], null, null, null, false);
                throw new AssertionError("immutable apply accepted");
            } catch (DataCleanup.Failure e) { check("immutable".equals(e.code), e.code); }
            try {
                DataCleanup.applyShaders(sources[i], null, null, false);
                throw new AssertionError("immutable shaders accepted");
            } catch (DataCleanup.Failure e) { check("immutable".equals(e.code), e.code); }
            try {
                DataCleanup.discardPrepared(sources[i]);
                throw new AssertionError("immutable discard accepted");
            } catch (DataCleanup.Failure e) { check("immutable".equals(e.code), e.code); }
            try {
                DataCleanup.recoverForLaunch(sources[i]);
                throw new AssertionError("immutable recover accepted");
            } catch (DataCleanup.Failure e) { check("immutable".equals(e.code), e.code); }
        }
        for (Map.Entry<File, long[]> entry : stamps.entrySet()) {
            File file = entry.getKey();
            check(Files.getLastModifiedTime(file.toPath()).toMillis() == entry.getValue()[0], "mtime " + file.getName());
            check(file.length() == entry.getValue()[1], "size " + file.getName());
        }
    }

    private static DataCleanup.VDir sample() {
        DataCleanup.VDir root = dir("");
        root.files.add(file("physics.xml", "<physics/>"));
        root.files.add(file("ui#22.ogg", "low-ui"));
        root.files.add(file("ui#44.ogg", "high-ui-bytes"));
        root.files.add(file("only#22.ogg", "unique-low"));
        root.files.add(file("Foo#22.ogg", "low-foo"));
        root.files.add(file("foo#44.ogg", "HIGH-FOO"));
        DataCleanup.VDir voices = dir("voices");
        voices.files.add(file("line#22.ogg", "low-line"));
        voices.files.add(file("line#44.ogg", "high-line"));
        voices.files.add(file("note.txt", "keep-note"));
        root.dirs.add(voices);
        root.dirs.add(dir("empty"));
        return root;
    }

    private static String expectedPayload(String name) {
        if (name.equals("physics.xml")) return "<physics/>";
        if (name.equals("ui#44.ogg")) return "high-ui-bytes";
        if (name.equals("only#22.ogg")) return "unique-low";
        if (name.equals("foo#44.ogg")) return "HIGH-FOO";
        if (name.equals("voices\\line#44.ogg")) return "high-line";
        if (name.equals("voices\\note.txt")) return "keep-note";
        throw new AssertionError(name);
    }

    private static DataCleanup.VDir dir(String name) { return new DataCleanup.VDir(name); }

    private static DataCleanup.VFile file(String name, String payload) {
        byte[] bytes = payload.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        return DataCleanup.file(name, bytes, 11, 0, 22, 33);
    }

    private static File install(File root) throws IOException {
        File data = new File(root, "data");
        data.mkdirs();
        Files.write(new File(data, "info.xml").toPath(), "<Info><Game EngTitle=\"Turgor\" /></Info>".getBytes("UTF-8"));
        return data;
    }

    private static void reset(File root) throws IOException {
        if (root.exists()) deleteTree(root);
        root.mkdirs();
    }

    private static void deleteTree(File file) throws IOException {
        if (Files.isSymbolicLink(file.toPath()) || DataCleanup.linkish(file)) {
            Files.deleteIfExists(file.toPath());
            return;
        }
        File[] kids = file.listFiles();
        if (kids != null) for (File kid : kids) deleteTree(kid);
        Files.deleteIfExists(file.toPath());
    }

    private static Map<String, long[]> meta(File path) throws IOException {
        Map<String, long[]> out = new HashMap<>();
        for (DataCleanup.Entry entry : DataCleanup.archiveFiles(DataCleanup.parseContainer(path).root))
            out.put(entry.file.name, new long[] {entry.file.unknown3, entry.file.zero, entry.file.unknown1, entry.file.unknown2});
        return out;
    }

    private static boolean metaOf(DataCleanup.VFile file, long[] meta) {
        return file.unknown3 == meta[0] && file.zero == meta[1] && file.unknown1 == meta[2] && file.unknown2 == meta[3];
    }

    private static List<String> names(List<DataCleanup.Entry> entries) {
        List<String> names = new java.util.ArrayList<>();
        for (DataCleanup.Entry entry : entries) names.add(entry.name);
        return names;
    }

    private static String slice(byte[] payload, DataCleanup.VFile file) {
        return new String(sliceBytes(payload, file), java.nio.charset.StandardCharsets.UTF_8);
    }

    private static byte[] sliceBytes(byte[] payload, DataCleanup.VFile file) {
        int from = (int) file.offset;
        return Arrays.copyOfRange(payload, from, from + (int) file.size);
    }

    private static String sha(byte[] bytes) throws Exception {
        byte[] raw = MessageDigest.getInstance("SHA-256").digest(bytes);
        char[] digits = "0123456789abcdef".toCharArray();
        char[] out = new char[raw.length * 2];
        for (int i = 0; i < raw.length; i++) {
            int value = raw[i] & 0xFF;
            out[i * 2] = digits[value >>> 4];
            out[i * 2 + 1] = digits[value & 0xF];
        }
        return new String(out);
    }

    private static void mklink(File link, File target) throws Exception {
        Process process = new ProcessBuilder("cmd.exe", "/c", "mklink", "/J", link.getAbsolutePath(), target.getAbsolutePath())
            .redirectErrorStream(true).start();
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        InputStream in = process.getInputStream();
        byte[] buf = new byte[256];
        int n;
        while ((n = in.read(buf)) >= 0) output.write(buf, 0, n);
        if (process.waitFor() != 0) throw new IOException(output.toString("UTF-8"));
    }

    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
        checks++;
    }
}
