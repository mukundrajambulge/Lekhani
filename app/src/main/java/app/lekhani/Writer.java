package app.lekhani;

import android.app.ActivityManager;
import android.content.Context;
import android.os.Debug;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import java.io.File;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.util.Locale;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

final class Writer {
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final ScheduledThreadPoolExecutor WORK = new ScheduledThreadPoolExecutor(1,
            task -> new Thread(task, "Lekhani speech engine"));
    private static ScheduledFuture<?> unload;
    private static boolean engineOpen;

    static {
        WORK.setRemoveOnCancelPolicy(true);
    }

    interface Done<T> {
        void finished(T value, String error);
    }

    record Trial(int threads, double seconds, String text) {}
    record Benchmark(Trial[] trials, double audioSeconds, double loadSeconds,
                     long totalBytes, long freeBytes, long peakPssBytes) {}

    private Writer() {}

    static final class Dictation implements Recorder.Listener {
        private final Context context;
        private final File model;
        private final int threads;
        private final String language;
        private final Done<String> done;
        private final Level level;
        private final CaptureEnd captureEnd;
        private final Chunks chunks = new Chunks(this::enqueue);
        private final StringBuilder text = new StringBuilder();
        private String failure;

        Dictation(Context context, File model, Level level, CaptureEnd captureEnd, Done<String> done) {
            this.context = context.getApplicationContext();
            this.model = model;
            this.threads = AppSettings.threads(context);
            this.language = AppSettings.language(context);
            this.level = level;
            this.captureEnd = captureEnd;
            this.done = done;
        }

        @Override public void samples(float[] samples, int count, float rms) {
            MAIN.post(() -> level.update(rms));
            // This output only submits work, so AudioRecord can keep reading.
            try {
                chunks.add(samples, count);
            } catch (Exception e) {
                throw new IllegalStateException(e);
            }
        }

        @Override public void ended(int micError) {
            MAIN.post(() -> captureEnd.ended(micError));
            try {
                if (micError == 0) chunks.finish();
            } catch (Exception e) {
                throw new IllegalStateException(e);
            }
            WORK.execute(() -> {
                String error = micError == 0 ? failure : context.getString(micError);
                String result = error == null ? text.toString() : "";
                MAIN.post(() -> done.finished(result, error));
            });
        }

        private void enqueue(float[] sound) {
            WORK.execute(() -> {
                if (failure != null) return;
                try {
                    open(context, model, threads);
                    join(text, Engine.write(sound, language));
                } catch (Exception | LinkageError e) {
                    failure = reason(context, e);
                } finally {
                    idle();
                }
            });
        }
    }

    interface Level { void update(float rms); }
    interface CaptureEnd { void ended(int error); }

    static void benchmark(Context context, File model, float[] audio, Done<Benchmark> done) {
        Context app = context.getApplicationContext();
        String language = AppSettings.language(context);
        WORK.execute(() -> {
            AtomicLong peak = new AtomicLong();
            Thread sampler = new Thread(() -> {
                while (!Thread.currentThread().isInterrupted()) {
                    samplePss(peak);
                    try {
                        Thread.sleep(200);
                    } catch (InterruptedException e) {
                        return;
                    }
                }
            }, "Lekhani memory sampler");
            sampler.start();
            try {
                close();
                Trial[] results = new Trial[3];
                double firstLoad = 0;
                for (int i = 0; i < results.length; i++) {
                    int threads = 2 + i * 2;
                    long before = SystemClock.elapsedRealtimeNanos();
                    open(app, model, threads);
                    if (i == 0) firstLoad = secondsSince(before);
                    samplePss(peak);
                    before = SystemClock.elapsedRealtimeNanos();
                    String text = Engine.write(audio, language);
                    double run = secondsSince(before);
                    samplePss(peak);
                    results[i] = new Trial(threads, run, text);
                }
                ActivityManager.MemoryInfo memory = new ActivityManager.MemoryInfo();
                app.getSystemService(ActivityManager.class).getMemoryInfo(memory);
                Benchmark result = new Benchmark(results, (double) audio.length / Recorder.RATE,
                        firstLoad, memory.totalMem, memory.availMem, peak.get() * 1024);
                MAIN.post(() -> done.finished(result, null));
            } catch (Exception | LinkageError e) {
                MAIN.post(() -> done.finished(null, reason(app, e)));
            } finally {
                sampler.interrupt();
                idle();
            }
        });
    }

    static void builderTest(Context context, String modelPath, String wavPath, String language,
                            Done<String> done) {
        Context app = context.getApplicationContext();
        int threads = AppSettings.threads(context);
        WORK.execute(() -> {
            String text = "";
            String error = null;
            double loadSeconds = 0;
            double runSeconds = 0;
            try {
                if (modelPath == null || wavPath == null || !AppSettings.validLanguage(language)) {
                    throw new IOException(app.getString(R.string.test_args_error));
                }
                try (RandomAccessFile wav = new RandomAccessFile(wavPath, "r")) {
                    long samples = seekToPcm(app, wav);
                    close();
                    long before = SystemClock.elapsedRealtimeNanos();
                    try {
                        open(app, new File(modelPath), threads);
                    } finally {
                        loadSeconds = secondsSince(before);
                    }
                    before = SystemClock.elapsedRealtimeNanos();
                    try {
                        text = writeWav(wav, samples, language);
                    } finally {
                        runSeconds = secondsSince(before);
                    }
                }
            } catch (Exception | LinkageError e) {
                error = reason(app, e);
            } finally {
                idle();
            }
            Log.i("LekhaniTest", error == null ? "TEXT " + oneLine(text) : "FAILED " + oneLine(error));
            Log.i("LekhaniTest", String.format(Locale.US, "SECONDS %.3f %.3f", loadSeconds, runSeconds));
            String result = text;
            String failure = error;
            MAIN.post(() -> done.finished(result, failure));
        });
    }

    private static void open(Context context, File model, int threads) throws IOException {
        String error = Engine.open(context, model, threads);
        engineOpen = error.isEmpty();
        if (!engineOpen) throw new IOException(error);
    }

    private static void close() {
        if (!engineOpen) return;
        Engine.close();
        engineOpen = false;
    }

    private static void idle() {
        if (unload != null) unload.cancel(false);
        unload = engineOpen ? WORK.schedule(Writer::close, 5, TimeUnit.MINUTES) : null;
    }

    private static void samplePss(AtomicLong peak) {
        Debug.MemoryInfo memory = new Debug.MemoryInfo();
        Debug.getMemoryInfo(memory);
        peak.accumulateAndGet(memory.getTotalPss(), Math::max);
    }

    private static void join(StringBuilder text, String piece) {
        if (piece.isEmpty()) return;
        if (text.length() != 0) text.append(' ');
        text.append(piece);
    }

    private static double secondsSince(long start) {
        return (SystemClock.elapsedRealtimeNanos() - start) / 1_000_000_000.0;
    }

    private static String oneLine(String text) {
        return text.replace('\n', ' ').replace('\r', ' ');
    }

    private static String reason(Context context, Throwable error) {
        String message = error.getMessage();
        return message == null || message.isEmpty() ? context.getString(R.string.write_failed) : message;
    }

    private static long seekToPcm(Context context, RandomAccessFile input) throws IOException {
        IOException invalid = new IOException(context.getString(R.string.test_wav_error));
        if (input.length() < 12 || input.readInt() != 0x52494646) throw invalid; // RIFF
        long end = 8 + unsignedInt(input);
        if (end > input.length() || end < 12 || input.readInt() != 0x57415645) throw invalid; // WAVE
        boolean pcm = false;
        long offset = -1;
        long size = 0;
        while (input.getFilePointer() + 8 <= end) {
            int type = input.readInt();
            long length = unsignedInt(input);
            long start = input.getFilePointer();
            long next = start + length + (length & 1);
            if (next > end) throw invalid;
            if (type == 0x666d7420) { // fmt
                pcm = isPcm16(input, length);
            } else if (type == 0x64617461 && offset < 0) { // data
                offset = start;
                size = length;
            }
            input.seek(next);
        }
        if (!pcm || offset < 0 || size == 0 || size % 2 != 0) throw invalid;
        input.seek(offset);
        return size / 2;
    }

    private static boolean isPcm16(RandomAccessFile input, long length) throws IOException {
        if (length < 16) return false;
        int format = unsignedShort(input);
        int channels = unsignedShort(input);
        long rate = unsignedInt(input);
        long bytesPerSecond = unsignedInt(input);
        int blockSize = unsignedShort(input);
        int bits = unsignedShort(input);
        if (channels != 1 || rate != Recorder.RATE || bytesPerSecond != Recorder.RATE * 2
                || blockSize != 2 || bits != 16) return false;
        if (format == 1) return true;
        if (format != 0xfffe || length < 40 || unsignedShort(input) < 22
                || unsignedShort(input) != 16) return false;
        input.readInt(); // Channel mask. The channel count above must still be one.
        return unsignedInt(input) == 1 && input.readInt() == 0x00001000
                && input.readLong() == 0x800000AA00389B71L; // PCM subformat GUID
    }

    private static String writeWav(RandomAccessFile input, long remaining, String language) throws Exception {
        byte[] pcm = new byte[16 * 1024];
        if (remaining <= 20 * Recorder.RATE) {
            float[] audio = new float[(int) remaining];
            for (int offset = 0; offset < audio.length;) {
                int count = Math.min(pcm.length / 2, audio.length - offset);
                readSamples(input, pcm, audio, offset, count);
                offset += count;
            }
            return Engine.write(audio, language);
        }
        StringBuilder joined = new StringBuilder();
        Chunks chunks = new Chunks(piece -> join(joined, Engine.write(piece, language)));
        float[] buffer = new float[pcm.length / 2];
        while (remaining > 0) {
            int count = (int) Math.min(buffer.length, remaining);
            readSamples(input, pcm, buffer, 0, count);
            chunks.add(buffer, count);
            remaining -= count;
        }
        chunks.finish();
        return joined.toString();
    }

    private static void readSamples(RandomAccessFile input, byte[] pcm, float[] output,
                                    int offset, int count) throws IOException {
        input.readFully(pcm, 0, count * 2);
        for (int i = 0; i < count; i++) {
            output[offset + i] = (short) ((pcm[i * 2] & 255) | (pcm[i * 2 + 1] << 8)) / 32768f;
        }
    }

    private static long unsignedInt(RandomAccessFile input) throws IOException {
        return Integer.toUnsignedLong(Integer.reverseBytes(input.readInt()));
    }

    private static int unsignedShort(RandomAccessFile input) throws IOException {
        return Short.toUnsignedInt(Short.reverseBytes(input.readShort()));
    }
}
