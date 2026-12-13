package org.thevoid.port;

import android.content.Context;
import android.content.Intent;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.thevoid.port.launcher.Launch;
import org.thevoid.port.launcher.PortHooks;

/** Carries existing installations and choices into the shared launcher. */
public final class LauncherHooks implements PortHooks {
    private static String edition(File folder) {
        try {
            String info = new String(Files.readAllBytes(ScriptOverrides.file(folder, "data/info.xml").toPath()), StandardCharsets.UTF_8);
            return info.contains("EngTitle=\"Tension\"") ? "tension" : "void";
        } catch (IOException e) { return ""; }
    }

    @Override public void verifyInstallation(Context c, String distribution, String part, File folder) throws IOException {
        if (!distribution.equals(edition(folder))) throw new IOException("data/info.xml (" + distribution + ")");
    }

    @Override public void prepare(Context c, String distribution, Intent intent) {
        File folder = Launch.folder(c, distribution, "game");
        intent.putExtra(Launcher.EXTRA_GAME, folder.getAbsolutePath());
    }

    @Override public void addLauncherActions(android.app.Activity activity, android.widget.LinearLayout parent) {
        DataCleanupCard.add(activity, parent);
    }

    @Override public CharSequence optionWarning(Context context, String key, String value) {
        if (!"fps_limit".equals(key)) return null;
        int limit;
        try { limit = Integer.parseInt(value); } catch (NumberFormatException e) { return null; }
        android.content.SharedPreferences prefs = context.getSharedPreferences("touch", Context.MODE_PRIVATE);
        if (limit <= 60 || prefs.getBoolean("fpsWarned", false)) return null;
        prefs.edit().putBoolean("fpsWarned", true).apply();
        return fpsWarning(Launch.language(context));
    }

    static String fpsWarning(String lang) {
        if (lang.equals("ru")) return "При частоте выше 60 FPS физика игры рассчитывается чаще, а нагрузка на устройство возрастает.";
        if (lang.equals("de")) return "Über 60 FPS wird die Spielphysik häufiger berechnet und das Gerät stärker belastet.";
        if (lang.equals("pl")) return "Powyżej 60 FPS fizyka gry jest obliczana częściej, co zwiększa obciążenie urządzenia.";
        return "Above 60 FPS, the game's physics is processed more often and device load increases.";
    }

    @Override public void migrate(Context c) {
        org.thevoid.port.launcher.RendererMigration.migrate(c);
        /* Only the launcher moves folders: a game's own start already holds its paths. */
        if (c instanceof org.thevoid.port.launcher.LauncherActivity && !Launch.importing(c)) arrange(c);
        android.content.SharedPreferences old = c.getSharedPreferences(Launcher.PREFS, Context.MODE_PRIVATE);
        android.content.SharedPreferences touch = c.getSharedPreferences("touch", Context.MODE_PRIVATE);
        Launch.adopt(c, legacyChoices(Launcher.baseDir(), old.getString("game", ""),
            old.contains("large_address_aware") ? old.getBoolean("large_address_aware", false) : null,
            touch.getInt("fpsLimit", 0), touch.contains("skipIntro") ? touch.getBoolean("skipIntro", false) : null));
    }

    /** The folders the launcher's own imports create: TheVoid-2... beside the base folder, and
     *  TheVoid, TheVoid-2... inside it when the player picked the base folder itself. */
    private static List<File> imported(File base) {
        List<File> result = new java.util.ArrayList<>();
        for (File parent : new File[] {base.getParentFile(), base}) {
            File[] found = parent == null ? null : parent.listFiles(f -> f.getName().matches("TheVoid(-[0-9]+)?")
                && !f.equals(base) && f.isDirectory() && Unpacker.isVoid(f));
            if (found == null) continue;
            java.util.Arrays.sort(found);
            java.util.Collections.addAll(result, found);
        }
        return result;
    }

    private static void arrange(Context c) {
        File base = Launcher.baseDir();
        for (Layout.Move move : Layout.arrange(base, Launch.folder(c, "void", "game"), Launch.folder(c, "tension", "game"))) {
            android.util.Log.i("TheVoid", "folder layout: " + move.from + " -> " + move.to);
            Launch.relocated(c, move.tension ? "tension" : "void", "game", move.from, move.to);
        }
        for (boolean tension : new boolean[] {false, true}) {   /* moved, but ended before the choice followed */
            String id = tension ? "tension" : "void";
            File chosen = Launch.folder(c, id, "game"), place = Layout.game(base, tension);
            if (!Unpacker.isVoid(chosen) && id.equals(edition(place))) Launch.relocated(c, id, "game", chosen, place);
        }
    }

    static Map<String, String> legacyChoices(File base, String saved, Boolean largeAddressAware, int fpsLimit, Boolean skipIntro) {
        Map<String, String> choices = new HashMap<>();
        if (Unpacker.isVoid(base)) choices.put("part." + edition(base) + ".game", base.getAbsolutePath());
        for (File folder : Launcher.copies(base))
            choices.putIfAbsent("part." + edition(folder) + ".game", folder.getAbsolutePath());
        for (File folder : imported(base))
            choices.putIfAbsent("part." + edition(folder) + ".game", folder.getAbsolutePath());
        File tension = new File(base.getParentFile(), "Tension");
        if (Unpacker.isVoid(tension)) choices.putIfAbsent("part.tension.game", tension.getAbsolutePath());
        if (!saved.isEmpty() && Unpacker.isVoid(new File(saved))) {
            String id = edition(new File(saved));
            choices.put("part." + id + ".game", saved);
            choices.put("last", id);
        }
        if (largeAddressAware != null)
            choices.put("option.large_address_aware", largeAddressAware ? "1" : "0");
        choices.put("option.fps_limit", Integer.toString(fpsLimit));
        for (String id : new String[] {"void", "tension"}) {
            String folder = choices.get("part." + id + ".game");
            File settings = folder == null ? null : new File(folder, "userdata/overrides/settings.xml");
            if (settings != null && !settings.isFile())
                settings = new File(Layout.profile(base, id.equals("tension"), null), "overrides/settings.xml");
            String intro = settings == null ? "" : Profile.prop(GameActivity.Release.read(settings), "PortSkipIntro");
            if (intro.isEmpty() && skipIntro != null) intro = skipIntro ? "1" : "0";
            if (intro.equals("0") || intro.equals("1")) choices.put("intro." + id, intro);
        }
        return choices;
    }
}
