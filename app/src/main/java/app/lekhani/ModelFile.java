package app.lekhani;

import android.content.Context;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;

final class ModelFile {
    private static final long SIZE = 847_385_024L;
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    static boolean copying;
    static int progress;
    static int error;
    static Runnable changed;

    private ModelFile() {}

    static File ready(Context context) {
        File folder = context.getExternalFilesDir(null);
        if (folder == null) return null;
        File file = new File(folder, "flex.gguf");
        if (!file.isFile() || file.length() != SIZE) return null;
        try (InputStream input = Files.newInputStream(file.toPath())) {
            return hasMagic(input) ? file : null;
        } catch (IOException | SecurityException e) {
            return null;
        }
    }

    // The application context lets the copy continue if the activity is recreated.
    static void startCopy(Context context, Uri uri) {
        if (copying) return;
        copying = true;
        progress = 0;
        error = 0;
        notifyChanged();
        Context app = context.getApplicationContext();
        new Thread(() -> {
            int result;
            try {
                result = copy(app, uri);
            } catch (IOException | SecurityException e) {
                result = R.string.copy_failed;
            }
            int message = result;
            MAIN.post(() -> {
                copying = false;
                error = message;
                notifyChanged();
            });
        }, "Lekhani model copy").start();
    }

    private static int copy(Context context, Uri uri) throws IOException {
        File folder = context.getExternalFilesDir(null);
        if (folder == null) return R.string.storage_unavailable;
        if (ready(context) != null) return 0;
        File part = new File(folder, "flex.gguf.part");
        Files.deleteIfExists(part.toPath());
        if (folder.getUsableSpace() < SIZE) return R.string.storage_full;
        try {
            try (InputStream input = context.getContentResolver().openInputStream(uri)) {
                if (input == null) return R.string.copy_failed;
                if (!hasMagic(input)) return R.string.invalid_model;
                try (FileOutputStream output = new FileOutputStream(part)) {
                    output.write(new byte[]{'G', 'G', 'U', 'F'});
                    long size = 4;
                    int last = 0;
                    byte[] buffer = new byte[256 * 1024];
                    for (int count; (count = input.read(buffer)) != -1;) {
                        size += count;
                        if (size > SIZE) return R.string.invalid_model;
                        output.write(buffer, 0, count);
                        int percent = (int) (size * 100 / SIZE);
                        if (percent != last) {
                            last = percent;
                            MAIN.post(() -> {
                                progress = percent;
                                notifyChanged();
                            });
                        }
                    }
                    if (size != SIZE) return R.string.invalid_model;
                    output.getFD().sync();
                }
            }
            if (ready(context) == null) {
                Files.move(part.toPath(), new File(folder, "flex.gguf").toPath(),
                        StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            }
            return 0;
        } finally {
            Files.deleteIfExists(part.toPath());
        }
    }

    private static boolean hasMagic(InputStream input) throws IOException {
        return input.read() == 'G' && input.read() == 'G' && input.read() == 'U' && input.read() == 'F';
    }

    private static void notifyChanged() {
        if (changed != null) changed.run();
    }
}
