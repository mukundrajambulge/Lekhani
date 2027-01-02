package app.lekhani;

import android.graphics.Canvas;
import android.graphics.Paint;
import android.view.View;

import java.util.Arrays;

final class WaveView extends View {
    private final float[] levels = new float[48];
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private int next;

    WaveView(Paper paper) {
        super(paper.context);
        paint.setColor(paper.color(R.color.green_text));
        paint.setStrokeWidth(paper.dp(2));
        paint.setStrokeCap(Paint.Cap.ROUND);
        setContentDescription(getContext().getString(R.string.wave));
    }

    void update(float rms) {
        levels[next] = Math.min(1, rms * 9);
        next = (next + 1) % levels.length;
        invalidate();
    }

    void reset() {
        Arrays.fill(levels, 0);
        next = 0;
        invalidate();
    }

    @Override protected void onDraw(Canvas canvas) {
        float middle = getHeight() / 2f;
        float step = (float) getWidth() / levels.length;
        for (int i = 0; i < levels.length; i++) {
            float height = Math.max(1, (middle - 3) * levels[(next + i) % levels.length]);
            float x = (i + 0.5f) * step;
            canvas.drawLine(x, middle - height, x, middle + height, paint);
        }
    }
}
