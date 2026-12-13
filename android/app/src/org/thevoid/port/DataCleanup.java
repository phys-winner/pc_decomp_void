package org.thevoid.port;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Optional removal of lower-quality sounds and of obsolete shader files.
 *  Plain Java: the desktop tests and the Android launcher share this class.
 *  A 22 kHz sound is removed only when a readable 44 kHz copy of the same
 *  name exists. Saves and settings are never written here. */
final class DataCleanup {
    static final String AUDIO_MARKER = ".port-audio-44k-only";
    static final String AUDIO_JOURNAL = ".port-audio-cleanup.journal";
    static final String JOURNAL_VERSION = "3";
    static final String SHADER_JOURNAL = ".port-shader-cleanup.journal";
    static final String RETIRED_MARKER = "shader-assets-retired";
    private static final String[] SM2_NAMES = {
        "effects20.dat", "effects20.hdr", "effects20h.dat", "effects20h.hdr",
        "effects2a.dat", "effects2a.hdr", "effects2ah.dat", "effects2ah.hdr",
        "effects2b.dat", "effects2b.hdr", "effects2bh.dat", "effects2bh.hdr"
    };
    private static final Set<String> SM2 = new HashSet<>();
    private static final Pattern SOUND_BANK = Pattern.compile("(?i)^sounds(?:\\.(\\d+))?\\.vfs$");
    private static final Pattern RATE22 = Pattern.compile("(?i)^(.*)[#]22\\.ogg$");
    private static final Pattern HEX_BIN = Pattern.compile("(?i)^[0-9a-f]{16}\\.bin$");
    private static final Pattern HEX_ERR = Pattern.compile("(?i)^[0-9a-f]{16}\\.err$");
    private static final Pattern SHA256_HEX = Pattern.compile("[0-9a-f]{64}");
    private static final Set<String> EXACT_RETIRED = new HashSet<>(Arrays.asList(
        "shaderpack.bin", "shaderpack.txt", "shadercache/index.txt", "shadercache/apk"));
    private static final String PATTERN_BIN = "shadercache/[0-9a-f]{16}.bin";
    private static final String PATTERN_ERR = "shadercache/[0-9a-f]{16}.err";
    private static final String IMMUTABLE = "d:/!!!to_upload";
    private static final int CHUNK = 1024 * 1024;

    static {
        for (String name : SM2_NAMES) SM2.add(name);
    }

    static class Failure extends IOException {
        final String code;
        Failure(String code, String detail) {
            super(detail == null || detail.isEmpty() ? code : detail);
            this.code = code;
        }
    }

    static final class Cancelled extends Failure {
        Cancelled() { super("cancelled", "cancelled"); }
    }

    interface Control {
        boolean cancelled();
        void progress(long done, long total);
    }

    interface Phase {
        void on(String name, File detail) throws IOException;
    }

    interface FreeSpace {
        long bytes(File path);
    }

    static final class VFile {
        final String name;
        long size, offset, unknown3, zero, unknown1, unknown2;
        byte[] payload;
        VFile(String name, long size, long offset, long unknown3, long zero, long unknown1, long unknown2) {
            this.name = name;
            this.size = size;
            this.offset = offset;
            this.unknown3 = unknown3;
            this.zero = zero;
            this.unknown1 = unknown1;
            this.unknown2 = unknown2;
        }
    }

    static final class VDir {
        final String name;
        final List<VFile> files = new ArrayList<>();
        final List<VDir> dirs = new ArrayList<>();
        VDir(String name) { this.name = name; }
    }

    static final class Entry {
        final String name;
        final VFile file;
        Entry(String name, VFile file) { this.name = name; this.file = file; }
    }

    static final class Parsed {
        final VDir root;
        final long directoryEnd;
        Parsed(VDir root, long directoryEnd) { this.root = root; this.directoryEnd = directoryEnd; }
    }

    static final class Report {
        final long soundBytes;
        final int soundFiles;
        final List<String> unique;
        final boolean hadBanks;
        final boolean highAudio;
        final long shaderBytes;
        final int shaderFiles;
        final String soundState;
        final boolean shaderPending;
        Report(long soundBytes, int soundFiles, List<String> unique, boolean hadBanks, boolean highAudio,
               long shaderBytes, int shaderFiles, String soundState, boolean shaderPending) {
            this.soundBytes = soundBytes;
            this.soundFiles = soundFiles;
            this.unique = unique;
            this.hadBanks = hadBanks;
            this.highAudio = highAudio;
            this.shaderBytes = shaderBytes;
            this.shaderFiles = shaderFiles;
            this.soundState = soundState;
            this.shaderPending = shaderPending;
        }
    }

    static final class Result {
        final long freed;
        final boolean resumed;
        final List<String> unique;
        Result(long freed, boolean resumed, List<String> unique) {
            this.freed = freed;
            this.resumed = resumed;
            this.unique = unique == null ? new ArrayList<String>() : unique;
        }
    }

    private static final class BankPlan {
        final File path;
        final VDir tree;
        final Set<VFile> drop;
        final long freed, newSize;
        BankPlan(File path, VDir tree, Set<VFile> drop, long freed, long newSize) {
            this.path = path;
            this.tree = tree;
            this.drop = drop;
            this.freed = freed;
            this.newSize = newSize;
        }
    }

    private static final class SoundPlan {
        long bytes;
        int files;
        final List<String> unique = new ArrayList<>();
        final List<BankPlan> banks = new ArrayList<>();
        final List<File> loose = new ArrayList<>();
        boolean hadBanks, highAudio;
    }

    private static final class Journal {
        String version = "";
        String kind = "";
        String state = "";
        final List<String> bank = new ArrayList<>();
        final List<String> loose = new ArrayList<>();
        final List<String> proof = new ArrayList<>();
        final List<Proof> parsed = new ArrayList<>();
        boolean proofBeforeDone;
        boolean unknown;
    }

    private DataCleanup() { }

    static Report plan(File install, File appFiles) throws IOException {
        SoundPlan sounds = planSounds(install);
        List<File> shaders = planShaders(install, appFiles);
        long shaderBytes = 0;
        for (File file : shaders) shaderBytes += file.length();
        return new Report(sounds.bytes, sounds.files, sounds.unique, sounds.hadBanks, sounds.highAudio,
            shaderBytes, shaders.size(), soundState(install), shaderPending(install));
    }

    static int clampSoundRate(int rate, boolean highAudio) {
        int resolved = rate < 33 ? 22 : 44;
        return highAudio ? 44 : resolved;
    }

    /** The marker of a finished cleanup, or data that never had the 22 kHz copies
     *  (an archive published without them has no marker). */
    static boolean highAudioOnly(File root) {
        try {
            File data = installData(root);
            return regularFile(new File(data, AUDIO_MARKER)) || withoutLowSounds(root, data);
        } catch (IOException e) {
            return false;
        }
    }

    /** True when a sound bank or the loose sound folder holds #44.ogg sounds and no #22.ogg.
     *  Each source counts alone: a loose translation without 22 kHz sounds over a full bank
     *  would otherwise play the bank's untranslated 22 kHz copies. Only names are read. */
    private static boolean withoutLowSounds(File root, File data) throws IOException {
        /* An unfinished cleanup can still be rolled back; its recovery decides. */
        if (new File(data, AUDIO_JOURNAL).exists()) return false;
        for (File bank : soundBanks(data)) {
            boolean[] rates = new boolean[2];
            try (DataInputStream in = new DataInputStream(new BufferedInputStream(new FileInputStream(bank), 1 << 16))) {
                if (in.readInt() != 0x4C503243) continue;   /* LP2C */
                bankRates(in, rates, 0);
            } catch (EOFException e) {
                continue;   /* a damaged bank proves nothing */
            }
            if (rates[1] && !rates[0]) return true;
        }
        for (File folder : looseRoots(root, data)) {
            boolean[] rates = new boolean[2];
            looseRates(folder, rates, 0);
            if (rates[1] && !rates[0]) return true;
        }
        return false;
    }

    private static void bankRates(DataInputStream in, boolean[] rates, int depth) throws IOException {
        if (depth > 32) throw new Failure("malformed", "sound archive is nested too deeply");
        int dirs = Integer.reverseBytes(in.readInt()), files = Integer.reverseBytes(in.readInt());
        if (dirs < 0 || files < 0) throw new Failure("malformed", "bad sound archive directory");
        byte[] name = new byte[255], meta = new byte[24];
        for (int i = 0; i < files; i++) {
            int length = in.readUnsignedByte();
            in.readFully(name, 0, length);
            in.readFully(meta);
            rate(new String(name, 0, length, StandardCharsets.ISO_8859_1), rates);
            if (rates[0]) return;
        }
        for (int i = 0; i < dirs && !rates[0]; i++) {
            in.readFully(name, 0, in.readUnsignedByte());
            bankRates(in, rates, depth + 1);
        }
    }

    private static void looseRates(File folder, boolean[] rates, int depth) {
        String[] names = folder.list();
        if (names == null || depth > 32) return;
        for (String name : names) {
            if (rates[0]) return;
            if (name.indexOf('.') >= 0) { rate(name, rates); continue; }   /* no stat per sound */
            File kid = new File(folder, name);
            if (kid.isDirectory() && !linkish(kid)) looseRates(kid, rates, depth + 1);
        }
    }

    private static void rate(String name, boolean[] rates) {
        String lower = name.toLowerCase(Locale.ROOT);
        if (lower.endsWith("#22.ogg")) rates[0] = true;
        else if (lower.endsWith("#44.ogg")) rates[1] = true;
    }

    static boolean immutableSource(File path) {
        String text = norm(path.getAbsolutePath());
        return text.equals(IMMUTABLE) || text.startsWith(IMMUTABLE + "/");
    }

    static Result applySounds(File root, Control control, Phase phase, FreeSpace space, boolean gameRunning) throws IOException {
        if (gameRunning) throw new Failure("running", "the game is running");
        if (immutableSource(root)) throw new Failure("immutable", "refusing an immutable source tree");
        File data = installData(root);
        if (recoverForLaunch(root, phase)) return new Result(0, true, null);
        Journal journal = readJournal(new File(data, AUDIO_JOURNAL));
        if (journal != null && "prepared".equals(journal.state)) {
            requireJournal(journal);
            List<File> banks = banksFromJournal(root, data, journal);
            List<File> loose = looseFromJournal(root, journal);
            return commitSounds(root, data, banks, control, phase, gameRunning, null, loose);
        }
        for (File bank : soundBanks(data)) {
            if (bakPath(bank).exists()) continue;
            for (File extra : new File[] {nextPath(bank), receiptPath(bank)}) {
                if (extra.exists() && !linkish(extra)) Files.delete(extra.toPath());
            }
        }
        SoundPlan planned = planSounds(root);
        if (planned.banks.isEmpty() && planned.loose.isEmpty()) {
            if (planned.unique.isEmpty() && planned.hadBanks) writeMarker(data);
            return new Result(0, false, planned.unique);
        }
        long needed = 1L << 20;
        for (BankPlan bank : planned.banks) needed += bank.newSize;
        long free = space != null ? space.bytes(data) : data.getUsableSpace();
        if (free < needed) throw new Failure("space", "not enough free space");
        List<File> idle = new ArrayList<>();
        for (BankPlan bank : planned.banks) idle.add(bank.path);
        idle.addAll(planned.loose);
        checkIdle(idle, gameRunning);
        for (BankPlan bank : planned.banks) requireInside(root, bank.path);
        for (File file : planned.loose) requireInside(root, file);
        long total = 0;
        for (BankPlan bank : planned.banks)
            for (Entry entry : archiveFiles(bank.tree))
                if (!bank.drop.contains(entry.file)) total += entry.file.size;
        long[] done = new long[] {0};
        List<File> built = new ArrayList<>();
        List<File> partial = new ArrayList<>();
        try {
            for (BankPlan bank : planned.banks) {
                File dest = nextPath(bank.path);
                partial.add(dest);
                if (dest.exists()) removeFile(dest);
                Written written = writeReplacement(bank.path, bank.tree, bank.drop, dest, control, done, total);
                String digest = verifyReplacement(bank.path, bank.tree, dest, bank.drop, written.kept, written.digests);
                writeReceipt(bank.path, digest, dest.length());
                built.add(bank.path);
                if (phase != null) phase.on("next-validated", bank.path);
            }
            List<File> bankPaths = new ArrayList<>();
            for (BankPlan bank : planned.banks) bankPaths.add(bank.path);
            writeJournal(new File(data, AUDIO_JOURNAL), "prepared", bankPaths, planned.loose, root);
        } catch (RuntimeException | IOException e) {
            if (!new File(data, AUDIO_JOURNAL).exists()) {
                for (File dest : partial)
                    if (dest.exists() && !linkish(dest)) Files.delete(dest.toPath());
                cleanupPrepared(built);
            }
            throw e;
        }
        List<File> bankPaths = new ArrayList<>();
        for (BankPlan bank : planned.banks) bankPaths.add(bank.path);
        Result result = commitSounds(root, data, bankPaths, control, phase, gameRunning, planned.bytes, planned.loose);
        return new Result(result.freed, false, planned.unique);
    }

    static boolean discardPrepared(File root) throws IOException {
        if (immutableSource(root)) throw new Failure("immutable", "refusing an immutable source tree");
        File data = installData(root);
        File journalFile = new File(data, AUDIO_JOURNAL);
        if (linkish(journalFile)) throw new Failure("unsafe", "refusing a link or junction");
        Journal journal = readJournal(journalFile);
        if (journal == null) return false;
        requireJournal(journal);
        if (!"prepared".equals(journal.state)) throw new Failure("io", "sound cleanup already replaced a bank");
        List<File> banks = banksFromJournal(root, data, journal);
        looseFromJournal(root, journal);
        for (File bank : banks)
            if (bakPath(bank).exists() || !bank.exists())
                throw new Failure("io", "sound cleanup already replaced a bank");
        cleanupPrepared(banks);
        removeFile(new File(data, AUDIO_JOURNAL));
        return true;
    }

    static Result applyShaders(File root, File appFiles, Control control, boolean gameRunning) throws IOException {
        if (gameRunning) throw new Failure("running", "the game is running");
        if (immutableSource(root)) throw new Failure("immutable", "refusing an immutable source tree");
        File data = installData(root);
        long recovered = recoverShaders(root, data);
        List<File> files = planShaders(root, appFiles);
        if (files.isEmpty()) return new Result(recovered, false, null);
        checkIdle(files, gameRunning);
        File cache = cacheDir(root);
        for (File file : files) requireInside(under(root, file) ? root : appFiles, file);
        File holding = new File(cache, ".port-removed");
        if (holding.exists() && linkish(holding)) throw new Failure("unsafe", "refusing a link or junction");
        List<File> originals = new ArrayList<>();
        List<File> moved = new ArrayList<>();
        try {
            if (!holding.exists()) Files.createDirectories(holding.toPath());
            for (int index = 0; index < files.size(); index++) {
                if (control != null && control.cancelled()) throw new Cancelled();
                File file = files.get(index);
                originals.add(file);
                if (under(cache, file)) {
                    File dest = new File(holding, file.getName());
                    replace(file, dest);
                    moved.add(dest);
                } else {
                    moved.add(null);
                }
                if (control != null) control.progress(index + 1L, files.size());
            }
            writeText(new File(data, SHADER_JOURNAL), "version=1\nstate=moved\n");
            long freed = 0;
            for (int i = 0; i < originals.size(); i++) {
                File target = moved.get(i) != null ? moved.get(i) : originals.get(i);
                if (linkish(target)) throw new Failure("unsafe", "refusing a link or junction");
                freed += target.length();
                removeFile(target);
            }
            if (holding.exists()) {
                String[] left = holding.list();
                if (left != null && left.length == 0) holding.delete();
            }
            removeFile(new File(data, SHADER_JOURNAL));
            return new Result(freed + recovered, false, null);
        } catch (RuntimeException | IOException e) {
            for (int i = 0; i < originals.size() && i < moved.size(); i++) {
                File dest = moved.get(i);
                File original = originals.get(i);
                if (dest != null && dest.exists() && !original.exists()) replace(dest, original);
            }
            if (holding.exists()) {
                String[] left = holding.list();
                if (left != null && left.length == 0) holding.delete();
            }
            File journal = new File(data, SHADER_JOURNAL);
            if (journal.exists() && !linkish(journal)) Files.delete(journal.toPath());
            throw e;
        }
    }

    static Parsed parseContainer(File path) throws IOException {
        try (RandomAccessFile in = new RandomAccessFile(path, "r")) {
            byte[] magic = new byte[4];
            try {
                in.readFully(magic);
            } catch (EOFException e) {
                throw new Failure("malformed", "truncated sound archive");
            }
            if (!Arrays.equals(magic, new byte[] {'L', 'P', '2', 'C'}))
                throw new Failure("malformed", "not a sound archive");
            VDir root = parseDir(in, "");
            return new Parsed(root, in.getFilePointer());
        } catch (Failure e) {
            throw e;
        } catch (EOFException e) {
            throw new Failure("malformed", "truncated sound archive");
        } catch (IOException e) {
            throw new Failure("io", e.getMessage() == null ? "io" : e.getMessage());
        }
    }

    static List<Entry> archiveFiles(VDir root) {
        List<Entry> found = new ArrayList<>();
        walkFiles(root, "", found);
        return found;
    }

    static byte[] directoryBytes(VDir root) throws IOException {
        ByteList out = new ByteList();
        out.add((byte) 'L');
        out.add((byte) 'P');
        out.add((byte) '2');
        out.add((byte) 'C');
        writeDir(root, out);
        return out.toArray();
    }

    static void pack(File path, VDir root) throws IOException {
        List<Entry> files = archiveFiles(root);
        for (Entry entry : files) {
            entry.file.size = entry.file.payload == null ? 0 : entry.file.payload.length;
            entry.file.offset = 0;
        }
        long offset = directoryBytes(root).length;
        for (Entry entry : files) {
            entry.file.size = entry.file.payload == null ? 0 : entry.file.payload.length;
            entry.file.offset = offset;
            offset += entry.file.size;
        }
        byte[] directory = directoryBytes(root);
        if (path.getParentFile() != null) Files.createDirectories(path.getParentFile().toPath());
        try (FileOutputStream out = new FileOutputStream(path)) {
            out.write(directory);
            for (Entry entry : files)
                if (entry.file.payload != null) out.write(entry.file.payload);
        }
    }

    static VFile file(String name, byte[] payload, long unknown3, long zero, long unknown1, long unknown2) {
        VFile item = new VFile(name, payload == null ? 0 : payload.length, 0, unknown3, zero, unknown1, unknown2);
        item.payload = payload;
        return item;
    }

    static void requireInside(File root, File path) throws IOException {
        File current = path;
        while (current != null) {
            if (linkish(current) && !systemPathAlias(current))
                throw new Failure("unsafe", "refusing a link or junction");
            File parent = current.getParentFile();
            if (parent == null) break;
            if (parent.getAbsolutePath().equalsIgnoreCase(current.getAbsolutePath())) break;
            current = parent;
        }
        Path rootPath = root.toPath().toAbsolutePath().normalize();
        if (!path.toPath().toAbsolutePath().normalize().startsWith(rootPath))
            throw new Failure("unsafe", "path is outside the installation");
        if (path.exists()) {
            if (!path.getCanonicalFile().toPath().startsWith(root.getCanonicalFile().toPath()))
                throw new Failure("unsafe", "path resolves outside the installation");
        }
    }

    /** Exact OS-owned aliases above an install or the app's files directory.
     *  Storage aliases are always those four nodes. App-data aliases are only
     *  /data/user/0 and /data/data, and only when both canonicalize to the same
     *  path. A canonical failure allows nothing. Other users and inner links stay refused. */
    private static boolean systemPathAlias(File file) {
        if (File.separatorChar != '/') return false;
        String path = file.getAbsoluteFile().toPath().normalize().toString();
        return osOwnedAlias(path, appDataAliasesAgree());
    }

    static boolean osOwnedAlias(String path, boolean appDataAliasesAgree) {
        if (path.equals("/sdcard") || path.equals("/mnt/sdcard")
                || path.equals("/storage/self") || path.equals("/storage/self/primary"))
            return true;
        if (path.equals("/data/user/0") || path.equals("/data/data"))
            return appDataAliasesAgree;
        return false;
    }

    private static boolean appDataAliasesAgree() {
        try {
            Path user = new File("/data/user/0").getCanonicalFile().toPath();
            Path data = new File("/data/data").getCanonicalFile().toPath();
            return user.equals(data);
        } catch (IOException e) {
            return false;
        } catch (SecurityException e) {
            return false;
        }
    }

    private static SoundPlan planSounds(File root) throws IOException {
        File data = installData(root);
        List<File> banks = soundBanks(data);
        Indexed indexed = indexBanks(banks);
        Map<String, File> loose = looseIndex(root, data);
        List<Removal> removals = new ArrayList<>();
        SoundPlan plan = new SoundPlan();
        for (Stored stored : indexed.stored) {
            for (Entry entry : archiveFiles(stored.tree)) {
                if (!RATE22.matcher(entry.name).matches()) continue;
                String other = counterpart(entry.name).toLowerCase(Locale.ROOT);
                boolean proven = bankContains(indexed.names, other);
                File twin = loose.get(other);
                if (twin != null && twin.length() > 0) proven = true;
                if (proven) removals.add(new Removal(stored.path, entry.file));
                else plan.unique.add(entry.name);
            }
        }
        List<File> looseRemovals = new ArrayList<>();
        Set<String> seenUnique = new HashSet<>();
        for (String name : plan.unique) seenUnique.add(name.toLowerCase(Locale.ROOT));
        List<String> looseKeys = new ArrayList<>(loose.keySet());
        java.util.Collections.sort(looseKeys);
        for (String relative : looseKeys) {
            if (!RATE22.matcher(relative).matches()) continue;
            String other = counterpart(relative).toLowerCase(Locale.ROOT);
            File self = loose.get(relative);
            boolean proven = bankContains(indexed.names, other)
                || (loose.containsKey(other) && loose.get(other).length() > 0);
            if (proven) looseRemovals.add(self);
            else if (!seenUnique.contains(relative)) {
                plan.unique.add(relative);
                seenUnique.add(relative);
            }
        }
        Map<File, Set<VFile>> dropIds = new HashMap<>();
        for (Removal removal : removals) {
            Set<VFile> drop = dropIds.get(removal.path);
            if (drop == null) {
                drop = new HashSet<>();
                dropIds.put(removal.path, drop);
            }
            drop.add(removal.file);
        }
        for (Stored stored : indexed.stored) {
            Set<VFile> drop = dropIds.containsKey(stored.path) ? dropIds.get(stored.path) : new HashSet<VFile>();
            if (drop.isEmpty()) continue;
            List<VFile> keptItems = new ArrayList<>();
            for (Entry entry : archiveFiles(stored.tree))
                if (!drop.contains(entry.file)) keptItems.add(entry.file);
            validateSpans(keptItems, stored.size);
            VDir kept = cloneDir(stored.tree, drop);
            Set<String> seen = new HashSet<>();
            long payload = 0;
            for (VFile item : keptItems) {
                String key = item.offset + ":" + item.size;
                if (!seen.add(key)) continue;
                payload += item.size;
            }
            long newSize = directoryBytes(kept).length + payload;
            if (newSize > stored.size) throw new Failure("malformed", "replacement would grow the sound archive");
            long freed = stored.size - newSize;
            plan.bytes += freed;
            plan.banks.add(new BankPlan(stored.path, stored.tree, drop, freed, newSize));
        }
        for (File file : looseRemovals) plan.bytes += file.length();
        plan.files = removals.size() + looseRemovals.size();
        plan.loose.addAll(looseRemovals);
        plan.hadBanks = !indexed.stored.isEmpty();
        plan.highAudio = highAudioOnly(root);
        return plan;
    }

    static List<File> planShaders(File root, File appFiles) throws IOException {
        installData(root);
        File cache = cacheDir(root);
        List<File> files = new ArrayList<>();
        if (cache.isDirectory() && !linkish(cache)) {
            requireInside(root, cache);
            File[] entries = cache.listFiles();
            if (entries != null) {
                for (File entry : entries) {
                    if (!SM2.contains(entry.getName().toLowerCase(Locale.ROOT))) continue;
                    requireInside(root, entry);
                    if (linkish(entry) || !regularFile(entry))
                        throw new Failure("unsafe", "refusing a link or junction");
                    files.add(entry);
                }
            }
        }
        files.addAll(retiredOutputs(appFiles));
        return files;
    }

    private static String soundState(File root) {
        try {
            Journal journal = readJournal(new File(installData(root), AUDIO_JOURNAL));
            return journal == null ? null : journal.state;
        } catch (IOException e) {
            return null;
        }
    }

    private static boolean shaderPending(File root) {
        try {
            File journal = new File(installData(root), SHADER_JOURNAL);
            return regularFile(journal) && readText(journal).contains("state=moved");
        } catch (IOException e) {
            return false;
        }
    }

    private static final class Removal {
        final File path;
        final VFile file;
        Removal(File path, VFile file) { this.path = path; this.file = file; }
    }

    private static final class Stored {
        final File path;
        final VDir tree;
        final long size;
        Stored(File path, VDir tree, long size) { this.path = path; this.tree = tree; this.size = size; }
    }

    private static final class Indexed {
        final List<Stored> stored = new ArrayList<>();
        final Map<String, List<Located>> names = new HashMap<>();
    }

    private static final class Located {
        final VFile file;
        final long bankSize;
        Located(VFile file, long bankSize) { this.file = file; this.bankSize = bankSize; }
    }

    private static final class Written {
        final VDir kept;
        final String[] digests;
        Written(VDir kept, String[] digests) { this.kept = kept; this.digests = digests; }
    }

    private static Indexed indexBanks(List<File> banks) throws IOException {
        Indexed indexed = new Indexed();
        for (File path : banks) {
            Parsed parsed = parseContainer(path);
            long size = path.length();
            for (Entry entry : archiveFiles(parsed.root)) {
                String key = entry.name.toLowerCase(Locale.ROOT);
                List<Located> list = indexed.names.get(key);
                if (list == null) {
                    list = new ArrayList<>();
                    indexed.names.put(key, list);
                }
                list.add(new Located(entry.file, size));
            }
            indexed.stored.add(new Stored(path, parsed.root, size));
        }
        return indexed;
    }

    private static boolean bankContains(Map<String, List<Located>> names, String key) {
        List<Located> list = names.get(key);
        if (list == null) return false;
        for (Located located : list)
            if (contained(located.bankSize, located.file) && located.file.size > 0) return true;
        return false;
    }

    private static boolean contained(long fileSize, VFile item) {
        long end = item.offset + item.size;
        return item.offset >= 0 && end >= item.offset && end <= fileSize;
    }

    private static void validateSpans(List<VFile> items, long fileSize) throws Failure {
        long[][] spans = new long[items.size()][2];
        for (int i = 0; i < items.size(); i++) {
            VFile item = items.get(i);
            if (!contained(fileSize, item)) throw new Failure("malformed", "a retained sound is outside the archive");
            spans[i][0] = item.offset;
            spans[i][1] = item.offset + item.size;
        }
        Arrays.sort(spans, new Comparator<long[]>() {
            public int compare(long[] a, long[] b) {
                int c = Long.compare(a[0], b[0]);
                return c != 0 ? c : Long.compare(a[1], b[1]);
            }
        });
        long[] previous = null;
        for (long[] span : spans) {
            if (previous != null && span[0] < previous[1] && (span[0] != previous[0] || span[1] != previous[1]))
                throw new Failure("malformed", "retained sounds overlap");
            previous = span;
        }
    }

    private static VDir cloneDir(VDir node, Set<VFile> drop) {
        VDir copied = new VDir(node.name);
        for (VFile item : node.files) {
            if (drop.contains(item)) continue;
            copied.files.add(new VFile(item.name, item.size, 0, item.unknown3, item.zero, item.unknown1, item.unknown2));
        }
        for (VDir child : node.dirs) copied.dirs.add(cloneDir(child, drop));
        return copied;
    }

    private static Written writeReplacement(File sourcePath, VDir tree, Set<VFile> drop, File dest, Control control,
                                            long[] done, long total) throws IOException {
        VDir kept = cloneDir(tree, drop);
        byte[] directory = directoryBytes(kept);
        if (directory.length > 0xFFFFFFFFL) throw new Failure("malformed", "sound archive is too large");
        List<VFile> originals = new ArrayList<>();
        for (Entry entry : archiveFiles(tree))
            if (!drop.contains(entry.file)) originals.add(entry.file);
        long sourceSize = sourcePath.length();
        for (VFile item : originals)
            if (!contained(sourceSize, item)) throw new Failure("malformed", "a retained sound is truncated");
        long offset = directory.length;
        String[] digests = new String[originals.size()];
        List<VFile> keptFiles = new ArrayList<>();
        for (Entry entry : archiveFiles(kept)) keptFiles.add(entry.file);
        Integer[] order = new Integer[originals.size()];
        for (int i = 0; i < order.length; i++) order[i] = i;
        Arrays.sort(order, new Comparator<Integer>() {
            public int compare(Integer a, Integer b) {
                VFile left = originals.get(a), right = originals.get(b);
                int c = Long.compare(left.offset, right.offset);
                if (c != 0) return c;
                c = Long.compare(left.size, right.size);
                return c != 0 ? c : Integer.compare(a, b);
            }
        });
        Map<String, long[]> placed = new HashMap<>();
        Map<String, String> placedHash = new HashMap<>();
        try (RandomAccessFile source = new RandomAccessFile(sourcePath, "r");
             FileOutputStream out = new FileOutputStream(dest)) {
            out.write(directory);
            for (int index : order) {
                VFile item = originals.get(index);
                String key = item.offset + ":" + item.size;
                if (placed.containsKey(key)) {
                    keptFiles.get(index).offset = placed.get(key)[0];
                    digests[index] = placedHash.get(key);
                    continue;
                }
                if (offset > 0xFFFFFFFFL) throw new Failure("malformed", "sound archive is too large");
                keptFiles.get(index).offset = offset;
                String digest = copyRange(source, out, item, control, done, total);
                digests[index] = digest;
                placed.put(key, new long[] {offset});
                placedHash.put(key, digest);
                offset += item.size;
            }
            out.flush();
            out.getFD().sync();
        }
        byte[] rewritten = directoryBytes(kept);
        if (rewritten.length != directory.length) throw new Failure("malformed", "sound archive directory changed size");
        try (RandomAccessFile out = new RandomAccessFile(dest, "rw")) {
            out.seek(0);
            out.write(rewritten);
            out.getFD().sync();
        }
        return new Written(kept, digests);
    }

    private static String copyRange(RandomAccessFile source, FileOutputStream out, VFile item, Control control,
                                    long[] done, long total) throws IOException {
        MessageDigest digest = sha256();
        byte[] block = new byte[CHUNK];
        long remaining = item.size;
        source.seek(item.offset);
        while (remaining > 0) {
            if (control != null && control.cancelled()) throw new Cancelled();
            int want = (int) Math.min(CHUNK, remaining);
            readFully(source, block, want);
            out.write(block, 0, want);
            digest.update(block, 0, want);
            remaining -= want;
            done[0] += want;
            if (control != null) control.progress(done[0], total);
        }
        return hex(digest.digest());
    }

    private static String verifyReplacement(File sourcePath, VDir original, File dest, Set<VFile> drop, VDir kept,
                                            String[] digests) throws IOException {
        long size = dest.length();
        Parsed parsed = parseContainer(dest);
        Set<String> dropped = new HashSet<>();
        for (Entry entry : archiveFiles(original))
            if (drop.contains(entry.file)) dropped.add(entry.name.toLowerCase(Locale.ROOT));
        List<Entry> left = new ArrayList<>();
        for (Entry entry : archiveFiles(original))
            if (!drop.contains(entry.file)) left.add(entry);
        List<Entry> right = archiveFiles(parsed.root);
        if (left.size() != right.size() || left.size() != digests.length)
            throw new Failure("malformed", "replacement dropped or added a sound");
        Set<String> present = new HashSet<>();
        for (Entry entry : right) present.add(entry.name.toLowerCase(Locale.ROOT));
        for (String name : dropped)
            if (present.contains(name)) throw new Failure("malformed", "a removed sound is still present");
        try (RandomAccessFile handle = new RandomAccessFile(dest, "r");
             RandomAccessFile source = new RandomAccessFile(sourcePath, "r")) {
            for (int i = 0; i < left.size(); i++) {
                VFile oldFile = left.get(i).file;
                VFile newFile = right.get(i).file;
                if (!left.get(i).name.equals(right.get(i).name) || oldFile.size != newFile.size
                        || oldFile.unknown3 != newFile.unknown3 || oldFile.zero != newFile.zero
                        || oldFile.unknown1 != newFile.unknown1 || oldFile.unknown2 != newFile.unknown2)
                    throw new Failure("malformed", "replacement changed a retained sound");
                if (!contained(size, newFile)) throw new Failure("malformed", "replacement offset is outside the archive");
                if (!hashRange(handle, newFile.offset, newFile.size).equals(digests[i])
                        || !hashRange(source, oldFile.offset, oldFile.size).equals(digests[i]))
                    throw new Failure("malformed", "replacement changed a retained sound");
            }
        }
        List<VFile> spans = new ArrayList<>();
        for (Entry entry : right) spans.add(entry.file);
        validateSpans(spans, size);
        return fileHash(dest);
    }

    private static Result commitSounds(File root, File data, List<File> banks, Control control, Phase phase,
                                       boolean gameRunning, Long plannedBytes, List<File> loose) throws IOException {
        if (loose == null) loose = new ArrayList<>();
        for (File bank : banks) {
            Receipt receipt = readReceipt(bank);
            File next = nextPath(bank);
            if (receipt == null || !regularFile(next) || !fileHash(next).equals(receipt.sha256) || receipt.size != next.length())
                throw new Failure("malformed", "prepared sound archive failed its check");
        }
        if (control != null && control.cancelled()) {
            if (readJournal(new File(data, AUDIO_JOURNAL)) != null) discardPrepared(root);
            else cleanupPrepared(banks);
            throw new Cancelled();
        }
        List<File> idle = new ArrayList<>(banks);
        idle.addAll(loose);
        checkIdle(idle, gameRunning);
        if (phase != null) phase.on("before-swap", data);
        writeJournal(new File(data, AUDIO_JOURNAL), "swapping", banks, loose, root);
        for (File bank : banks) {
            replace(bank, bakPath(bank));
            if (phase != null) phase.on("after-rename-away", bank);
            replace(nextPath(bank), bank);
        }
        for (File file : loose) replace(file, new File(file.getPath() + ".port-bak"));
        if (phase != null) phase.on("after-swap", data);
        for (File bank : banks) {
            Receipt receipt = readReceipt(bank);
            if (receipt == null || !fileHash(bank).equals(receipt.sha256) || receipt.size != bank.length()) {
                restoreAfterSwap(banks, loose);
                writeJournal(new File(data, AUDIO_JOURNAL), "prepared", banks, loose, root);
                throw new Failure("malformed", "replacement changed a retained sound");
            }
        }
        long freed = 0;
        for (File bank : banks) freed += bakPath(bank).length() - bank.length();
        for (File file : loose) freed += new File(file.getPath() + ".port-bak").length();
        if (plannedBytes != null && freed != plannedBytes.longValue()) {
            restoreAfterSwap(banks, loose);
            writeJournal(new File(data, AUDIO_JOURNAL), "prepared", banks, loose, root);
            throw new Failure("io", "sound files changed during removal");
        }
        List<Proof> proofs = new ArrayList<>();
        for (File bank : banks) {
            Receipt receipt = readReceipt(bank);
            if (receipt == null) throw new Failure("malformed", "prepared sound archive failed its check");
            proofs.add(new Proof(bank.getName(), receipt.sha256, receipt.size));
        }
        commitVerified(root, data, banks, loose, proofs, phase);
        return new Result(freed, false, null);
    }

    private static void restoreAfterSwap(List<File> banks, List<File> loose) throws IOException {
        for (File bank : banks) {
            File bak = bakPath(bank);
            File next = nextPath(bank);
            if (bak.exists() && bank.exists() && !next.exists()) {
                replace(bank, next);
                replace(bak, bank);
            } else if (bak.exists() && !bank.exists()) {
                replace(bak, bank);
            }
        }
        for (File file : loose) {
            File removed = new File(file.getPath() + ".port-bak");
            if (removed.exists() && !file.exists()) replace(removed, file);
        }
    }

    /** Finish or roll back an interrupted sound removal before the game opens the archives.
     *  No journal means no archive is read. Returns true when a removal was finished and the
     *  44100 marker is in place. A prepared copy is left for the player to finish. A committed
     *  journal is checked from its own hashes; the marker is not proof that this commit finished. */
    static boolean recoverForLaunch(File install) throws IOException {
        return recoverForLaunch(install, null);
    }

    static boolean recoverForLaunch(File root, Phase phase) throws IOException {
        if (immutableSource(root)) throw new Failure("immutable", "refusing an immutable source tree");
        File data = installData(root);
        File journalFile = new File(data, AUDIO_JOURNAL);
        if (linkish(journalFile)) throw new Failure("unsafe", "refusing a link or junction");
        if (!regularFile(journalFile)) return false;
        Journal journal = readJournal(journalFile);
        requireJournal(journal);
        List<File> banks = banksFromJournal(root, data, journal);
        List<File> loose = looseFromJournal(root, journal);
        if ("prepared".equals(journal.state)) {
            requirePreparedIdle(root, banks);
            return false;
        }
        if ("committed".equals(journal.state))
            return finishCommitted(root, data, journal, banks, loose, phase);
        return finishAudioSwap(root, data, banks, loose, phase);
    }

    private static void requirePreparedIdle(File root, List<File> banks) throws IOException {
        for (File bank : banks) {
            if (linkish(bank) || !regularFile(bank)) throw new Failure("io", "sound cleanup was interrupted");
            File bak = bakPath(bank);
            File next = nextPath(bank);
            if (linkish(bak) || linkish(next)) throw new Failure("unsafe", "refusing a link or junction");
            if (bak.exists()) throw new Failure("io", "sound cleanup was interrupted");
            if (next.exists()) requireInside(root, next);
        }
    }

    private static boolean finishAudioSwap(File root, File data, List<File> banks, List<File> loose, Phase phase) throws IOException {
        List<String> kinds = new ArrayList<>();
        for (File bank : banks) kinds.add(classifyBank(root, bank));
        List<String> looseKinds = classifyLoose(root, loose);
        boolean proofFailed = false;
        boolean needsOriginal = false;
        for (int i = 0; i < banks.size(); i++) {
            String kind = kinds.get(i);
            File bank = banks.get(i);
            if ("restore".equals(kind) || "original".equals(kind)) needsOriginal = true;
            else if ("swap".equals(kind) || "place-next".equals(kind)) {
                if (!receiptOk(bank, nextPath(bank))) proofFailed = true;
            } else if ("swapped".equals(kind)) {
                if (!receiptOk(bank, bank)) proofFailed = true;
            } else throw new Failure("io", "sound cleanup was interrupted");
        }
        if (proofFailed) failClosed(root, data, banks, loose);
        if (needsOriginal) return abandonPruned(data, banks, loose);
        for (int i = 0; i < banks.size(); i++) {
            File bank = banks.get(i);
            String kind = kinds.get(i);
            if ("swap".equals(kind)) {
                replace(bank, bakPath(bank));
                replace(nextPath(bank), bank);
            } else if ("place-next".equals(kind)) {
                replace(nextPath(bank), bank);
            }
        }
        for (int i = 0; i < loose.size(); i++) {
            if ("rename".equals(looseKinds.get(i)))
                replace(loose.get(i), new File(loose.get(i).getPath() + ".port-bak"));
        }
        if (phase != null) phase.on("recovered", root);
        List<Proof> proofs = new ArrayList<>();
        for (File bank : banks) {
            Receipt receipt = readReceipt(bank);
            if (receipt == null || !receiptOk(bank, bank)) failClosed(root, data, banks, loose);
            proofs.add(new Proof(bank.getName(), receipt.sha256, receipt.size));
        }
        commitVerified(root, data, banks, loose, proofs, phase);
        return true;
    }

    private static boolean finishCommitted(File root, File data, Journal journal, List<File> banks, List<File> loose,
                                           Phase phase) throws IOException {
        List<String> kinds = new ArrayList<>();
        for (File bank : banks) kinds.add(classifyBank(root, bank));
        List<String> looseKinds = classifyLoose(root, loose);
        for (String kind : kinds)
            if (!"swapped".equals(kind) && !"original".equals(kind))
                throw new Failure("malformed", "sound cleanup journal is corrupt");
        for (String kind : looseKinds)
            if (!"renamed".equals(kind) && !"gone".equals(kind))
                throw new Failure("malformed", "sound cleanup journal is corrupt");
        for (int i = 0; i < banks.size(); i++) {
            Proof proof = journal.parsed.get(i);
            File bank = banks.get(i);
            if (!regularFile(bank) || bank.length() != proof.size || !fileHash(bank).equals(proof.sha256))
                throw new Failure("malformed", "replacement changed a retained sound");
        }
        if (!markerCurrent(data)) writeMarker(data);
        deleteVerifiedBackups(root, data, banks, loose, phase);
        return true;
    }

    private static void commitVerified(File root, File data, List<File> banks, List<File> loose, List<Proof> proofs,
                                       Phase phase) throws IOException {
        File journal = new File(data, AUDIO_JOURNAL);
        writeJournal(journal, "committed", banks, loose, root, proofs);
        if (phase != null) phase.on("committed", journal);
        if (!markerCurrent(data)) writeMarker(data);
        deleteVerifiedBackups(root, data, banks, loose, phase);
    }

    private static void deleteVerifiedBackups(File root, File data, List<File> banks, List<File> loose, Phase phase)
            throws IOException {
        for (File bank : banks) {
            unlinkPresent(bakPath(bank), phase);
            unlinkPresent(receiptPath(bank), phase);
        }
        for (File file : loose) {
            File removed = new File(file.getPath() + ".port-bak");
            if (removed.exists() || Files.isSymbolicLink(removed.toPath())) requireInside(root, removed);
            unlinkPresent(removed, phase);
        }
        unlinkPresent(new File(data, AUDIO_JOURNAL), phase);
    }

    private static void unlinkPresent(File path, Phase phase) throws IOException {
        if (!path.exists() && !Files.isSymbolicLink(path.toPath())) return;
        removeFile(path);
        if (phase != null) phase.on("after-unlink", path);
    }

    private static String classifyBank(File root, File bank) throws IOException {
        File bak = bakPath(bank);
        File next = nextPath(bank);
        for (File extra : new File[] {bank, bak, next}) {
            if (linkish(extra)) throw new Failure("unsafe", "refusing a link or junction");
            if (extra.exists()) requireInside(root, extra);
        }
        boolean original = regularFile(bank);
        boolean hasBak = regularFile(bak);
        boolean hasNext = regularFile(next);
        if (original && hasBak && hasNext) throw new Failure("io", "sound cleanup was interrupted");
        if (!original && !hasBak && !hasNext) throw new Failure("io", "sound cleanup was interrupted");
        if (!original && hasBak && hasNext) return "place-next";
        if (!original && hasBak && !hasNext) return "restore";
        if (original && !hasBak && hasNext) return "swap";
        if (original && hasBak && !hasNext) return "swapped";
        if (original && !hasBak && !hasNext) return "original";
        throw new Failure("io", "sound cleanup was interrupted");
    }

    private static List<String> classifyLoose(File root, List<File> loose) throws IOException {
        List<String> kinds = new ArrayList<>();
        for (File file : loose) {
            File bak = new File(file.getPath() + ".port-bak");
            if (linkish(file) || linkish(bak)) throw new Failure("unsafe", "refusing a link or junction");
            if (file.exists()) requireInside(root, file);
            if (bak.exists()) requireInside(root, bak);
            boolean hasFile = regularFile(file);
            boolean hasBak = regularFile(bak);
            if (hasFile && hasBak) throw new Failure("io", "sound cleanup was interrupted");
            if (hasFile) kinds.add("rename");
            else if (hasBak) kinds.add("renamed");
            else kinds.add("gone");
        }
        return kinds;
    }

    private static void restoreOriginalFiles(List<File> banks, List<File> loose) throws IOException {
        for (File bank : banks) {
            File bak = bakPath(bank);
            File next = nextPath(bank);
            if (linkish(bank) || linkish(bak) || linkish(next)) throw new Failure("unsafe", "refusing a link or junction");
            if (!bank.exists() && regularFile(bak)) replace(bak, bank);
            else if (regularFile(bank) && regularFile(bak) && !next.exists()) {
                replace(bank, next);
                replace(bak, bank);
            }
        }
        for (File file : loose) {
            File removed = new File(file.getPath() + ".port-bak");
            if (linkish(file) || linkish(removed)) throw new Failure("unsafe", "refusing a link or junction");
            if (regularFile(removed) && !file.exists()) replace(removed, file);
        }
    }

    private static void failClosed(File root, File data, List<File> banks, List<File> loose) throws IOException {
        restoreOriginalFiles(banks, loose);
        writeJournal(new File(data, AUDIO_JOURNAL), "prepared", banks, loose, root);
        throw new Failure("malformed", "replacement changed a retained sound");
    }

    private static boolean abandonPruned(File data, List<File> banks, List<File> loose) throws IOException {
        restoreOriginalFiles(banks, loose);
        for (File bank : banks)
            if (!regularFile(bank)) throw new Failure("io", "sound cleanup was interrupted");
        for (File file : loose)
            if (!regularFile(file)) throw new Failure("io", "sound cleanup was interrupted");
        for (File bank : banks) {
            removeFile(bakPath(bank));
            removeFile(nextPath(bank));
            removeFile(receiptPath(bank));
        }
        for (File file : loose) removeFile(new File(file.getPath() + ".port-bak"));
        removeFile(new File(data, AUDIO_JOURNAL));
        return false;
    }

    private static boolean receiptOk(File bank, File path) throws IOException {
        Receipt receipt = readReceipt(bank);
        if (receipt == null || !regularFile(path)) return false;
        return fileHash(path).equals(receipt.sha256) && receipt.size == path.length();
    }

    private static boolean markerCurrent(File data) throws IOException {
        File path = new File(data, AUDIO_MARKER);
        return regularFile(path) && "44100\n".equals(readText(path));
    }

    private static long recoverShaders(File root, File data) throws IOException {
        File journal = new File(data, SHADER_JOURNAL);
        if (!regularFile(journal)) return 0;
        if (!readText(journal).contains("state=moved")) return 0;
        File holding = new File(cacheDir(root), ".port-removed");
        long freed = 0;
        if (holding.exists()) {
            if (linkish(holding) || !holding.isDirectory()) throw new Failure("unsafe", "refusing a link or junction");
            File[] entries = holding.listFiles();
            if (entries != null) {
                for (File entry : entries) {
                    if (linkish(entry) || !regularFile(entry)) throw new Failure("unsafe", "refusing a link or junction");
                    freed += entry.length();
                    Files.delete(entry.toPath());
                }
            }
            holding.delete();
        }
        removeFile(journal);
        return freed;
    }

    private static void checkIdle(List<File> paths, boolean gameRunning) throws IOException {
        if (gameRunning) throw new Failure("running", "the game is running");
        for (File path : paths)
            if (path.exists() && inUse(path)) throw new Failure("running", "a sound file is in use");
    }

    static boolean inUse(File path) {
        if (!path.isFile()) return false;
        try (RandomAccessFile raf = new RandomAccessFile(path, "r");
             java.nio.channels.FileChannel channel = raf.getChannel()) {
            java.nio.channels.FileLock lock = channel.tryLock(0L, Long.MAX_VALUE, true);
            if (lock == null) return true;
            lock.release();
            return false;
        } catch (java.nio.channels.OverlappingFileLockException e) {
            return true;
        } catch (IOException e) {
            String message = e.getMessage() == null ? "" : e.getMessage().toLowerCase(Locale.ROOT);
            return message.contains("being used") || message.contains("used by another");
        }
    }

    private static File installData(File root) throws IOException {
        requireInside(root, root);
        File data = child(root, "data");
        File info = child(data, "info.xml");
        requireInside(root, info);
        if (!regularFile(info)) throw new Failure("unsafe", "not a game installation");
        return data;
    }

    private static List<File> soundBanks(File data) throws IOException {
        File[] entries = data.listFiles();
        if (entries == null) throw new Failure("io", "sound folder is unreadable");
        List<File> banks = new ArrayList<>();
        List<int[]> order = new ArrayList<>();
        List<String> names = new ArrayList<>();
        for (File entry : entries) {
            Matcher match = SOUND_BANK.matcher(entry.getName());
            if (!match.matches()) continue;
            if (linkish(entry)) throw new Failure("unsafe", "refusing a link or junction");
            if (!regularFile(entry)) continue;
            int number = match.group(1) == null ? -1 : Integer.parseInt(match.group(1));
            banks.add(entry);
            order.add(new int[] {number, banks.size() - 1});
            names.add(entry.getName().toLowerCase(Locale.ROOT));
        }
        Integer[] indexes = new Integer[banks.size()];
        for (int i = 0; i < indexes.length; i++) indexes[i] = i;
        final List<int[]> numbers = order;
        final List<String> lowered = names;
        Arrays.sort(indexes, new Comparator<Integer>() {
            public int compare(Integer a, Integer b) {
                int c = Integer.compare(numbers.get(a)[0], numbers.get(b)[0]);
                return c != 0 ? c : lowered.get(a).compareTo(lowered.get(b));
            }
        });
        List<File> sorted = new ArrayList<>();
        for (int index : indexes) sorted.add(banks.get(index));
        return sorted;
    }

    private static Map<String, File> looseIndex(File install, File data) throws IOException {
        Map<String, File> found = new HashMap<>();
        for (File folder : looseRoots(install, data)) {
            requireInside(install, folder);
            walkLoose(install, folder, folder, found);
        }
        return found;
    }

    private static void walkLoose(File install, File root, File current, Map<String, File> found) throws IOException {
        if (linkish(current)) return;
        requireInside(install, current);
        File[] kids = current.listFiles();
        if (kids == null) return;
        for (File kid : kids) {
            if (linkish(kid)) continue;
            if (kid.isDirectory()) walkLoose(install, root, kid, found);
            else if (regularFile(kid)) {
                requireInside(install, kid);
                String relative = root.toPath().relativize(kid.toPath()).toString().replace('/', '\\');
                String key = relative.toLowerCase(Locale.ROOT);
                if (!found.containsKey(key)) found.put(key, kid);
            }
        }
    }

    /** data/Sounds wins completely. A game-root Sounds directory is used only when it is absent. */
    private static List<File> looseRoots(File install, File data) throws IOException {
        List<File> roots = new ArrayList<>();
        File sounds = soundsDir(data);
        if (sounds != null) roots.add(sounds);
        else {
            File rootSounds = rootSounds(install);
            if (rootSounds != null) roots.add(rootSounds);
        }
        File overrides = child(data, "overrides");
        if (linkish(overrides)) throw new Failure("unsafe", "refusing a link or junction");
        if (overrides.isDirectory()) {
            File extra = soundsDir(overrides);
            if (extra != null) roots.add(extra);
        }
        return roots;
    }

    private static File soundsDir(File directory) throws IOException {
        File folder = child(directory, "Sounds");
        if (linkish(folder)) throw new Failure("unsafe", "refusing a link or junction");
        return folder.isDirectory() ? folder : null;
    }

    private static File rootSounds(File install) throws IOException {
        File[] kids = install.listFiles();
        if (kids == null) return null;
        for (File entry : kids) {
            if (!entry.getName().equalsIgnoreCase("sounds")) continue;
            if (linkish(entry)) throw new Failure("unsafe", "refusing a link or junction");
            if (entry.isDirectory()) return entry;
        }
        return null;
    }

    private static List<File> retiredOutputs(File appFiles) throws IOException {
        List<File> found = new ArrayList<>();
        if (appFiles == null || immutableSource(appFiles) || linkish(appFiles) || !appFiles.isDirectory()) return found;
        File marker = new File(appFiles, RETIRED_MARKER);
        if (!regularFile(marker)) return found;
        Set<String> rules = retiredRules(marker);
        for (String name : new String[] {"shaderpack.bin", "shaderpack.txt"}) {
            if (!rules.contains(name)) continue;
            File file = new File(appFiles, name);
            if (regularFile(file)) found.add(file);
        }
        File cache = new File(appFiles, "shadercache");
        if (!cache.isDirectory() || linkish(cache)) return found;
        Set<String> wanted = new HashSet<>();
        if (rules.contains("shadercache/index.txt")) wanted.add("index.txt");
        if (rules.contains("shadercache/apk")) wanted.add("apk");
        boolean allowBin = rules.contains(PATTERN_BIN);
        boolean allowErr = rules.contains(PATTERN_ERR);
        File[] entries = cache.listFiles();
        if (entries == null) return found;
        for (File entry : entries) {
            if (!regularFile(entry)) continue;
            String lower = entry.getName().toLowerCase(Locale.ROOT);
            if (wanted.contains(lower) || (allowBin && HEX_BIN.matcher(entry.getName()).matches())
                    || (allowErr && HEX_ERR.matcher(entry.getName()).matches()))
                found.add(entry);
        }
        return found;
    }

    private static Set<String> retiredRules(File marker) throws IOException {
        Set<String> rules = new HashSet<>();
        for (String line : readText(marker).split("\n")) {
            line = line.trim();
            if (line.isEmpty() || line.startsWith("#")) continue;
            if (EXACT_RETIRED.contains(line) || PATTERN_BIN.equals(line) || PATTERN_ERR.equals(line)) rules.add(line);
        }
        return rules;
    }

    private static File cacheDir(File root) {
        return child(child(root, "Void"), "Cache");
    }

    private static VDir parseDir(RandomAccessFile in, String name) throws IOException {
        VDir node = new VDir(name);
        long dirCount = u32(in);
        long fileCount = u32(in);
        for (long i = 0; i < fileCount; i++) {
            String fileName = readName(in);
            long size = u32(in), unknown3 = u32(in), offset = u32(in), zero = u32(in), unknown1 = u32(in), unknown2 = u32(in);
            node.files.add(new VFile(fileName, size, offset, unknown3, zero, unknown1, unknown2));
        }
        for (long i = 0; i < dirCount; i++) node.dirs.add(parseDir(in, readName(in)));
        return node;
    }

    private static void walkFiles(VDir node, String prefix, List<Entry> out) {
        for (VFile item : node.files) out.add(new Entry(prefix + item.name, item));
        for (VDir child : node.dirs) walkFiles(child, prefix + child.name + "\\", out);
    }

    private static void writeDir(VDir node, ByteList out) throws IOException {
        u32(out, node.dirs.size());
        u32(out, node.files.size());
        for (VFile item : node.files) {
            encodeName(item.name, out);
            u32(out, item.size);
            u32(out, item.unknown3);
            u32(out, item.offset);
            u32(out, item.zero);
            u32(out, item.unknown1);
            u32(out, item.unknown2);
        }
        for (VDir child : node.dirs) {
            encodeName(child.name, out);
            writeDir(child, out);
        }
    }

    private static void encodeName(String name, ByteList out) throws IOException {
        byte[] raw = name.getBytes(StandardCharsets.ISO_8859_1);
        if (raw.length > 255) throw new Failure("malformed", "sound name is too long");
        out.add((byte) raw.length);
        out.add(raw);
    }

    private static String counterpart(String name) {
        Matcher match = RATE22.matcher(name);
        if (!match.matches()) return null;
        return match.group(1) + "#44.ogg";
    }

    private static long u32(RandomAccessFile in) throws IOException {
        int b0 = in.read();
        int b1 = in.read();
        int b2 = in.read();
        int b3 = in.read();
        if ((b0 | b1 | b2 | b3) < 0) throw new Failure("malformed", "truncated sound archive");
        return (b0 & 0xFFL) | ((b1 & 0xFFL) << 8) | ((b2 & 0xFFL) << 16) | ((b3 & 0xFFL) << 24);
    }

    private static void u32(ByteList out, long value) throws Failure {
        if (value < 0 || value > 0xFFFFFFFFL) throw new Failure("malformed", "sound archive is too large");
        out.add((byte) value);
        out.add((byte) (value >>> 8));
        out.add((byte) (value >>> 16));
        out.add((byte) (value >>> 24));
    }

    private static String readName(RandomAccessFile in) throws IOException {
        int length = in.read();
        if (length < 0) throw new Failure("malformed", "truncated sound archive");
        byte[] raw = new byte[length];
        try {
            in.readFully(raw);
        } catch (EOFException e) {
            throw new Failure("malformed", "truncated sound archive");
        }
        return new String(raw, StandardCharsets.ISO_8859_1);
    }

    private static void readFully(RandomAccessFile in, byte[] block, int want) throws IOException {
        int got = 0;
        while (got < want) {
            int n = in.read(block, got, want - got);
            if (n < 0) throw new Failure("malformed", "a retained sound is truncated");
            got += n;
        }
    }

    private static String hashRange(RandomAccessFile in, long offset, long size) throws IOException {
        MessageDigest digest = sha256();
        byte[] block = new byte[CHUNK];
        long remaining = size;
        in.seek(offset);
        while (remaining > 0) {
            int want = (int) Math.min(CHUNK, remaining);
            readFully(in, block, want);
            digest.update(block, 0, want);
            remaining -= want;
        }
        return hex(digest.digest());
    }

    private static String fileHash(File path) throws IOException {
        MessageDigest digest = sha256();
        byte[] block = new byte[CHUNK];
        try (RandomAccessFile in = new RandomAccessFile(path, "r")) {
            int n;
            while ((n = in.read(block)) >= 0) {
                if (n == 0) continue;
                digest.update(block, 0, n);
            }
        }
        return hex(digest.digest());
    }

    private static MessageDigest sha256() throws Failure {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException e) {
            throw new Failure("io", "sha256");
        }
    }

    private static String hex(byte[] raw) {
        char[] digits = "0123456789abcdef".toCharArray();
        char[] out = new char[raw.length * 2];
        for (int i = 0; i < raw.length; i++) {
            int value = raw[i] & 0xFF;
            out[i * 2] = digits[value >>> 4];
            out[i * 2 + 1] = digits[value & 0xF];
        }
        return new String(out);
    }

    private static final class Receipt {
        final String sha256;
        final long size;
        Receipt(String sha256, long size) { this.sha256 = sha256; this.size = size; }
    }

    private static final class Proof {
        final String name;
        final String sha256;
        final long size;
        Proof(String name, String sha256, long size) {
            this.name = name;
            this.sha256 = sha256;
            this.size = size;
        }
    }

    private static void writeReceipt(File bank, String digest, long size) throws IOException {
        writeText(receiptPath(bank), "version=1\nsha256=" + digest + "\nsize=" + size + "\n");
    }

    private static Receipt readReceipt(File bank) throws IOException {
        File path = receiptPath(bank);
        if (!regularFile(path)) return null;
        Map<String, String> fields = new HashMap<>();
        for (String line : readText(path).split("\n")) {
            int at = line.indexOf('=');
            if (at >= 0) fields.put(line.substring(0, at), line.substring(at + 1).trim());
        }
        String digest = fields.get("sha256");
        if (!"1".equals(fields.get("version")) || digest == null || !SHA256_HEX.matcher(digest).matches()) return null;
        try {
            return new Receipt(digest, Long.parseLong(fields.get("size")));
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static Journal readJournal(File path) throws IOException {
        if (!regularFile(path)) return null;
        Journal journal = new Journal();
        boolean sawProof = false;
        for (String line : readText(path).split("\n")) {
            int at = line.indexOf('=');
            if (at < 0) continue;
            String key = line.substring(0, at);
            String value = line.substring(at + 1);
            if (value.endsWith("\r")) value = value.substring(0, value.length() - 1);
            if ("bank".equals(key) || "loose".equals(key)) {
                if (sawProof) journal.proofBeforeDone = true;
                if ("bank".equals(key)) journal.bank.add(value);
                else journal.loose.add(value);
            } else if ("proof".equals(key)) {
                sawProof = true;
                journal.proof.add(value);
            } else if ("state".equals(key)) journal.state = value;
            else if ("version".equals(key)) journal.version = value;
            else if ("kind".equals(key)) journal.kind = value;
            else journal.unknown = true;
        }
        return journal;
    }

    private static void requireJournal(Journal journal) throws IOException {
        if (journal == null || !JOURNAL_VERSION.equals(journal.version) || !"audio".equals(journal.kind))
            throw new Failure("malformed", "sound cleanup journal is corrupt");
        if (!"prepared".equals(journal.state) && !"swapping".equals(journal.state) && !"committed".equals(journal.state))
            throw new Failure("malformed", "sound cleanup journal is corrupt");
        if (journal.bank.isEmpty() && journal.loose.isEmpty())
            throw new Failure("malformed", "sound cleanup journal is corrupt");
        Set<String> seen = new HashSet<>();
        for (String name : journal.bank)
            if (!seen.add(name.toLowerCase(Locale.ROOT)))
                throw new Failure("malformed", "sound cleanup journal is corrupt");
        seen.clear();
        for (String token : journal.loose)
            if (!seen.add(token.toLowerCase(Locale.ROOT)))
                throw new Failure("malformed", "sound cleanup journal is corrupt");
        journal.parsed.clear();
        if (journal.unknown || journal.proofBeforeDone)
            throw new Failure("malformed", "sound cleanup journal is corrupt");
        if ("prepared".equals(journal.state) || "swapping".equals(journal.state)) {
            if (!journal.proof.isEmpty()) throw new Failure("malformed", "sound cleanup journal is corrupt");
            return;
        }
        if (journal.proof.size() != journal.bank.size())
            throw new Failure("malformed", "sound cleanup journal is corrupt");
        for (int i = 0; i < journal.bank.size(); i++) {
            Proof proof = parseProof(journal.bank.get(i), journal.proof.get(i));
            if (proof == null) throw new Failure("malformed", "sound cleanup journal is corrupt");
            journal.parsed.add(proof);
        }
    }

    private static Proof parseProof(String bank, String raw) {
        if (bank == null || raw == null) return null;
        String[] parts = raw.split(" ", -1);
        if (parts.length != 3 || !bank.equals(parts[0]) || !SHA256_HEX.matcher(parts[1]).matches()) return null;
        if (parts[2].isEmpty() || parts[2].length() > 19) return null;
        for (int i = 0; i < parts[2].length(); i++) {
            char c = parts[2].charAt(i);
            if (c < '0' || c > '9') return null;
        }
        try {
            long size = Long.parseLong(parts[2]);
            if (size < 0) return null;
            return new Proof(parts[0], parts[1], size);
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static List<File> banksFromJournal(File root, File data, Journal journal) throws IOException {
        List<File> banks = new ArrayList<>();
        for (String name : journal.bank) banks.add(journalBank(root, data, name));
        return banks;
    }

    private static List<File> looseFromJournal(File root, Journal journal) throws IOException {
        List<File> loose = new ArrayList<>();
        for (String token : journal.loose) loose.add(resolveLoose(root, token));
        return loose;
    }

    private static File journalBank(File root, File data, String name) throws IOException {
        if (name == null || name.indexOf('/') >= 0 || name.indexOf('\\') >= 0 || name.indexOf(':') >= 0
                || !SOUND_BANK.matcher(name).matches())
            throw new Failure("malformed", "sound cleanup journal is corrupt");
        File path = child(data, name);
        File parent = path.getParentFile();
        if (parent == null || !parent.getAbsolutePath().equalsIgnoreCase(data.getAbsolutePath())
                || !path.getName().equalsIgnoreCase(name))
            throw new Failure("malformed", "sound cleanup journal is corrupt");
        if (linkish(path)) throw new Failure("unsafe", "refusing a link or junction");
        requireInside(root, path);
        return path;
    }

    private static File resolveLoose(File root, String token) throws IOException {
        if (!looseTokenOk(token)) throw new Failure("malformed", "sound cleanup journal is corrupt");
        File current = root;
        for (String part : token.split("/", -1)) {
            current = new File(current, part);
            if (linkish(current)) throw new Failure("unsafe", "refusing a link or junction");
        }
        requireInside(root, current);
        return current;
    }

    private static boolean looseTokenOk(String token) {
        if (token == null || token.isEmpty() || token.indexOf(':') >= 0 || token.charAt(0) == '/' || token.charAt(0) == '\\')
            return false;
        String[] parts = token.split("/", -1);
        if (parts.length < 2) return false;
        for (String part : parts)
            if (part.isEmpty() || ".".equals(part) || "..".equals(part)) return false;
        if (!RATE22.matcher(parts[parts.length - 1]).matches()) return false;
        String first = parts[0].toLowerCase(Locale.ROOT);
        String second = parts[1].toLowerCase(Locale.ROOT);
        if ("data".equals(first) && "sounds".equals(second) && parts.length >= 3) return true;
        if ("data".equals(first) && parts.length >= 4 && "overrides".equals(second)
                && "sounds".equals(parts[2].toLowerCase(Locale.ROOT))) return true;
        return "sounds".equals(first);
    }

    private static void writeJournal(File path, String state, List<File> banks, List<File> loose, File root) throws IOException {
        writeJournal(path, state, banks, loose, root, null);
    }

    private static void writeJournal(File path, String state, List<File> banks, List<File> loose, File root,
                                     List<Proof> proofs) throws IOException {
        if ("committed".equals(state)) {
            if (proofs == null || proofs.size() != banks.size())
                throw new Failure("malformed", "sound cleanup journal is corrupt");
        } else if (proofs != null && !proofs.isEmpty()) {
            throw new Failure("malformed", "sound cleanup journal is corrupt");
        }
        StringBuilder body = new StringBuilder();
        body.append("version=").append(JOURNAL_VERSION).append("\nkind=audio\nstate=").append(state).append('\n');
        List<String> names = new ArrayList<>();
        for (File bank : banks) {
            String name = bank.getName();
            if (name.indexOf('/') >= 0 || name.indexOf('\\') >= 0 || name.indexOf(':') >= 0 || !SOUND_BANK.matcher(name).matches())
                throw new Failure("malformed", "sound cleanup journal is corrupt");
            names.add(name);
            body.append("bank=").append(name).append('\n');
        }
        for (File file : loose) body.append("loose=").append(looseToken(root, file)).append('\n');
        if (proofs != null) {
            for (int i = 0; i < proofs.size(); i++) {
                Proof proof = proofs.get(i);
                if (proof == null || !names.get(i).equals(proof.name) || proof.size < 0
                        || !SHA256_HEX.matcher(proof.sha256).matches())
                    throw new Failure("malformed", "sound cleanup journal is corrupt");
                body.append("proof=").append(proof.name).append(' ').append(proof.sha256)
                    .append(' ').append(proof.size).append('\n');
            }
        }
        writeText(path, body.toString());
    }

    private static String looseToken(File root, File file) throws IOException {
        java.nio.file.Path base = root.getAbsoluteFile().toPath().normalize();
        java.nio.file.Path full = file.getAbsoluteFile().toPath().normalize();
        if (!full.startsWith(base)) throw new Failure("unsafe", "path is outside the installation");
        String token = base.relativize(full).toString().replace('\\', '/');
        if (!looseTokenOk(token)) throw new Failure("unsafe", "path is outside the installation");
        return token;
    }

    private static void writeMarker(File data) throws IOException {
        File path = new File(data, AUDIO_MARKER);
        if (path.exists() && linkish(path)) throw new Failure("unsafe", "refusing a link or junction");
        writeText(path, "44100\n");
    }

    private static void writeText(File path, String body) throws IOException {
        File temporary = new File(path.getPath() + ".tmp");
        try (FileOutputStream out = new FileOutputStream(temporary)) {
            out.write(body.getBytes(StandardCharsets.UTF_8));
            out.flush();
            out.getFD().sync();
        }
        replace(temporary, path);
    }

    private static String readText(File path) throws IOException {
        byte[] raw = Files.readAllBytes(path.toPath());
        return new String(raw, StandardCharsets.UTF_8);
    }

    private static void cleanupPrepared(List<File> banks) throws IOException {
        for (File bank : banks) {
            for (File extra : new File[] {nextPath(bank), receiptPath(bank)})
                if (extra.exists() && !linkish(extra)) Files.delete(extra.toPath());
        }
    }

    private static void removeFile(File path) throws IOException {
        if (!path.exists() && !Files.isSymbolicLink(path.toPath())) return;
        if (linkish(path)) throw new Failure("unsafe", "refusing a link or junction");
        Files.delete(path.toPath());
    }

    private static void replace(File from, File to) throws IOException {
        try {
            Files.move(from.toPath(), to.toPath(), StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
        } catch (AtomicMoveNotSupportedException e) {
            Files.move(from.toPath(), to.toPath(), StandardCopyOption.REPLACE_EXISTING);
        }
    }

    private static File nextPath(File bank) { return new File(bank.getPath() + ".port-next"); }
    private static File bakPath(File bank) { return new File(bank.getPath() + ".port-bak"); }
    private static File receiptPath(File bank) { return new File(bank.getPath() + ".port-receipt"); }

    private static boolean under(File root, File path) {
        if (root == null || path == null) return false;
        String text = norm(path.getAbsolutePath());
        String rootText = norm(root.getAbsolutePath());
        return text.equals(rootText) || text.startsWith(rootText + "/");
    }

    private static File child(File directory, String name) {
        File direct = new File(directory, name);
        if (direct.exists() || Files.isSymbolicLink(direct.toPath())) return direct;
        File[] kids = directory.listFiles();
        if (kids != null)
            for (File entry : kids)
                if (entry.getName().equalsIgnoreCase(name)) return entry;
        return direct;
    }

    /** True when this node is a symlink, or a non-symlink reparse such as a Windows junction.
     *  Only this component is compared, so an ancestor alias is not a new link of every child.
     *  A real link above the node still counts, except an exact OS alias: direct callers
     *  do not follow a custom parent link, and a missing journal or next path is not a link.
     *  A dangling symlink is. A substituted drive stays ordinary because both sides resolve it. */
    static boolean linkish(File file) {
        try {
            if (componentLink(file)) return true;
            File child = file.getAbsoluteFile();
            File parent = child.getParentFile();
            while (parent != null) {
                if (parent.getAbsolutePath().equalsIgnoreCase(child.getAbsolutePath())) break;
                if (!systemPathAlias(parent) && componentLink(parent)) return true;
                child = parent;
                parent = parent.getParentFile();
            }
            return false;
        } catch (IOException e) {
            return true;
        }
    }

    private static boolean componentLink(File node) throws IOException {
        Path path = node.getAbsoluteFile().toPath();
        if (Files.isSymbolicLink(path)) return true;
        if (!Files.exists(path, LinkOption.NOFOLLOW_LINKS)) return false;
        Path parent = path.getParent();
        if (parent == null) return false;
        Path real = path.toRealPath();
        Path expected = parent.toRealPath().resolve(path.getFileName()).normalize();
        return !real.normalize().equals(expected);
    }

    private static boolean regularFile(File file) {
        try {
            return Files.isRegularFile(file.toPath(), LinkOption.NOFOLLOW_LINKS);
        } catch (Exception e) {
            return false;
        }
    }

    private static String norm(String path) {
        return path.replace('\\', '/').toLowerCase(Locale.ROOT);
    }

    private static String normalized(File file) {
        return norm(file.getAbsoluteFile().toPath().normalize().toString());
    }

    /** A small growable byte buffer so directory encoding does not depend on a stream's checked writes. */
    private static final class ByteList {
        private byte[] data = new byte[64];
        private int size;
        void add(byte value) { ensure(1); data[size++] = value; }
        void add(byte[] raw) { ensure(raw.length); System.arraycopy(raw, 0, data, size, raw.length); size += raw.length; }
        private void ensure(int extra) {
            if (size + extra <= data.length) return;
            byte[] grown = new byte[Math.max(data.length * 2, size + extra)];
            System.arraycopy(data, 0, grown, 0, size);
            data = grown;
        }
        byte[] toArray() {
            byte[] out = new byte[size];
            System.arraycopy(data, 0, out, 0, size);
            return out;
        }
    }
}
