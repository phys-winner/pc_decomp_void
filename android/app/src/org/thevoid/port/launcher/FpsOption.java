package org.thevoid.port.launcher;

import android.content.Context;

/** Writes the game's in-menu selection through the launcher's locked state store. */
public final class FpsOption {
    private FpsOption() { }

    public static boolean save(Context context, int limit) {
        return State.put(context, State.CHOICES, "option.fps_limit", Integer.toString(limit));
    }
}
