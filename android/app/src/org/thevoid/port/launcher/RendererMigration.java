package org.thevoid.port.launcher;

import android.content.Context;
import java.util.Properties;

/** Migrate choices made by older The Void builds under the launcher's state lock. */
public final class RendererMigration {
    private RendererMigration() { }

    static void migrateChoices(Properties choices) {
        for (String id : new String[] {"void", "tension"}) {
            String key = "renderer." + id;
            String value = choices.getProperty(key, "");
            if (value.equals("vulkan") || value.equals("vulkan-turnip") || value.equals("turnip")
                    || value.equals("vulkan-panvk") || value.equals("panvk"))
                choices.setProperty(key, "gles");
        }
    }

    public static void migrate(Context context) {
        State.update(context, State.CHOICES, RendererMigration::migrateChoices);
    }
}
