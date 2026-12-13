package org.thevoid.port;

import java.util.Locale;

public final class PortLanguageTest {
    static void put(java.io.File root, String path, String text) throws Exception {
        java.nio.file.Path file = new java.io.File(root, path).toPath();
        java.nio.file.Files.createDirectories(file.getParent());
        java.nio.file.Files.write(file, text.getBytes("UTF-8"));
    }

    static java.io.File install(java.io.File root, String title) throws Exception {
        put(root, "data/info.xml", "<Info EngTitle=\"" + title + "\" />");
        put(root, "bin/win32/Game.exe", title);
        put(root, "userdata/Documents/My Games/" + title + "/a.sav", title);
        return root;
    }

    static boolean has(java.io.File root, String path) { return new java.io.File(root, path).isFile(); }

    /** Every earlier layout ends as game, game-tension, userdata, userdata-tension with its saves. */
    static void layouts(java.nio.file.Path root) throws Exception {
        for (String first : new String[] {"Tension", "Turgor"}) {
            String second = first.equals("Tension") ? "Turgor" : "Tension";
            java.io.File base = install(root.resolve("layout-" + first + "/TheVoid").toFile(), first);
            java.io.File beside = install(root.resolve("layout-" + first + "/TheVoid-2").toFile(), second);
            put(base, "archive.zip", "zip");
            java.util.List<Layout.Move> moves = Layout.arrange(base, first.equals("Tension") ? beside : base, first.equals("Tension") ? base : beside);
            assert moves.size() == 2 && moves.get(0).from.equals(base) && moves.get(1).from.equals(beside);
            assert !beside.exists() && !new java.io.File(base, "data").exists() && has(base, "archive.zip");
            assert !Layout.isTension(Layout.game(base, false)) && Layout.isTension(Layout.game(base, true));
            assert has(base, "game/bin/win32/Game.exe") && has(base, "game-tension/bin/win32/Game.exe");
            assert has(base, "userdata/Documents/My Games/Turgor/a.sav") && has(base, "userdata-tension/Documents/My Games/Tension/a.sav");
            assert !new java.io.File(base, "userdata/Documents/My Games/Tension").exists();
            assert Layout.arrange(base, Layout.game(base, false), Layout.game(base, true)).isEmpty() : "a second start moves nothing";
        }
        java.io.File nested = install(root.resolve("layout-nested/TheVoid").toFile(), "Turgor");
        install(new java.io.File(nested, "game-tension"), "Tension");
        assert Layout.arrange(nested, nested, new java.io.File(nested, "game-tension")).size() == 1;
        Layout.moveProfile(nested, new java.io.File(nested, "game-tension"), true);
        assert has(nested, "game/data/info.xml") && has(nested, "userdata/Documents/My Games/Turgor/a.sav")
            && has(nested, "userdata-tension/Documents/My Games/Tension/a.sav") && !new java.io.File(nested, "game-tension/userdata").exists();
        java.io.File cut = root.resolve("layout-cut/TheVoid").toFile();
        put(cut, "game.moving/bin/win32/Game.exe", "x"); put(cut, "data/info.xml", "<Info EngTitle=\"Void\" />");
        assert Layout.arrange(cut, cut, null).size() == 1 && has(cut, "game/bin/win32/Game.exe") && has(cut, "game/data/info.xml");
        java.io.File last = root.resolve("layout-last/TheVoid").toFile();
        put(last, "game-tension.moving/data/info.xml", "<Info EngTitle=\"Tension\" />");
        assert Layout.arrange(last, null, last).size() == 1 && has(last, "game-tension/data/info.xml");
        java.io.File taken = install(root.resolve("layout-taken/TheVoid").toFile(), "Turgor");
        put(taken, "game/notes.txt", "player");
        assert Layout.arrange(taken, taken, null).isEmpty() && has(taken, "data/info.xml") && has(taken, "game/notes.txt");
        java.io.File unused = install(root.resolve("layout-own/TheVoid").toFile(), "Turgor");
        java.io.File own = install(root.resolve("layout-own/My Game").toFile(), "Turgor");
        assert Layout.arrange(unused, own, null).isEmpty() && has(own, "data/info.xml") : "a folder the player chose stays";
        assert Layout.profile(unused, true, "userdata-tension").getName().equals("userdata-tension")
            && Layout.profile(unused, false, "userdata-tension").getName().equals("userdata")
            && Layout.profile(unused, true, "userdata-qa1").getName().equals("userdata-qa1");
        System.out.println("PASS: every earlier folder layout becomes game, game-tension, userdata, userdata-tension");
    }

    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.ENGLISH);
        String[] codes = {"en", "ru", "de", "pl"};
        String[] releases = {"English", "Russian", "German", "Polish"};
        for (int i = 0; i < codes.length; ++i) {
            Settings.portLanguage = "";
            Settings.gameLanguage = releases[i];
            String expected = Settings.text(Settings.T_MORE);
            String layout = TouchLayoutEditor.title();
            String gamepad = HardwareInput.helpTitle();
            for (String release : releases) {
                Settings.gameLanguage = release;
                Settings.portLanguage = codes[i];
                assert Settings.language().equals(codes[i]);
                assert Settings.text(Settings.T_MORE).equals(expected);
                assert TouchLayoutEditor.title().equals(layout);
                assert HardwareInput.helpTitle().equals(gamepad);
            }
        }
        System.out.println("PASS: launcher language overrides every release for port settings, layout and gamepad UI");
        java.nio.file.Path root = java.nio.file.Files.createTempDirectory("port-profiles-");
        java.io.File modern = root.resolve("void").toFile(), legacy = root.resolve("tension").toFile();
        java.io.File modernCopy = root.resolve("void-copy").toFile();
        for (java.io.File game : new java.io.File[] {modern, legacy, modernCopy}) {
            java.nio.file.Files.createDirectories(new java.io.File(game, "data").toPath());
            java.nio.file.Files.write(new java.io.File(game, "data/info.xml").toPath(),
                ("<Info EngTitle=\"" + (game == legacy ? "Tension" : "Turgor") + "\" />").getBytes("UTF-8"));
        }
        java.nio.file.Path save = new java.io.File(modern, "userdata/Documents/save.bin").toPath();
        java.nio.file.Files.createDirectories(save.getParent());
        java.nio.file.Files.write(save, new byte[] {1, 2, 3});
        Layout.moveProfile(modernCopy, legacy, true);
        assert java.nio.file.Files.exists(save);
        Layout.moveProfile(modernCopy, modern, false);
        assert !java.nio.file.Files.exists(save);
        assert java.util.Arrays.equals(java.nio.file.Files.readAllBytes(new java.io.File(modernCopy, "userdata/Documents/save.bin").toPath()), new byte[] {1, 2, 3});
        java.io.File emptyBase = root.resolve("old-default").toFile();
        for (java.io.File onlyGame : new java.io.File[] {modern, legacy}) {
            String id = onlyGame == legacy ? "tension" : "void";
            java.io.File caseBase = root.resolve("case-" + id + "/TheVoid").toFile();
            java.util.Map<String, String> choices = LauncherHooks.legacyChoices(caseBase, onlyGame.getAbsolutePath(), false, 60, true);
            assert choices.get("last").equals(id);
            assert choices.get("part." + id + ".game").equals(onlyGame.getAbsolutePath());
            assert !choices.containsKey("part." + (id.equals("void") ? "tension" : "void") + ".game");
            assert choices.get("option.large_address_aware").equals("0");
            assert choices.get("option.fps_limit").equals("60");
            assert choices.get("intro." + id).equals("1");
        }
        java.io.File inferredBase = root.resolve("auto").toFile();
        java.io.File oldGame = new java.io.File(inferredBase, "game-russian");
        java.nio.file.Files.createDirectories(new java.io.File(oldGame, "data").toPath());
        java.nio.file.Files.write(new java.io.File(oldGame, "data/info.xml").toPath(), "<Info EngTitle=\"Turgor\" />".getBytes("UTF-8"));
        java.util.Map<String, String> inferred = LauncherHooks.legacyChoices(inferredBase, "", null, 0, null);
        assert inferred.get("part.void.game").equals(oldGame.getAbsolutePath());
        assert !inferred.containsKey("option.large_address_aware");
        java.io.File mixedBase = root.resolve("mixed/TheVoid").toFile(), beside = root.resolve("mixed/TheVoid-2").toFile();
        java.io.File unfinished = root.resolve("mixed/TheVoid-2.part").toFile();
        for (java.io.File game : new java.io.File[] {mixedBase, beside, unfinished}) {
            java.nio.file.Files.createDirectories(new java.io.File(game, "data").toPath());
            java.nio.file.Files.write(new java.io.File(game, "data/info.xml").toPath(),
                ("<Info EngTitle=\"" + (game == mixedBase ? "Tension" : "Turgor") + "\" />").getBytes("UTF-8"));
        }
        java.util.Map<String, String> mixed = LauncherHooks.legacyChoices(mixedBase, "", null, 0, null);
        assert mixed.get("part.tension.game").equals(mixedBase.getAbsolutePath());
        assert mixed.get("part.void.game").equals(beside.getAbsolutePath());
        assert !inferred.containsKey("intro.void") && !inferred.containsKey("intro.tension");
        java.nio.file.Files.createDirectories(new java.io.File(legacy, "userdata/overrides").toPath());
        for (String value : new String[] {"0", "1"}) {
            Profile.setProps(new java.io.File(legacy, "userdata/overrides/settings.xml"),
                java.util.Collections.singletonMap("PortSkipIntro", value));
            java.util.Map<String, String> choices = LauncherHooks.legacyChoices(emptyBase, legacy.getAbsolutePath(), null, 0, !value.equals("1"));
            assert choices.get("intro.tension").equals(value) : "the edition's profile overrides the old global preference";
        }
        java.nio.file.Path oldSave = new java.io.File(inferredBase, "userdata/Documents/old-save.bin").toPath();
        java.nio.file.Files.createDirectories(oldSave.getParent());
        java.nio.file.Files.write(oldSave, new byte[] {4, 5, 6});
        Layout.moveProfile(inferredBase, oldGame, false);
        assert java.nio.file.Files.exists(oldSave) : "the shared profile of the 2009 edition is already in place";
        layouts(root);
        java.lang.reflect.Method adopt = org.thevoid.port.launcher.Launch.class.getDeclaredMethod("adopt", java.io.File.class, java.util.Map.class);
        adopt.setAccessible(true);
        java.io.File state = root.resolve("state").toFile();
        java.nio.file.Files.createDirectories(state.toPath());
        java.util.Map<String, String> existing = new java.util.HashMap<>();
        existing.put("part.void.game", "player-choice"); existing.put("last", "void");
        existing.put("intro.void", "0"); existing.put("intro.tension", "0");
        adopt.invoke(null, state, existing);
        adopt.invoke(null, state, LauncherHooks.legacyChoices(emptyBase, legacy.getAbsolutePath(), true, 90, true));
        java.util.Properties persisted = new java.util.Properties();
        try (java.io.InputStream input = new java.io.FileInputStream(new java.io.File(state, "choices.properties"))) { persisted.load(input); }
        assert persisted.getProperty("part.void.game").equals("player-choice");
        assert persisted.getProperty("last").equals("void");
        assert persisted.getProperty("part.tension.game").equals(legacy.getAbsolutePath());
        assert persisted.getProperty("intro.void").equals("0") && persisted.getProperty("intro.tension").equals("0");
        System.out.println("PASS: intro choices migrate per edition, profile values win, newer launcher choices stay");
        System.out.println("PASS: old single-game choices and pre-launcher auto-discovery migrate; later choices are preserved");
        try (java.util.stream.Stream<java.nio.file.Path> paths = java.nio.file.Files.walk(root)) {
            for (java.nio.file.Path path : (Iterable<java.nio.file.Path>)paths.sorted(java.util.Comparator.reverseOrder())::iterator)
                java.nio.file.Files.delete(path);
        }
        System.out.println("PASS: two installed game generations never migrate saves into each other");
    }
}
