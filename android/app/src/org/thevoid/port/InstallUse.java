package org.thevoid.port;

import java.io.Closeable;
import java.io.File;
import java.io.IOException;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.channels.OverlappingFileLockException;
import java.nio.file.LinkOption;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Exclusive lease on one game installation. The lock file is the regular
 * file {@code <install>/data/.port-data-use.lock}. Closing the lease releases
 * the lock and leaves the file in place. The operating system drops the lock
 * when this process exits.
 */
final class InstallUse implements Closeable {
    /** Another holder has this installation: this process, or a different one. */
    static final class Busy extends IOException {
        Busy(String message) { super(message); }
        Busy(String message, Throwable cause) { super(message, cause); }
    }

    /**
     * One preparation attempt. {@link #close()} releases the lease unless
     * {@link #keepForProcess()} has already handed it to the process. That
     * hand-off is what keeps the channel alive for the whole engine process,
     * including after this attempt and its activity are gone.
     */
    static final class Run implements Closeable {
        private InstallUse lease;
        private boolean engine;

        private Run(InstallUse lease) { this.lease = lease; }

        static Run start(File install) throws IOException {
            return new Run(acquire(install));
        }

        /** The engine is running. A later {@link #close()} must not drop the lease. */
        void keepForProcess() {
            synchronized (this) {
                if (lease == null || engine) return;
                retain(lease);
                engine = true;
            }
        }

        @Override public void close() {
            InstallUse drop;
            synchronized (this) {
                if (engine) return;
                drop = lease;
                lease = null;
            }
            if (drop != null) drop.close();
        }

        synchronized boolean active() {
            InstallUse held = lease;
            return held != null && held.lock != null && held.lock.isValid();
        }
    }

    /** Strong root for a lease whose engine has started. Not cleared on activity destroy. */
    private static volatile InstallUse processLease;
    /* Closing any descriptor of this inode drops this process's POSIX locks.
     * Canonical paths are the fast check. A bind mount or hard link can name the
     * same file with a different canonical path, so compare the file key before
     * opening a second channel. Close stays serialized on this class. */
    private static final Map<String, InstallUse> leases = new HashMap<>();
    /* An unexpected same-process overlap is not closed. A cleaner must not
     * close it either: that close drops every POSIX lock this process holds
     * on the inode, including one owned outside this class. */
    private static final List<FileChannel> overlapChannels = new ArrayList<FileChannel>();

    private static synchronized void retain(InstallUse lease) {
        synchronized (InstallUse.class) {
            InstallUse current = processLease;
            if (current != null && current != lease)
                throw new IllegalStateException("this process already holds an installation");
            processLease = lease;
        }
    }

    private FileChannel channel;
    private FileLock lock;
    private final String identity;
    private final Object fileKey;

    private InstallUse(String identity, Object fileKey, FileChannel channel, FileLock lock) {
        this.identity = identity;
        this.fileKey = fileKey;
        this.channel = channel;
        this.lock = lock;
    }

    static synchronized InstallUse acquire(File install) throws IOException {
        if (install == null) throw new IOException("no installation");
        DataCleanup.requireInside(install, install);
        File data = new File(install, "data");
        DataCleanup.requireInside(install, data);
        if (DataCleanup.linkish(data) || !data.isDirectory())
            throw new IOException("installation data is not a real directory");
        File lockFile = new File(data, ".port-data-use.lock");
        DataCleanup.requireInside(install, lockFile);
        if (lockFile.exists() && (DataCleanup.linkish(lockFile)
                || !java.nio.file.Files.isRegularFile(lockFile.toPath(), LinkOption.NOFOLLOW_LINKS)))
            throw new IOException("installation lock is not a regular file");
        String identity = lockFile.getCanonicalPath();
        if (leases.containsKey(identity))
            throw new Busy("installation \"" + install.getName() + "\" is already in use in this process");
        Object key = lockFile.exists() ? fileKey(lockFile) : null;
        if (lockFile.exists()) rejectSameFile(install, lockFile, key);
        FileChannel opened = null;
        boolean closeOpened = true;
        try {
            opened = FileChannel.open(lockFile.toPath(), StandardOpenOption.CREATE,
                StandardOpenOption.WRITE, LinkOption.NOFOLLOW_LINKS);
            if (DataCleanup.linkish(lockFile)
                    || !java.nio.file.Files.isRegularFile(lockFile.toPath(), LinkOption.NOFOLLOW_LINKS))
                throw new IOException("installation lock is not a regular file");
            DataCleanup.requireInside(install, lockFile);
            FileLock held;
            try {
                held = opened.tryLock();
            } catch (OverlappingFileLockException e) {
                overlapChannels.add(opened);
                opened = null;
                throw new Busy("installation \"" + install.getName() + "\" is already in use in this process", e);
            }
            if (held == null)
                throw new Busy("installation \"" + install.getName() + "\" is in use by cleanup or another session");
            if (key == null) key = fileKey(lockFile);
            InstallUse use = new InstallUse(identity, key, opened, held);
            leases.put(identity, use);
            opened = null;
            return use;
        } finally {
            if (opened != null && closeOpened) {
                try { opened.close(); }
                catch (IOException ignored) { /* the failure already explains why the lease was refused */ }
            }
        }
    }

    /** Refuse before open when a held lease is this file under another path. */
    private static void rejectSameFile(File install, File lockFile, Object key) throws IOException {
        if (leases.isEmpty()) return;
        for (InstallUse held : leases.values()) {
            if (key != null && held.fileKey != null) {
                if (key.equals(held.fileKey))
                    throw new Busy("installation \"" + install.getName() + "\" is already in use in this process");
                continue;
            }
            boolean same;
            try {
                /* Stat on Android. Used only when a file key is missing. */
                same = java.nio.file.Files.isSameFile(lockFile.toPath(), java.nio.file.Paths.get(held.identity));
            } catch (IOException e) {
                throw new Busy("installation \"" + install.getName() + "\" is already in use in this process", e);
            }
            if (same)
                throw new Busy("installation \"" + install.getName() + "\" is already in use in this process");
        }
    }

    /**
     * Identity of an existing path. {@code fileKey} is a stat result on this runtime.
     * A null key tries {@code android.system.Os.lstat} without opening the file.
     * Failure returns null; the caller then refuses a second lease instead of opening.
     */
    private static Object fileKey(File file) {
        try {
            Object key = java.nio.file.Files.readAttributes(file.toPath(),
                java.nio.file.attribute.BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS).fileKey();
            if (key != null) return key;
        } catch (IOException e) {
            return null;
        }
        try {
            Class<?> os = Class.forName("android.system.Os");
            Object stat;
            try {
                stat = os.getMethod("lstat", String.class).invoke(null, file.getAbsolutePath());
            } catch (NoSuchMethodException missing) {
                stat = os.getMethod("stat", String.class).invoke(null, file.getAbsolutePath());
            }
            long dev = stat.getClass().getField("st_dev").getLong(stat);
            long ino = stat.getClass().getField("st_ino").getLong(stat);
            return "dev:" + dev + ":ino:" + ino;
        } catch (Throwable ignored) {
            return null;
        }
    }

    @Override public void close() {
        synchronized (InstallUse.class) {
            FileLock held = lock;
            FileChannel opened = channel;
            lock = null;
            channel = null;
            if (held != null) {
                try { held.release(); }
                catch (IOException ignored) { /* closing the channel releases it as well */ }
            }
            if (opened != null) {
                try { opened.close(); }
                catch (IOException ignored) { /* the caller is already leaving the lease */ }
            }
            if (leases.get(identity) == this) leases.remove(identity);
        }
    }
}
