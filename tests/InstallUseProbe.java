package org.thevoid.port;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.lang.reflect.Field;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.channels.OverlappingFileLockException;
import java.nio.charset.StandardCharsets;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.BasicFileAttributes;
import java.util.List;

/** Executes InstallUse. The Python driver starts extra processes for contention and kill. */
public final class InstallUseProbe {
    public static void main(String[] args) throws Exception {
        if (args.length == 0) fail("mode required");
        String mode = args[0];
        if ("self".equals(mode)) self(new File(args[1]));
        else if ("try".equals(mode)) tryOnce(new File(args[1]));
        else if ("hold".equals(mode)) hold(new File(args[1]), new File(args[2]), new File(args[3]));
        else if ("engine".equals(mode)) engine(new File(args[1]), new File(args[2]));
        else if ("lifetime".equals(mode)) lifetime(new File(args[1]));
        else if ("race".equals(mode)) race(new File(args[1]));
        else fail("unknown mode " + mode);
    }

    private static void self(File work) throws Exception {
        File game = install(new File(work, "game"));
        File other = install(new File(work, "other"));
        File marker = new File(game, "data/.port-data-use.lock");

        InstallUse first = InstallUse.acquire(game);
        for (int i = 0; i < 32; i++) {
            try {
                InstallUse.acquire(game);
                fail("same-process overlap acquired");
            } catch (InstallUse.Busy busy) {
                check(busy.getMessage() != null && busy.getMessage().toLowerCase().contains("in use"), busy.getMessage());
            }
        }
        assertExternalBusy(game);
        InstallUse second = InstallUse.acquire(other);
        second.close();
        second.close();
        first.close();
        check(marker.isFile(), "lock file removed on close");

        byte[] stamp = "stay".getBytes(StandardCharsets.US_ASCII);
        try (FileOutputStream out = new FileOutputStream(marker)) { out.write(stamp); }
        BasicFileAttributes before = Files.readAttributes(marker.toPath(), BasicFileAttributes.class);
        InstallUse again = InstallUse.acquire(game);
        first.close();
        try {
            InstallUse.acquire(game);
            fail("an old close removed the current lease");
        } catch (InstallUse.Busy expected) { }
        assertExternalBusy(game);
        again.close();
        check(java.util.Arrays.equals(stamp, Files.readAllBytes(marker.toPath())), "lock file was replaced or truncated");
        BasicFileAttributes after = Files.readAttributes(marker.toPath(), BasicFileAttributes.class);
        check(before.creationTime().equals(after.creationTime()), "lock file recreated");

        InstallUse.Run run = InstallUse.Run.start(game);
        check(run.active(), "run inactive");
        run.close();
        check(!run.active(), "cancelled run still holds");
        run.close();
        InstallUse.Run retried = InstallUse.Run.start(game);
        retried.close();

        Thread holder = new Thread(() -> {
            try (InstallUse held = InstallUse.acquire(game)) {
                Thread.sleep(400);
            } catch (Exception e) {
                throw new RuntimeException(e);
            }
        });
        holder.start();
        Thread.sleep(50);
        boolean saw = true;
        long deadline = System.nanoTime() + 300_000_000L;
        while (System.nanoTime() < deadline) {
            if (!marker.isFile()) saw = false;
            Thread.sleep(5);
        }
        holder.join();
        check(saw, "lock file disappeared while held or closed");
        check(marker.isFile(), "lock file missing after racing close");
        check(java.util.Arrays.equals(stamp, Files.readAllBytes(marker.toPath())), "racing close replaced the lock");

        File outside = new File(work, "outside");
        outside.mkdirs();
        File linkedData = new File(work, "linked/data");
        junction(linkedData, outside);
        try {
            InstallUse.acquire(new File(work, "linked"));
            fail("junction data was accepted");
        } catch (IOException e) {
            check(!(e instanceof InstallUse.Busy), "junction reported as busy");
        }
        check(!new File(outside, ".port-data-use.lock").exists(), "lock created through a junction");
        deleteTree(new File(work, "linked"));
        deleteTree(outside);

        File real = install(new File(work, "reallock"));
        File decoy = new File(work, "decoy-target");
        decoy.mkdirs();
        File lockPath = new File(real, "data/.port-data-use.lock");
        if (lockPath.exists() && !lockPath.delete()) fail("could not replace lock");
        junction(lockPath, decoy);
        try {
            InstallUse.acquire(real);
            fail("lock junction was accepted");
        } catch (IOException e) {
            check(!(e instanceof InstallUse.Busy), "lock junction reported as busy");
        }
        check(!new File(decoy, ".port-data-use.lock").exists(), "followed a lock junction");
        deleteTree(lockPath);
        deleteTree(decoy);
        try (InstallUse recovered = InstallUse.acquire(real)) {
            check(new File(real, "data/.port-data-use.lock").isFile(), "regular lock missing");
        }

        File escaped = new File(work, "escaped");
        escaped.mkdirs();
        try {
            InstallUse.acquire(new File(game, "data/../../escaped"));
            fail("path outside the installation was accepted");
        } catch (IOException e) {
            check(!(e instanceof InstallUse.Busy), "outside path reported as busy");
        }
        check(!new File(escaped, "data/.port-data-use.lock").exists(), "lock created outside");

        File nodata = new File(work, "nodata");
        if (!nodata.isDirectory() && !nodata.mkdirs()) fail("nodata");
        try {
            InstallUse.acquire(nodata);
            fail("missing data directory was accepted");
        } catch (IOException e) {
            check(!(e instanceof InstallUse.Busy), "missing data reported as busy");
        }
        check(!new File(nodata, "data").exists(), "missing data directory was created");
        sameInode(work);
        check(overlapChannels().isEmpty(), "canonical alias retained an overlap channel");
        overlapBackstop(work);
        System.out.println("PASS install-use self");
    }

    /**
     * A lock held by a channel outside InstallUse makes acquire take the overlap
     * fallback. That channel stays reachable after GC. Windows does not drop the
     * foreign handle's lock when another handle is collected, so reachability is
     * the desktop check. The separate process stays busy until the foreign lock closes.
     */
    private static void overlapBackstop(File work) throws Exception {
        check(overlapChannels().isEmpty(), "overlap list was not empty");
        File game = install(new File(work, "overlap-game"));
        File lock = new File(game, "data/.port-data-use.lock");
        FileChannel foreign = FileChannel.open(lock.toPath(), StandardOpenOption.CREATE,
            StandardOpenOption.WRITE, LinkOption.NOFOLLOW_LINKS);
        FileLock foreignLock = foreign.tryLock();
        check(foreignLock != null && foreignLock.isValid(), "foreign lock missing");
        try {
            InstallUse.acquire(game);
            fail("foreign lock was ignored");
        } catch (InstallUse.Busy busy) {
            check(busy.getCause() instanceof OverlappingFileLockException, "cause " + busy.getCause());
        }
        for (int i = 0; i < 8; i++) {
            byte[] junk = new byte[1024 * 1024];
            if (junk.length == 0) fail("junk");
            System.gc();
            System.runFinalization();
        }
        List<FileChannel> kept = overlapChannels();
        check(kept.size() == 1, "overlap channel was not retained");
        check(kept.get(0).isOpen(), "retained overlap channel is closed");
        check(foreignLock.isValid(), "foreign lock was released by the fallback");
        assertExternalBusy(game);
        foreignLock.release();
        foreign.close();
        try (InstallUse acquired = InstallUse.acquire(game)) {
            check(new File(game, "data/.port-data-use.lock").isFile(), "lock file missing");
        }
        check(overlapChannels().size() == 1, "a normal acquire retained another channel");
        check(overlapChannels().get(0).isOpen(), "retained channel closed after the foreign lock");
    }

    @SuppressWarnings("unchecked")
    private static List<FileChannel> overlapChannels() throws Exception {
        Field field = InstallUse.class.getDeclaredField("overlapChannels");
        field.setAccessible(true);
        return (List<FileChannel>) field.get(null);
    }

    /** Two canonical paths, one file. The second acquire must not open another channel. */
    private static void sameInode(File work) throws Exception {
        File game = install(new File(work, "inode-game"));
        File alias = install(new File(work, "inode-alias"));
        InstallUse first = InstallUse.acquire(game);
        File lock = new File(game, "data/.port-data-use.lock");
        File aliasLock = new File(alias, "data/.port-data-use.lock");
        if (aliasLock.exists() && !aliasLock.delete()) fail("could not replace alias lock");
        try {
            Files.createLink(aliasLock.toPath(), lock.toPath());
        } catch (UnsupportedOperationException | IOException e) {
            first.close();
            fail("hard link unavailable: " + e.getMessage());
            return;
        }
        try {
            InstallUse.acquire(alias);
            fail("same-inode alias acquired");
        } catch (InstallUse.Busy busy) {
            check(busy.getCause() == null, "alias opened a second channel: " + busy.getCause());
            check(busy.getMessage() != null && busy.getMessage().toLowerCase().contains("in use"), busy.getMessage());
        }
        assertExternalBusy(game);
        assertExternalBusy(alias);
        first.close();

        InstallUse viaAlias = InstallUse.acquire(alias);
        try {
            InstallUse.acquire(game);
            fail("reverse alias acquired");
        } catch (InstallUse.Busy busy) {
            check(busy.getCause() == null, "reverse alias opened a second channel: " + busy.getCause());
        }
        assertExternalBusy(game);
        first.close();
        try {
            InstallUse.acquire(game);
            fail("an old close removed the newer same-file lease");
        } catch (InstallUse.Busy expected) { }
        viaAlias.close();
        viaAlias.close();
        try (InstallUse reopened = InstallUse.acquire(game)) {
            check(lock.isFile(), "same-file close unlinked the lock");
        }
    }

    /** Cancel, keep, and a foreign run. One process, so the engine lease stays to the end. */
    private static void lifetime(File work) throws Exception {
        File game = install(new File(work, "game"));
        File other = install(new File(work, "other"));

        InstallUse.Run cancelled = InstallUse.Run.start(game);
        check(cancelled.active(), "start inactive");
        cancelled.close();
        check(!cancelled.active(), "cancel left the run active");
        cancelled.keepForProcess();
        try (InstallUse ignored = InstallUse.acquire(game)) { }

        InstallUse.Run engine = InstallUse.Run.start(game);
        engine.keepForProcess();
        engine.close();
        engine.close();
        try {
            InstallUse.acquire(game).close();
            fail("close after keep released the engine");
        } catch (InstallUse.Busy busy) {
            check(busy.getMessage().toLowerCase().contains("in use"), busy.getMessage());
        }

        InstallUse.Run otherRun = InstallUse.Run.start(other);
        otherRun.close();
        try {
            InstallUse.acquire(game).close();
            fail("cancelling another install released the engine");
        } catch (InstallUse.Busy busy) {
            check(busy.getMessage().toLowerCase().contains("in use"), busy.getMessage());
        }
        try (InstallUse ignored = InstallUse.acquire(other)) { }

        InstallUse.Run second = InstallUse.Run.start(other);
        try {
            second.keepForProcess();
            fail("a second engine lease was retained");
        } catch (IllegalStateException expected) { }
        second.close();
        try (InstallUse ignored = InstallUse.acquire(other)) { }
        try {
            InstallUse.acquire(game).close();
            fail("rejected retain released the engine");
        } catch (InstallUse.Busy busy) {
            check(busy.getMessage().toLowerCase().contains("in use"), busy.getMessage());
        }
        System.out.println("PASS install-use lifetime");
    }

    /** close and keepForProcess overlap. Either side may win; the loser must not undo the winner. */
    private static void race(File install) throws Exception {
        install(install);
        InstallUse.Run run = InstallUse.Run.start(install);
        Thread closer = new Thread(run::close);
        Thread keeper = new Thread(run::keepForProcess);
        closer.start();
        keeper.start();
        closer.join();
        keeper.join();
        boolean held;
        try {
            InstallUse.acquire(install).close();
            held = false;
        } catch (InstallUse.Busy busy) {
            check(busy.getMessage().toLowerCase().contains("in use"), busy.getMessage());
            held = true;
        }
        if (held) {
            run.close();
            try {
                InstallUse.acquire(install).close();
                fail("late close dropped the engine lease");
            } catch (InstallUse.Busy busy) {
                check(busy.getMessage().toLowerCase().contains("in use"), busy.getMessage());
            }
        } else {
            run.keepForProcess();
            try (InstallUse ignored = InstallUse.acquire(install)) { }
        }
        System.out.println(held ? "PASS lease race kept" : "PASS lease race released");
    }

    private static void assertExternalBusy(File install) throws Exception {
        String executable = File.separatorChar == '\\' ? "java.exe" : "java";
        File javaExecutable = new File(new File(System.getProperty("java.home"), "bin"), executable);
        Process child = new ProcessBuilder(javaExecutable.getAbsolutePath(), "-cp", System.getProperty("java.class.path"),
            InstallUseProbe.class.getName(), "try", install.getAbsolutePath()).inheritIO().start();
        try {
            check(child.waitFor(15, java.util.concurrent.TimeUnit.SECONDS), "overlap challenger timed out");
            check(child.exitValue() == 2, "failed overlap released the first process's lock");
        } finally {
            if (child.isAlive()) child.destroyForcibly();
        }
    }

    private static void tryOnce(File install) throws Exception {
        try {
            InstallUse use = InstallUse.acquire(install);
            use.close();
        } catch (InstallUse.Busy busy) {
            System.out.println(busy.getMessage());
            System.exit(2);
        }
    }

    private static void hold(File install, File ready, File release) throws Exception {
        InstallUse use = InstallUse.acquire(install);
        try {
            Files.write(ready.toPath(), "held".getBytes(StandardCharsets.US_ASCII));
            long deadline = System.nanoTime() + 30_000_000_000L;
            while (!release.isFile()) {
                if (System.nanoTime() > deadline) fail("release was not signalled");
                Thread.sleep(20);
            }
        } finally {
            use.close();
        }
        check(new File(install, "data/.port-data-use.lock").isFile(), "holder unlinked the lock");
    }

    private static void engine(File install, File ready) throws Exception {
        InstallUse.Run run = InstallUse.Run.start(install);
        run.keepForProcess();
        run.close();
        run = null;
        System.gc();
        System.runFinalization();
        try {
            InstallUse.acquire(install).close();
            fail("engine lease was released");
        } catch (InstallUse.Busy busy) {
            check(busy.getMessage().toLowerCase().contains("in use"), busy.getMessage());
        }
        Files.write(ready.toPath(), "engine".getBytes(StandardCharsets.US_ASCII));
        Thread.sleep(60_000);
    }

    private static File install(File root) throws IOException {
        File data = new File(root, "data");
        if (!data.isDirectory() && !data.mkdirs()) throw new IOException("mkdir " + data);
        File info = new File(data, "info.xml");
        if (!info.isFile()) Files.write(info.toPath(), "<Info/>".getBytes(StandardCharsets.US_ASCII));
        return root;
    }

    private static void junction(File link, File target) throws Exception {
        if (!target.isDirectory() && !target.mkdirs()) fail("target");
        if (link.exists() || Files.isSymbolicLink(link.toPath())) fail("link exists");
        if (link.getParentFile() != null && !link.getParentFile().isDirectory() && !link.getParentFile().mkdirs())
            fail("link parent");
        Process process = new ProcessBuilder("cmd", "/c", "mklink", "/J", link.getAbsolutePath(), target.getAbsolutePath())
            .redirectErrorStream(true).start();
        ByteArrayOutputStream captured = new ByteArrayOutputStream();
        byte[] buf = new byte[256];
        InputStream stream = process.getInputStream();
        int n;
        while ((n = stream.read(buf)) >= 0) captured.write(buf, 0, n);
        String output = captured.toString("UTF-8");
        if (process.waitFor() != 0) fail("mklink " + output);
    }

    private static void deleteTree(File file) throws IOException {
        if (file == null || !file.exists() && !Files.isSymbolicLink(file.toPath())) return;
        if (Files.isSymbolicLink(file.toPath()) || isJunction(file)) {
            Files.delete(file.toPath());
            return;
        }
        File[] kids = file.listFiles();
        if (kids != null) for (File kid : kids) deleteTree(kid);
        Files.delete(file.toPath());
    }

    private static boolean isJunction(File file) {
        try {
            Path path = file.toPath();
            if (!Files.exists(path, java.nio.file.LinkOption.NOFOLLOW_LINKS)) return false;
            BasicFileAttributes attr = Files.readAttributes(path, BasicFileAttributes.class, java.nio.file.LinkOption.NOFOLLOW_LINKS);
            if (attr.isSymbolicLink() || attr.isOther()) return true;
            return !file.getAbsolutePath().equalsIgnoreCase(path.toRealPath().toString());
        } catch (IOException e) {
            return true;
        }
    }

    private static void check(boolean ok, String message) {
        if (!ok) fail(message);
    }

    private static void fail(String message) {
        System.err.println(message);
        System.exit(1);
    }
}
