package org.thevoid.port;

import android.content.Context;
import java.io.File;
import java.io.IOException;
import java.io.InterruptedIOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** Runs the real installer with filesystem-backed APK assets and no device. */
public final class ShaderCacheInstallTest {
    private static final String A = "0000000000000001.bin", B = "0000000000000002.err", C = "0000000000000003.bin";
    private static File root;

    private static void put(File file, String text) throws IOException {
        file.getParentFile().mkdirs();
        Files.write(file.toPath(), text.getBytes(StandardCharsets.UTF_8));
    }

    private static String read(File file) throws IOException {
        return new String(Files.readAllBytes(file.toPath()), StandardCharsets.UTF_8);
    }

    private static File data(String name) { return new File(root, name); }
    private static File cached(File data, String name) { return new File(data, "shadercache/" + name); }

    private static String manifest(File assets, String... names) throws Exception {
        StringBuilder text = new StringBuilder();
        for (String name : names) {
            byte[] bytes = Files.readAllBytes(new File(assets, "shadercache/" + name).toPath());
            String digest = String.format("%064x", new java.math.BigInteger(1, java.security.MessageDigest.getInstance("SHA-256").digest(bytes)));
            text.append(name).append(' ').append(bytes.length).append(' ').append(digest).append('\n');
        }
        return text.toString();
    }

    /** An index line for a duplicate: its shared content's size and digest and
     *  the shipped name it links to, with no asset of its own. */
    private static String aliasOf(File assets, String name, String canonical) throws Exception {
        byte[] bytes = Files.readAllBytes(new File(assets, "shadercache/" + canonical).toPath());
        String digest = String.format("%064x", new java.math.BigInteger(1, java.security.MessageDigest.getInstance("SHA-256").digest(bytes)));
        return name + ' ' + bytes.length + ' ' + digest + ' ' + canonical + '\n';
    }

    private static List<Integer> install(Context context, File data, int total) throws IOException {
        List<Integer> progress = new ArrayList<>();
        ShaderCache.install(context, data, (done, count) -> {
            assert count == total && done >= 0 && done <= count;
            assert progress.isEmpty() || done >= progress.get(progress.size() - 1);
            progress.add(done);
        });
        return progress;
    }

    private static void fails(Context context, File data) throws IOException {
        boolean failed = false;
        try { install(context, data, 3); }
        catch (IOException expected) { failed = true; }
        assert failed : "preparation must not silently continue after I/O failure";
    }

    private static void nativeWork() {
        ShaderCache.NativeWork work = new ShaderCache.NativeWork();
        assert !work.settled(1000);
        assert !work.update(0, 100, 8, false);
        assert !work.update(200, 106, 8, false);
        assert !work.settled(200) : "one advancing poll does not finish startup";
        assert !work.update(400, 112, 8, false);
        assert !work.settled(400) : "moving frames still need a settled interval";
        assert !work.update(600, 118, 8, false);
        assert work.settled(600) : "direct-to-world startup can finish without ever observing a menu";
        assert !work.update(800, 124, 9, false);
        assert !work.settled(800) : "new shader work restarts the settling interval";
        assert !work.update(1000, 130, 9, false);
        assert !work.update(1200, 136, 9, false);
        assert !work.settled(1200);
        assert !work.update(1400, 142, 9, false);
        assert work.settled(1400);
        work.reset();
        assert !work.settled(1500) : "resume cannot reuse old moving-frame evidence";
        assert !work.update(0, 1, 0, false);
        assert !work.update(200, 2, 2, false);
        assert !work.update(400, 3, 2, false);
        assert !work.update(600, 3, 3, false);
        assert !work.update(1000, 3, 5, false);
        assert work.update(1200, 3, 7, false) && work.beganAt == 400;
        assert work.update(1400, 3, 7, false) : "long single compilation keeps its badge";
        assert work.update(1600, 4, 7, false) : "one moving sample is not yet recovery";
        assert !work.settled(1600);
        assert !work.update(1800, 5, 7, false) : "normal frames and settled shader work dismiss the badge";
        assert work.settled(1800);
        assert !work.update(2000, 6, 8, false);
        assert !work.update(2200, 6, 9, false);
        assert !work.update(2400, 7, 10, false) : "short cached loading must not flash";
        assert !work.update(5000, 7, 10, false) : "an idle stalled frame alone is not shader preparation";

        work.reset();
        assert !work.update(10000, 30, 40, true);
        assert !work.update(10200, 31, 42, true);
        assert !work.update(10400, 32, 44, true) : "playing an intro stays unobscured";
        assert !work.update(10800, 32, 45, true);
        assert work.update(11200, 32, 46, true) : "a stale video tag must not hide real stalled shader work";
        assert !work.update(11400, 33, 46, true) : "a video resumes without a badge";

        work.reset();
        assert !work.update(50000, 33, 900, false) : "resume starts a fresh observation interval";
        assert !work.update(51000, 33, 900, false);
        assert work.update(51200, 33, 901, false);
        assert work.update(55000, 33, 901, false) : "no new completed shaders does not mean a compile finished";
        assert work.update(55200, 34, 901, false);
        assert !work.update(55400, 35, 901, false);
    }

    public static void main(String[] args) throws Exception {
        nativeWork();
        root = new File(args[0]);
        File assets = new File(root, "assets");
        Context context = new Context(assets);
        File missing = data("missing-library");
        boolean failed = false;
        try { ShaderCache.install(context, missing, (done, count) -> { }); }
        catch (IOException expected) { failed = true; }
        assert failed : "a missing native library must fail preparation";
        assert !new File(missing, "void_shaderlib.map").exists();
        assert !new File(missing, "shadercache").exists();
        assert !new File(missing, "shaderpack.bin").exists();

        byte[] library = new byte[64];
        library[0] = 'V'; library[1] = 'S'; library[2] = 'L'; library[3] = 'N';
        put(new File(assets, "void_shaderlib.bin"), new String(library, StandardCharsets.ISO_8859_1));
        List<Integer> progress = new ArrayList<>();
        File first = data("mapped");
        ShaderCache.install(context, first, (done, count) -> {
            assert count == 1 && done == 1;
            progress.add(done);
        });
        assert progress.equals(Arrays.asList(1));
        String map = read(new File(first, "void_shaderlib.map"));
        assert map.startsWith("offset=0\nlength=64\napk=" + assets.getAbsolutePath() + "\n") : map;
        assert map.contains("\nsha256=") && map.trim().endsWith(map.substring(map.indexOf("sha256=") + 7, map.indexOf("sha256=") + 7 + 64));
        String digest = map.substring(map.indexOf("sha256=") + 7, map.indexOf("sha256=") + 7 + 64);
        assert digest.matches("[0-9a-f]{64}");
        java.security.MessageDigest sha = java.security.MessageDigest.getInstance("SHA-256");
        StringBuilder hex = new StringBuilder();
        for (byte b : sha.digest(library)) hex.append(String.format("%02x", b));
        assert digest.equals(hex.toString());
        String again = map;
        ShaderCache.install(context, first, (done, count) -> { assert done == 1 && count == 1; });
        assert read(new File(first, "void_shaderlib.map")).equals(again) : "an unchanged apk range is not rewritten";
        assert !new File(first, "shadercache").exists();
        assert !new File(first, "shaderpack.bin").exists();
        assert !new File(first, "void_shaderlib.bin").exists() : "the library is mapped, not copied";

        byte[] bigger = new byte[80];
        System.arraycopy(library, 0, bigger, 0, library.length);
        put(new File(assets, "void_shaderlib.bin"), new String(bigger, StandardCharsets.ISO_8859_1));
        ShaderCache.install(context, first, (done, count) -> { });
        String grown = read(new File(first, "void_shaderlib.map"));
        assert grown.contains("length=80\n") && !grown.equals(again);

        String warmName = "0000000000000001.bin";
        byte[] recipe = "gl-recipe".getBytes(StandardCharsets.UTF_8);
        String warmDigest = String.format("%064x", new java.math.BigInteger(1, java.security.MessageDigest.getInstance("SHA-256").digest(recipe)));
        put(new File(assets, "shaderwarm/index.txt"), warmName + " " + recipe.length + " " + warmDigest + "\n");
        put(new File(assets, "shaderwarm/" + warmName), "gl-recipe");
        File warm = data("warm");
        ShaderCache.install(context, warm, (done, count) -> { assert done == 1 && count == 1; });
        assert read(new File(warm, "shaderwarm/" + warmName)).equals("gl-recipe");
        put(new File(assets, "shaderwarm/index.txt"), "../escape.bin 1 " + warmDigest + "\n");
        boolean warmFailed = false;
        try { ShaderCache.install(context, data("bad-warm"), (done, count) -> { }); }
        catch (IOException expected) { warmFailed = true; }
        assert warmFailed;
        new File(assets, "shaderwarm/index.txt").delete();

        Thread.currentThread().interrupt();
        boolean interrupted = false;
        try { ShaderCache.install(context, data("cancel"), (done, count) -> { }); }
        catch (InterruptedIOException expected) { interrupted = true; }
        finally { Thread.interrupted(); }
        assert interrupted : "mapping a library must observe cancellation";
        System.out.println("PASS: native library map, no shadercache/shaderpack copy, warmup, badge");
    }
}
