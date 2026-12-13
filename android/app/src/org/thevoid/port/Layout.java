package org.thevoid.port;

import java.io.File;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;

/** Where the editions live in /sdcard/TheVoid, as Heroes V keeps its own: the games in "game" and
 *  "game-tension", the writable profiles beside them in "userdata" and "userdata-tension", so that a
 *  game can be replaced without touching its saves. Earlier builds kept a game in the base folder
 *  itself and the profile inside the game; both are moved here by renames. */
final class Layout {
    private static final String MOVING = ".moving";

    private Layout() { }

    /** A game moved by arrange. */
    static final class Move {
        final boolean tension;
        final File from, to;

        Move(boolean tension, File from, File to) { this.tension = tension; this.from = from; this.to = to; }
    }

    static String suffix(boolean tension) { return tension ? "-tension" : ""; }

    static File game(File base, boolean tension) { return new File(base, "game" + suffix(tension)); }

    /** The edition's profile; a test run names another folder (--es userdata userdata-NAME). */
    static File profile(File base, boolean tension, String test) {
        boolean named = test != null && test.matches("userdata-[A-Za-z0-9_]+") && !test.equals("userdata-tension");
        return new File(base, named ? test : "userdata" + suffix(tension));
    }

    static boolean isTension(File game) {
        return GameActivity.Release.read(ScriptOverrides.file(game, "data/info.xml")).contains("EngTitle=\"Tension\"");
    }

    /** base/userdata was shared by whatever ran from the base folder: Tension's when only Tension
     *  kept saves in it, or when nothing did and the base folder is Tension itself. */
    private static boolean tensionProfile(File base) {
        String[] titles = new File(base, "userdata/Documents/My Games").list();
        boolean tension = false;
        if (titles != null) for (String title : titles) {
            if (!title.equalsIgnoreCase("Tension")) return false;
            tension = true;
        }
        return tension || Unpacker.isVoid(base) && isTension(base);
    }

    /** Brings the edition's earlier profile to its place. Files already there win; what conflicts
     *  stays where it was (Profile.migrate). */
    static void moveProfile(File base, File game, boolean tension) throws IOException {
        File shared = new File(base, "userdata");
        if (shared.isDirectory() && tensionProfile(base)) Profile.migrate(shared, profile(base, true, null));
        File inside = new File(game, "userdata");
        if (inside.isDirectory() && !inside.getCanonicalFile().equals(shared.getCanonicalFile()))
            Profile.migrate(inside, profile(base, tension, null));
    }

    /** Moves the games the launcher put in the base folder itself or beside it (TheVoid-2...) into
     *  their folders. chosenVoid/chosenTension: the player's folders; a game chosen elsewhere keeps
     *  its place, and an occupied folder is never touched. */
    static List<Move> arrange(File base, File chosenVoid, File chosenTension) {
        List<Move> moves = new ArrayList<>();
        for (boolean tension : new boolean[] {false, true}) {   /* a move cut off before its last rename */
            File staged = new File(base, game(base, tension).getName() + MOVING), to = game(base, tension);
            if (Unpacker.isVoid(staged) && !Unpacker.isVoid(base) && free(to) && staged.renameTo(to))
                moves.add(new Move(tension, base, to));
        }
        List<File> sources = new ArrayList<>();
        sources.add(base);
        File parent = base.getParentFile();
        File[] beside = parent == null ? null : parent.listFiles(f -> f.getName().matches(base.getName() + "-[0-9]+") && f.isDirectory());
        if (beside != null) { Arrays.sort(beside); sources.addAll(Arrays.asList(beside)); }
        for (File source : sources) {
            if (!Unpacker.isVoid(source)) continue;
            boolean tension = isTension(source);
            File chosen = tension ? chosenTension : chosenVoid, to = game(base, tension);
            if (chosen != null && Unpacker.isVoid(chosen) && !same(chosen, source)) continue;
            try {
                InstallUse.Run.start(source).close();   /* refuses while a game or a cleanup uses it */
                if (new File(source, "data/" + DataCleanup.AUDIO_JOURNAL).exists()) continue;
                moveProfile(base, source, tension);
                if (!free(to)) continue;
                if (source.equals(base)) moveContents(base, to);
                else if (!source.renameTo(to)) throw new IOException("cannot move " + source + " to " + to);
                moves.add(new Move(tension, source, to));
            } catch (IOException e) {   /* running, or a volume that refuses: it stays playable where it is */
                android.util.Log.w("TheVoid", "folder layout: " + source + ": " + e);
            }
        }
        return moves;
    }

    private static boolean free(File to) { return !to.exists() || to.delete(); }   /* delete: only an empty folder */

    private static boolean same(File a, File b) {
        try { return a.getCanonicalFile().equals(b.getCanonicalFile()); }
        catch (IOException e) { return a.equals(b); }
    }

    /** What lives in the base folder but is not the game: profiles, games, development files, archives. */
    private static boolean stays(String name) {
        String n = name.toLowerCase(Locale.ROOT);
        return n.startsWith("userdata") || n.equals("game") || n.startsWith("game-") || n.startsWith("game.") || n.startsWith("thevoid")
            || n.startsWith("lifted") || n.equals("verbose") || n.equals(".nomedia") || n.endsWith(".zip") || n.endsWith(".apk");
    }

    /** "data" goes last: until then the base folder still is the game and a cut off move goes on. */
    private static void moveContents(File base, File to) throws IOException {
        File staged = new File(base, to.getName() + MOVING);
        if (!staged.isDirectory() && !staged.mkdirs()) throw new IOException("cannot create " + staged);
        File[] files = base.listFiles();
        if (files == null) throw new IOException("cannot read " + base);
        Arrays.sort(files, (a, b) -> Boolean.compare(a.getName().equalsIgnoreCase("data"), b.getName().equalsIgnoreCase("data")));
        boolean done = true;
        for (File file : files) if (!stays(file.getName()) && !(done = file.renameTo(new File(staged, file.getName())))) break;
        if (done && staged.renameTo(to)) return;
        File[] back = staged.listFiles();
        if (back != null) for (File file : back) file.renameTo(new File(base, file.getName()));
        staged.delete();
        throw new IOException("cannot move the game into " + to);
    }
}
