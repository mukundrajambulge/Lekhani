package app.lekhani;

import android.content.Context;
import android.util.AtomicFile;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

final class History {
    record Entry(long time, String text) {}

    private final AtomicFile file;
    private final List<Entry> entries = new ArrayList<>();

    History(Context context) {
        file = new AtomicFile(new File(context.getFilesDir(), "history.json"));
    }

    List<Entry> entries() {
        return entries;
    }

    void load() throws IOException, JSONException {
        entries.clear();
        JSONArray array;
        try {
            array = new JSONArray(new String(file.readFully(), StandardCharsets.UTF_8));
        } catch (FileNotFoundException e) {
            return;
        }
        for (int i = 0; i < Math.min(50, array.length()); i++) {
            JSONObject item = array.getJSONObject(i);
            entries.add(new Entry(item.getLong("time"), item.getString("text")));
        }
    }

    void add(String text) throws IOException, JSONException {
        List<Entry> updated = new ArrayList<>(entries);
        updated.add(0, new Entry(System.currentTimeMillis(), text));
        if (updated.size() > 50) updated.remove(50);
        save(updated);
    }

    void delete(Entry entry) throws IOException, JSONException {
        List<Entry> updated = new ArrayList<>(entries);
        updated.remove(entry);
        save(updated);
    }

    void clear() throws IOException, JSONException {
        save(new ArrayList<>());
    }

    private void save(List<Entry> updated) throws IOException, JSONException {
        JSONArray array = new JSONArray();
        for (Entry entry : updated) {
            JSONObject item = new JSONObject();
            item.put("time", entry.time());
            item.put("text", entry.text());
            array.put(item);
        }
        FileOutputStream output = file.startWrite();
        try {
            output.write(array.toString().getBytes(StandardCharsets.UTF_8));
            file.finishWrite(output);
        } catch (IOException e) {
            file.failWrite(output);
            throw e;
        }
        entries.clear();
        entries.addAll(updated);
    }
}
