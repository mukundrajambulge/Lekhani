package app.lekhani;

import android.content.Context;
import android.content.SharedPreferences;

final class AppSettings {
    static final String[] LANGUAGES = {"mr", "hi", "en"};

    private AppSettings() {}

    static SharedPreferences of(Context context) {
        return context.getSharedPreferences("settings", Context.MODE_PRIVATE);
    }

    static String language(Context context) {
        return of(context).getString("language", "mr");
    }

    static boolean validLanguage(String code) {
        return "mr".equals(code) || "hi".equals(code) || "en".equals(code);
    }

    static int threads(Context context) {
        return of(context).getInt("threads", 4);
    }
}
