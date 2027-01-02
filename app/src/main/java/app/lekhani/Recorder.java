package app.lekhani;

import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;

import java.util.concurrent.atomic.AtomicBoolean;

final class Recorder {
    static final int RATE = 16_000;
    static final int MAX_SECONDS = 600;
    static final int LEVEL_FRAME = 640;
    private static final AtomicBoolean IN_USE = new AtomicBoolean();

    interface Listener {
        void samples(float[] samples, int count, float level);
        void ended(int error);
    }

    private final int limit;
    private final Listener listener;
    private volatile boolean stopping;

    Recorder(int seconds, Listener listener) {
        limit = Math.min(seconds, MAX_SECONDS) * RATE;
        this.listener = listener;
    }

    boolean start() {
        if (!IN_USE.compareAndSet(false, true)) return false;
        new Thread(this::capture, "Lekhani microphone").start();
        return true;
    }

    void stop() {
        stopping = true;
    }

    private void capture() {
        AudioRecord input = null;
        int error = 0;
        try {
            int minimum = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT);
            if (minimum <= 0) throw new IllegalStateException();
            input = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                    Math.max(minimum, LEVEL_FRAME * 4));
            if (input.getState() != AudioRecord.STATE_INITIALIZED) throw new IllegalStateException();
            if (!stopping) {
                input.startRecording();
                if (input.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                    throw new IllegalStateException();
                }
                short[] pcm = new short[LEVEL_FRAME];
                float[] samples = new float[LEVEL_FRAME];
                int total = 0;
                while (!stopping && total < limit) {
                    int count = input.read(pcm, 0, Math.min(pcm.length, limit - total),
                            AudioRecord.READ_BLOCKING);
                    if (count <= 0) throw new IllegalStateException();
                    float squares = 0;
                    for (int i = 0; i < count; i++) {
                        float sample = pcm[i] / 32768f;
                        samples[i] = sample;
                        squares += sample * sample;
                    }
                    total += count;
                    listener.samples(samples, count, (float) Math.sqrt(squares / count));
                }
            }
        } catch (RuntimeException e) {
            error = R.string.mic_error;
        } finally {
            try {
                if (input != null) {
                    try {
                        if (input.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) input.stop();
                    } finally {
                        input.release();
                    }
                }
            } catch (RuntimeException e) {
                error = R.string.mic_error;
            } finally {
                IN_USE.set(false);
                listener.ended(error);
            }
        }
    }
}
