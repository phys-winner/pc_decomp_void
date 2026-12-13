package org.thevoid.port;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Set;

/** Selection rules for a loose Tension translation. Fixtures are passed in. */
public final class TranslationOverlayTest {
    public static void main(String[] args) throws Exception {
        File root = new File(args[0]);
        File menu = new File(args[1]);
        byte[] translated = Files.readAllBytes(menu.toPath());
        byte[] original = "POLISH-ORIGINAL-MENU\n".getBytes(StandardCharsets.UTF_8);
        byte[] patched = "PORT-MENU\n".getBytes(StandardCharsets.UTF_8);
        String originalSha = ScriptOverrides.sha256(original);
        String path = "Properties\\Strings\\menu.txt";

        File dataMenu = ScriptOverrides.file(new File(root, "prefer/data"), path);
        dataMenu.getParentFile().mkdirs();
        Files.write(dataMenu.toPath(), original);
        File rootMenu = ScriptOverrides.file(new File(root, "prefer"), path);
        rootMenu.getParentFile().mkdirs();
        Files.write(rootMenu.toPath(), translated);
        File chosen = ScriptOverrides.resourceFile(new File(root, "prefer"), path);
        check(chosen.equals(dataMenu) && Files.readAllBytes(chosen.toPath()).length == original.length, "data wins");
        check(java.util.Arrays.equals(Files.readAllBytes(rootMenu.toPath()), translated), "root untouched");

        File only = new File(root, "fallback");
        File placed = ScriptOverrides.file(only, "PROPERTIES/Strings/menu.txt");
        placed.getParentFile().mkdirs();
        Files.write(placed.toPath(), translated);
        File fallback = ScriptOverrides.resourceFile(only, "properties\\strings\\menu.txt");
        check(fallback.isFile() && java.util.Arrays.equals(Files.readAllBytes(fallback.toPath()), translated), "root case");
        File sound = ScriptOverrides.file(only, "sounds/agression_caterpillar#44.ogg");
        sound.getParentFile().mkdirs();
        Files.write(sound.toPath(), "OggS".getBytes(StandardCharsets.US_ASCII));
        check(ScriptOverrides.resourceFile(only, "Sounds\\agression_caterpillar#44.ogg").isFile(), "sound case");
        File textures = ScriptOverrides.file(only, "Textures");
        textures.mkdirs();
        check(ScriptOverrides.resourceFile(only, "Textures").isDirectory(), "texture directory");

        File ignored = ScriptOverrides.file(only, "bin/win32/Game.exe");
        ignored.getParentFile().mkdirs();
        Files.write(ignored.toPath(), "exe".getBytes(StandardCharsets.US_ASCII));
        File settings = ScriptOverrides.resourceFile(only, "settings.xml");
        check(!settings.getPath().equals(ignored.getPath()), "settings stay under data");
        check(ScriptOverrides.resourceFile(only, "bin\\win32\\Game.exe").getPath().replace('\\', '/').contains("/data/"),
            "executable stays under data");

        File absent = new File(root, "absent");
        absent.mkdirs();
        File missing = ScriptOverrides.resourceFile(absent, path);
        check(!missing.exists() && missing.getPath().replace('\\', '/').contains("/data/"), "absent prefers data");

        File outside = new File(root, "outside");
        new File(outside, "Strings").mkdirs();
        File leaked = new File(outside, "Strings/menu.txt");
        Files.write(leaked.toPath(), "LEAK".getBytes(StandardCharsets.US_ASCII));
        File linkGame = new File(root, "linked");
        linkGame.mkdirs();
        File link = new File(linkGame, "PROPERTIES");
        if (Files.exists(link.toPath(), java.nio.file.LinkOption.NOFOLLOW_LINKS)) {
            Process remove = new ProcessBuilder("cmd", "/c", "rmdir", link.getAbsolutePath()).start();
            if (remove.waitFor() != 0) throw new AssertionError("could not remove the previous link");
        }
        try {
            Files.createSymbolicLink(link.toPath(), outside.toPath());
        } catch (Exception e) {
            Process junction = new ProcessBuilder("cmd", "/c", "mklink", "/J",
                link.getAbsolutePath(), outside.getAbsolutePath()).redirectErrorStream(true).start();
            java.io.ByteArrayOutputStream detailBytes = new java.io.ByteArrayOutputStream();
            byte[] buf = new byte[256];
            java.io.InputStream err = junction.getInputStream();
            for (int n; (n = err.read(buf)) >= 0; ) detailBytes.write(buf, 0, n);
            String detail = new String(detailBytes.toByteArray(), StandardCharsets.UTF_8);
            if (junction.waitFor() != 0)
                throw new AssertionError("could not create a directory symlink: " + e + " / " + detail);
        }
        File linked = ScriptOverrides.resourceFile(linkGame, path);
        check(linked.getPath().replace('\\', '/').contains("/data/"), "link rejected");
        check(java.util.Arrays.equals(Files.readAllBytes(leaked.toPath()), "LEAK".getBytes(StandardCharsets.US_ASCII)),
            "link target unchanged");

        File partial = new File(root, "partial");
        File keptFile = ScriptOverrides.file(new File(partial, "data/Textures"), "kept.ft");
        keptFile.getParentFile().mkdirs();
        Files.write(keptFile.toPath(), "kept".getBytes(StandardCharsets.US_ASCII));
        File rootFt = ScriptOverrides.file(partial, "Textures/root.ft");
        rootFt.getParentFile().mkdirs();
        Files.write(rootFt.toPath(), "root".getBytes(StandardCharsets.US_ASCII));
        File kept = ScriptOverrides.resourceFile(partial, "Textures\\kept.ft");
        File other = ScriptOverrides.resourceFile(partial, "Textures\\root.ft");
        check(kept.isFile() && kept.getPath().replace('\\', '/').contains("/data/"), "partial data file");
        check(!other.isFile() && other.getPath().replace('\\', '/').contains("/data/"), "partial does not merge");

        installCase(new File(root, "install-data"), original, originalSha, patched, path, true, false);
        installCase(new File(root, "install-root"), translated, originalSha, patched, path, false, true);
        System.out.println("PASS java translation selection");
    }

    private static void installCase(File game, byte[] loose, String originalSha, byte[] patched, String path,
            boolean inData, boolean expectUntouched) throws Exception {
        File menu = inData ? ScriptOverrides.file(new File(game, "data"), path) : ScriptOverrides.file(game, "PROPERTIES/Strings/menu.txt");
        menu.getParentFile().mkdirs();
        Files.write(menu.toPath(), loose);
        byte[] before = Files.readAllBytes(menu.toPath());
        File assets = new File(game, "assets");
        File patch = new File(assets, "overrides/menu.txt");
        patch.getParentFile().mkdirs();
        Files.write(patch.toPath(), patched);
        String index = "[{\"path\":\"" + path.replace("\\", "\\\\") + "\",\"original_sha256\":\"" + originalSha
            + "\",\"file\":\"menu.txt\"}]";
        Files.write(new File(assets, "overrides/index.json").toPath(), index.getBytes(StandardCharsets.UTF_8));
        File stale = new File(game, "profile/overrides/Properties/Strings/menu.txt");
        stale.getParentFile().mkdirs();
        Files.write(stale.toPath(), "STALE".getBytes(StandardCharsets.US_ASCII));
        Settings.portLanguage = "";
        Set<String> installed = ScriptOverrides.install(new android.content.Context(assets), game, new File(game, "profile"));
        boolean wanted = java.util.Arrays.equals(loose, "POLISH-ORIGINAL-MENU\n".getBytes(StandardCharsets.UTF_8));
        check(installed.contains(path) == wanted, "install match " + game.getName());
        check(stale.exists() == wanted, "stale override " + game.getName());
        check(java.util.Arrays.equals(Files.readAllBytes(menu.toPath()), before), "source bytes " + game.getName());
        if (expectUntouched) check(!stale.exists(), "translation not overridden");
    }

    private static void check(boolean ok, String what) {
        if (!ok) throw new AssertionError(what);
    }
}
