package app.lekhani;

import java.util.Arrays;

final class Chunks {
    private static final int WINDOW = Recorder.RATE / 10;
    private static final int MAX_WINDOWS = 200;
    private static final int EARLY_PAUSE = 50;
    private static final int SEARCH_FROM = 120;
    private static final double SILENCE = 0.003 * 0.003;
    private static final double PAUSE = 0.012 * 0.012;

    interface Output {
        void piece(float[] sound) throws Exception;
    }

    private final Output output;
    private final float[] buffer = new float[MAX_WINDOWS * WINDOW];
    private final double[] energy = new double[MAX_WINDOWS];
    private int used;
    private double squares;

    Chunks(Output output) {
        this.output = output;
    }

    void add(float[] samples, int count) throws Exception {
        for (int i = 0; i < count; i++) {
            float sample = samples[i];
            buffer[used++] = sample;
            squares += sample * sample;
            if (used % WINDOW != 0) continue;
            int windows = used / WINDOW;
            double mean = squares / WINDOW;
            energy[windows - 1] = mean;
            squares = 0;
            if (windows > EARLY_PAUSE && mean < PAUSE && energy[windows - 2] < PAUSE) {
                // Wait for a second quiet window so brief dips do not split a word.
                emit(energy[windows - 2] <= mean ? windows - 1 : windows);
            } else if (windows == MAX_WINDOWS) {
                int quietest = SEARCH_FROM - 1;
                for (int j = SEARCH_FROM; j < MAX_WINDOWS; j++) {
                    if (energy[j] < energy[quietest]) quietest = j;
                }
                emit(quietest + 1);
            }
        }
    }

    void finish() throws Exception {
        int complete = used / WINDOW;
        int remainder = used % WINDOW;
        // Pad the last window with silence for the same 100 ms energy test.
        if ((remainder > 0 && squares / WINDOW >= SILENCE) || heard(complete)) {
            output.piece(Arrays.copyOf(buffer, used));
        }
        used = 0;
        squares = 0;
    }

    private void emit(int windows) throws Exception {
        int end = windows * WINDOW;
        if (heard(windows)) output.piece(Arrays.copyOf(buffer, end));
        used -= end;
        System.arraycopy(buffer, end, buffer, 0, used);
        System.arraycopy(energy, windows, energy, 0, used / WINDOW);
    }

    private boolean heard(int windows) {
        for (int i = 0; i < windows; i++) {
            if (energy[i] >= SILENCE) return true;
        }
        return false;
    }
}
