package app.lekhani;

import android.os.Build;
import android.text.format.Formatter;
import android.widget.LinearLayout;
import android.widget.TextView;

final class SpeedResult {
    private final Paper paper;
    private final Writer.Benchmark result;
    private final String totals;
    private final String device;
    private final String[] headings;

    SpeedResult(Paper paper, Writer.Benchmark result) {
        this.paper = paper;
        this.result = result;
        totals = string(R.string.bench_load, result.loadSeconds());
        String processor = Build.VERSION.SDK_INT >= 31 ? Build.SOC_MODEL : Build.HARDWARE;
        device = string(R.string.bench_device, Build.MODEL, Build.VERSION.RELEASE, processor,
                size(result.totalBytes()), size(result.freeBytes()), size(result.peakPssBytes()));
        headings = new String[]{string(R.string.bench_threads), string(R.string.bench_seconds),
                string(R.string.bench_speed)};
    }

    void render(LinearLayout page) {
        row(page, headings, R.color.quiet);
        for (Writer.Trial trial : result.trials()) row(page, values(trial), R.color.ink);
        paper.add(page, paper.text(totals, 16, R.color.quiet), 16);
        for (Writer.Trial trial : result.trials()) {
            paper.add(page, paper.text(transcript(trial), 17, R.color.ink), 16);
        }
        paper.add(page, paper.text(device, 16, R.color.quiet), 16);
    }

    String report() {
        StringBuilder report = new StringBuilder(String.join(" | ", headings));
        for (Writer.Trial trial : result.trials()) {
            report.append('\n').append(String.join(" | ", values(trial)));
        }
        report.append("\n\n").append(totals).append("\n\n").append(device);
        for (Writer.Trial trial : result.trials()) report.append("\n\n").append(transcript(trial));
        return report.toString();
    }

    int fastest() {
        Writer.Trial fastest = result.trials()[0];
        for (Writer.Trial trial : result.trials()) {
            if (trial.seconds() < fastest.seconds()) fastest = trial;
        }
        return fastest.threads();
    }

    private void row(LinearLayout page, String[] values, int ink) {
        LinearLayout row = new LinearLayout(paper.context);
        row.setBaselineAligned(false);
        for (int i = 0; i < values.length; i++) {
            TextView cell = paper.text(values[i], 16, ink);
            cell.setPaddingRelative(0, 0, paper.dp(8), 0);
            row.addView(cell, new LinearLayout.LayoutParams(0, -2, i == 0 ? 1 : 2));
        }
        paper.add(page, row, 8);
    }

    private String[] values(Writer.Trial trial) {
        return new String[]{Integer.toString(trial.threads()),
                string(R.string.bench_time_value, trial.seconds()),
                string(R.string.bench_speed_value, result.audioSeconds() / Math.max(0.001, trial.seconds()))};
    }

    private String transcript(Writer.Trial trial) {
        return string(R.string.bench_text, trial.threads(),
                trial.text().isEmpty() ? string(R.string.no_speech) : trial.text());
    }

    private String size(long bytes) {
        return Formatter.formatShortFileSize(paper.context, bytes);
    }

    private String string(int resource, Object... args) {
        return paper.context.getString(resource, args);
    }
}
