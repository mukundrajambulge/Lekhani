package app.lekhani;

import android.content.Context;

import java.io.File;
import java.nio.charset.StandardCharsets;

/** The accurate speech model on this phone. One thing at a time; never call it on the window's thread. */
public final class Engine {
    static { System.loadLibrary("lekhani"); }

    private static String loaded = "";

    private Engine() {}

    private static native int load(String libs, String path, int threads);
    private static native byte[] run(float[] sound, String language);
    private static native void unload();

    /** -> "" or what went wrong. Does nothing if this model is already in memory with as many threads. */
    public static synchronized String open(Context c, File model, int threads) {
        String key = model.getPath() + "|" + model.length() + "|" + threads;
        if (key.equals(loaded)) return "";
        loaded = "";
        int code = load(c.getApplicationInfo().nativeLibraryDir, model.getPath(), threads);
        if (code != 0) return "The speech model could not be opened (" + code + ")";
        loaded = key;
        return "";
    }

    /** sound: 16,000 samples a second, -1 to 1. language: "mr", "hi" or "en". */
    public static synchronized String write(float[] sound, String language) throws Exception {
        byte[] got = run(sound, language);
        String text = new String(got, 1, got.length - 1, StandardCharsets.UTF_8).trim();
        if (got[0] != 0) throw new Exception(text);
        return text;
    }

    public static synchronized void close() { unload(); loaded = ""; }
}
