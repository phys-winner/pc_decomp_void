package org.thevoid.port;

import android.app.Activity;
import android.app.ActivityManager;
import android.app.AlertDialog;
import android.content.ComponentName;
import android.content.Context;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.content.res.ColorStateList;
import android.view.Gravity;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.File;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicBoolean;
import org.thevoid.port.launcher.Launch;

/** The shared launcher's opt-in for lower-quality sounds and old shader files. */
final class DataCleanupCard {
    private static final int ACCENT = 0xFFEBCB7F;
    private static final int TEXT = 0xFFF2F4F7;
    private static final int MUTED = 0xFFA7AFBC;
    private static final String[][] COPY = {
        {"Free space", "Место на диске", "Speicherplatz", "Miejsce na dysku"},
        {"Remove lower-quality sounds", "Удалить звуки более низкого качества", "Ton in geringerer Qualität entfernen", "Usuń dźwięki niższej jakości"},
        {"Remove unused shader files", "Удалить неиспользуемые файлы шейдеров", "Nicht verwendete Shader-Dateien entfernen", "Usuń nieużywane pliki shaderów"},
        {"Each sound is stored twice. Removing the lower-quality copies frees %s. Saves and settings are not changed. This cannot be undone.",
         "Каждый звук хранится дважды. Удаление копий более низкого качества освободит %s. Сохранения и настройки не изменятся. Это нельзя отменить.",
         "Jeder Ton ist doppelt gespeichert. Das Entfernen der Kopien geringerer Qualität gibt %s frei. Spielstände und Einstellungen bleiben unverändert. Das lässt sich nicht rückgängig machen.",
         "Każdy dźwięk jest zapisany dwa razy. Usunięcie kopii niższej jakości zwolni %s. Zapisy i ustawienia pozostaną bez zmian. Tego nie można cofnąć."},
        {"These sounds have no higher-quality copy and will be kept:\n%s",
         "У этих звуков нет копии более высокого качества, они будут оставлены:\n%s",
         "Diese Töne haben keine Kopie höherer Qualität und bleiben erhalten:\n%s",
         "Te dźwięki nie mają kopii wyższej jakości i zostaną zachowane:\n%s"},
        {"Removes old shader files this game no longer uses and frees %s. Saves and settings are not changed. This cannot be undone.",
         "Удаляет старые файлы шейдеров, которые эта игра больше не использует, и освобождает %s. Сохранения и настройки не изменятся. Это нельзя отменить.",
         "Entfernt alte Shader-Dateien, die dieses Spiel nicht mehr verwendet, und gibt %s frei. Spielstände und Einstellungen bleiben unverändert. Das lässt sich nicht rückgängig machen.",
         "Usuwa stare pliki shaderów, których ta gra już nie używa, i zwalnia %s. Zapisy i ustawienia pozostaną bez zmian. Tego nie można cofnąć."},
        {"Remove", "Удалить", "Entfernen", "Usuń"},
        {"Cancel", "Отмена", "Abbrechen", "Anuluj"},
        {"Removing lower-quality sounds… %s", "Удаление звуков более низкого качества… %s", "Töne geringerer Qualität werden entfernt… %s", "Usuwanie dźwięków niższej jakości… %s"},
        {"Removing unused shader files… %s", "Удаление неиспользуемых файлов шейдеров… %s", "Nicht verwendete Shader-Dateien werden entfernt… %s", "Usuwanie nieużywanych plików shaderów… %s"},
        {"Freed %s.", "Освобождено %s.", "%s freigegeben.", "Zwolniono %s."},
        {"Cancelled. The game files were not changed.", "Отменено. Файлы игры не изменены.", "Abgebrochen. Die Spieldateien wurden nicht verändert.", "Anulowano. Pliki gry nie zostały zmienione."},
        {"Could not finish. The game files were not changed.", "Не удалось завершить. Файлы игры не изменены.", "Konnte nicht abgeschlossen werden. Die Spieldateien wurden nicht verändert.", "Nie udało się zakończyć. Pliki gry nie zostały zmienione."},
        {"Quit the game and wait for any other removal to finish.", "Выйдите из игры и дождитесь завершения другого удаления.", "Beenden Sie das Spiel und warten Sie, bis ein anderes Entfernen abgeschlossen ist.", "Zamknij grę i poczekaj na zakończenie innego usuwania."},
        {"Not enough free space.", "Недостаточно свободного места.", "Nicht genug freier Speicherplatz.", "Za mało wolnego miejsca."},
        {"Checking how much space can be freed…", "Проверяем, сколько места можно освободить…", "Es wird geprüft, wie viel Speicherplatz frei werden kann…", "Sprawdzanie, ile miejsca można zwolnić…"},
        {"Nothing to remove.", "Нечего удалять.", "Nichts zu entfernen.", "Nie ma nic do usunięcia."},
        {"Finish removal", "Завершить удаление", "Entfernen abschließen", "Dokończ usuwanie"},
        {"Discard", "Отменить подготовку", "Vorbereitung verwerfen", "Odrzuć przygotowaną kopię"},
        {"A removal was interrupted. Finish it, or discard the prepared copy.",
         "Удаление было прервано. Завершите его или отмените подготовленную копию.",
         "Ein Entfernen wurde unterbrochen. Schließen Sie es ab oder verwerfen Sie die vorbereitete Kopie.",
         "Usuwanie zostało przerwane. Dokończ je albo odrzuć przygotowaną kopię."},
        {"and %d more", "и ещё %d", "und %d weitere", "i jeszcze %d"}
    };

    private DataCleanupCard() { }

    static void add(Activity activity, LinearLayout parent) {
        LinearLayout card = column(activity);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(0xEB181B22);
        bg.setCornerRadius(dp(activity, 16));
        bg.setStroke(dp(activity, 1), 0x40FFFFFF);
        card.setBackground(bg);
        card.setPadding(dp(activity, 16), dp(activity, 10), dp(activity, 16), dp(activity, 14));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(activity, 12);
        parent.addView(card, lp);
        card.addView(heading(activity, line(activity, 0)));
        AtomicBoolean busy = new AtomicBoolean();
        section(activity, card, busy, "void", "The Void");
        section(activity, card, busy, "tension", "Tension");
    }

    private static void section(Activity activity, LinearLayout card, AtomicBoolean busy, String id, String title) {
        File folder = Launch.folder(activity, id, "game");
        if (folder == null || !new File(folder, "data/info.xml").isFile()) return;
        card.addView(heading(activity, title));
        TextView status = body(activity, line(activity, 15), MUTED);
        card.addView(status);
        LinearLayout actions = column(activity);
        card.addView(actions);
        scan(activity, folder, status, actions, busy, id);
    }

    private static void scan(Activity activity, File folder, TextView status, LinearLayout actions, AtomicBoolean busy, String id) {
        status.setText(line(activity, 15));
        actions.removeAllViews();
        new Thread(() -> {
            try {
                DataCleanup.Report report = DataCleanup.plan(folder, activity.getFilesDir());
                activity.runOnUiThread(() -> {
                    if (activity.isFinishing()) return;
                    show(activity, folder, status, actions, busy, id, report);
                });
            } catch (Exception e) {
                android.util.Log.w("DataCleanup", "plan", e);
                activity.runOnUiThread(() -> {
                    if (!activity.isFinishing()) status.setText(line(activity, 12));
                });
            }
        }, "data-cleanup-plan").start();
    }

    private static void show(Activity activity, File folder, TextView status, LinearLayout actions, AtomicBoolean busy,
                             String id, DataCleanup.Report report) {
        actions.removeAllViews();
        StringBuilder note = new StringBuilder();
        boolean soundPending = report.soundState != null;
        if (soundPending) note.append(line(activity, 19));
        if (!report.unique.isEmpty()) {
            if (note.length() > 0) note.append("\n\n");
            note.append(line(activity, 4).replace("%s", uniqueNames(activity, report.unique)));
        }
        if (report.soundBytes > 0) append(note, line(activity, 1) + "\n" + size(report.soundBytes));
        if (report.shaderBytes > 0) append(note, line(activity, 2) + "\n" + size(report.shaderBytes));
        if (!soundPending && report.soundBytes == 0 && report.shaderBytes == 0 && !report.shaderPending)
            append(note, line(activity, 16));
        status.setText(note.toString());
        if (soundPending) {
            actions.addView(button(activity, line(activity, 17), () -> confirm(activity, folder, status, actions, busy, id,
                line(activity, 19), true, false)));
            if ("prepared".equals(report.soundState))
                actions.addView(button(activity, line(activity, 18), () -> confirm(activity, folder, status, actions, busy, id,
                    line(activity, 19), false, true)));
        } else if (report.soundBytes > 0 || (report.hadBanks && !report.highAudio && report.unique.isEmpty())) {
            String message = line(activity, 3).replace("%s", size(report.soundBytes));
            if (!report.unique.isEmpty()) message += "\n\n" + line(activity, 4).replace("%s", uniqueNames(activity, report.unique));
            String body = message;
            actions.addView(button(activity, line(activity, 1), () -> confirm(activity, folder, status, actions, busy, id, body, true, false)));
        }
        if (report.shaderPending || report.shaderBytes > 0) {
            String message = report.shaderPending ? line(activity, 19) : line(activity, 5).replace("%s", size(report.shaderBytes));
            actions.addView(button(activity, line(activity, 2),
                () -> confirm(activity, folder, status, actions, busy, id, message, false, false)));
        }
    }

    private static void append(StringBuilder note, String line) {
        if (note.length() > 0) note.append("\n\n");
        note.append(line);
    }

    private static void confirm(Activity activity, File folder, TextView status, LinearLayout actions, AtomicBoolean busy,
                                String id, String message, boolean sounds, boolean discard) {
        if (busy.get()) return;
        AlertDialog dialog = new AlertDialog.Builder(activity)
            .setMessage(message)
            .setPositiveButton(discard ? line(activity, 18) : message.equals(line(activity, 19)) ? line(activity, 17) : line(activity, 6),
                (d, w) -> run(activity, folder, status, actions, busy, id, sounds, discard))
            .setNegativeButton(line(activity, 7), null)
            .create();
        dialog.setOnShowListener(shown -> {
            android.widget.Button positive = dialog.getButton(AlertDialog.BUTTON_POSITIVE);
            if (positive != null) positive.setTextColor(ACCENT);
        });
        dialog.show();
    }

    private static void run(Activity activity, File folder, TextView status, LinearLayout actions, AtomicBoolean busy,
                            String id, boolean sounds, boolean discard) {
        if (!busy.compareAndSet(false, true)) return;
        if (!discard && running(activity, id)) {
            busy.set(false);
            note(activity, line(activity, 13));
            return;
        }
        if (discard) {
            new Thread(() -> {
                String message;
                try (InstallUse held = InstallUse.acquire(folder)) {
                    DataCleanup.discardPrepared(folder);
                    message = line(activity, 11);
                } catch (Exception e) {
                    android.util.Log.w("DataCleanup", "discard", e);
                    message = outcome(activity, e);
                }
                String shown = message;
                activity.runOnUiThread(() -> {
                    busy.set(false);
                    if (activity.isFinishing()) return;
                    note(activity, shown);
                    scan(activity, folder, status, actions, busy, id);
                });
            }, "data-cleanup-discard").start();
            return;
        }
        AtomicBoolean cancel = new AtomicBoolean();
        AlertDialog progress = new AlertDialog.Builder(activity)
            .setMessage(line(activity, sounds ? 8 : 9).replace("%s", sounds ? size(0) : "0"))
            .setNegativeButton(line(activity, 7), (d, w) -> cancel.set(true))
            .setCancelable(false)
            .create();
        progress.setOnShowListener(shown -> {
            android.widget.Button negative = progress.getButton(AlertDialog.BUTTON_NEGATIVE);
            if (negative != null) negative.setTextColor(ACCENT);
        });
        progress.show();
        DataCleanup.Control control = new DataCleanup.Control() {
            public boolean cancelled() { return cancel.get(); }
            public void progress(long done, long total) {
                String text = line(activity, sounds ? 8 : 9).replace("%s", sounds
                    ? size(done) + " / " + size(total) : done + " / " + total);
                activity.runOnUiThread(() -> { if (progress.isShowing()) progress.setMessage(text); });
            }
        };
        new Thread(() -> {
            String message;
            try (InstallUse held = InstallUse.acquire(folder)) {
                DataCleanup.Result result = sounds
                    ? DataCleanup.applySounds(folder, control, null, null, running(activity, id))
                    : DataCleanup.applyShaders(folder, activity.getFilesDir(), control, running(activity, id));
                message = result.freed > 0 ? line(activity, 10).replace("%s", size(result.freed)) : line(activity, 16);
            } catch (Exception e) {
                android.util.Log.w("DataCleanup", "apply", e);
                message = outcome(activity, e);
            }
            String shown = message;
            activity.runOnUiThread(() -> {
                if (progress.isShowing()) progress.dismiss();
                busy.set(false);
                if (activity.isFinishing()) return;
                note(activity, shown);
                scan(activity, folder, status, actions, busy, id);
            });
        }, "data-cleanup-apply").start();
    }

    private static String outcome(Activity activity, Exception e) {
        if (e instanceof InstallUse.Busy) return line(activity, 13);
        String code = e instanceof DataCleanup.Failure ? ((DataCleanup.Failure) e).code : "";
        if ("cancelled".equals(code)) return line(activity, 11);
        if ("running".equals(code)) return line(activity, 13);
        if ("space".equals(code)) return line(activity, 14);
        return line(activity, 12);
    }

    private static void note(Activity activity, String message) {
        new AlertDialog.Builder(activity).setMessage(message).setPositiveButton(line(activity, 7), null).show();
    }

    private static boolean running(Activity activity, String id) {
        String name = "tension".equals(id) ? "org.thevoid.port.TensionActivity" : "org.thevoid.port.GameActivity";
        ActivityManager manager = (ActivityManager) activity.getSystemService(Context.ACTIVITY_SERVICE);
        try {
            String process = null;
            try {
                process = activity.getPackageManager().getActivityInfo(new ComponentName(activity.getPackageName(), name), 0).processName;
            } catch (PackageManager.NameNotFoundException ignored) { }
            if (process != null && !alive(manager, process)) return false;
            for (ActivityManager.AppTask task : manager.getAppTasks()) {
                ActivityManager.RecentTaskInfo info = task.getTaskInfo();
                if ((info.baseActivity != null && name.equals(info.baseActivity.getClassName()))
                        || (info.topActivity != null && name.equals(info.topActivity.getClassName())))
                    return true;
            }
        } catch (RuntimeException ignored) { }
        return false;
    }

    private static boolean alive(ActivityManager manager, String process) {
        List<ActivityManager.RunningAppProcessInfo> processes = manager.getRunningAppProcesses();
        if (processes != null)
            for (ActivityManager.RunningAppProcessInfo info : processes)
                if (process.equals(info.processName)) return true;
        return false;
    }

    private static String uniqueNames(Activity activity, List<String> names) {
        StringBuilder out = new StringBuilder();
        int shown = Math.min(20, names.size());
        for (int i = 0; i < shown; i++) {
            if (i > 0) out.append('\n');
            out.append(names.get(i).replace('\\', '/'));
        }
        if (names.size() > shown) {
            out.append('\n');
            out.append(line(activity, 20).replace("%d", Integer.toString(names.size() - shown)));
        }
        return out.toString();
    }

    static String size(long bytes) {
        if (bytes >= 1_000_000_000L) return String.format(Locale.ROOT, "%.1f GB", bytes / 1_000_000_000d);
        if (bytes >= 1_000_000L) return String.format(Locale.ROOT, "%.1f MB", bytes / 1_000_000d);
        if (bytes >= 1_000L) return String.format(Locale.ROOT, "%.1f KB", bytes / 1_000d);
        return bytes + " B";
    }

    private static String line(Activity activity, int row) {
        String code = Launch.language(activity);
        int column = "ru".equals(code) ? 1 : "de".equals(code) ? 2 : "pl".equals(code) ? 3 : 0;
        return COPY[row][column];
    }

    private static LinearLayout column(Activity activity) {
        LinearLayout layout = new LinearLayout(activity);
        layout.setOrientation(LinearLayout.VERTICAL);
        return layout;
    }

    private static TextView heading(Activity activity, String value) {
        TextView view = body(activity, value.toUpperCase(Locale.getDefault()), ACCENT);
        view.setTextSize(12);
        view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        view.setLetterSpacing(0.08f);
        return view;
    }

    private static TextView body(Activity activity, String value, int color) {
        TextView view = new TextView(activity);
        view.setText(value);
        view.setTextSize(14);
        view.setTextColor(color);
        view.setTypeface(Typeface.create("sans-serif", Typeface.NORMAL));
        return view;
    }

    private static TextView button(Activity activity, String label, Runnable action) {
        TextView view = new TextView(activity);
        view.setText(label);
        view.setGravity(Gravity.CENTER);
        view.setTextSize(15);
        view.setTextColor(TEXT);
        view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        view.setMinHeight(dp(activity, 46));
        view.setPadding(dp(activity, 14), dp(activity, 8), dp(activity, 14), dp(activity, 8));
        GradientDrawable shape = new GradientDrawable();
        shape.setCornerRadius(dp(activity, 12));
        shape.setColor(0xFF262A33);
        GradientDrawable mask = new GradientDrawable();
        mask.setCornerRadius(dp(activity, 12));
        mask.setColor(Color.WHITE);
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(0x30FFFFFF), shape, mask));
        view.setOnClickListener(v -> action.run());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(activity, 8);
        view.setLayoutParams(lp);
        return view;
    }

    private static int dp(Activity activity, float value) {
        return Math.round(value * activity.getResources().getDisplayMetrics().density);
    }
}
