package app.lekhani;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

final class Paper {
    final Context context;
    private final Typeface regular;
    private final Typeface semibold;
    private final Typeface title;

    Paper(Context context) {
        this.context = context;
        regular = context.getResources().getFont(R.font.mukta_regular);
        semibold = context.getResources().getFont(R.font.mukta_semibold);
        title = context.getResources().getFont(R.font.tiro_marathi);
    }

    int dp(int number) {
        return Math.round(number * context.getResources().getDisplayMetrics().density);
    }

    int color(int resource) {
        return context.getColor(resource);
    }

    void type(TextView view, int size, int ink) {
        view.setTypeface(regular);
        view.setTextSize(size);
        view.setTextColor(color(ink));
    }

    TextView text(CharSequence label, int size, int ink) {
        TextView view = new TextView(context);
        type(view, size, ink);
        view.setText(label);
        return view;
    }

    TextView heading(int label) {
        TextView view = text(context.getString(label), 32, R.color.ink);
        view.setTypeface(title);
        view.setAccessibilityHeading(true);
        return view;
    }

    Button button(int label, View.OnClickListener click) {
        Button view = new Button(context);
        view.setAllCaps(false);
        view.setText(label);
        view.setContentDescription(context.getString(label));
        view.setOnClickListener(click);
        view.setTextSize(16);
        view.setTypeface(semibold);
        view.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
        view.setMinHeight(dp(48));
        view.setMinimumHeight(dp(48));
        view.setMinWidth(0);
        view.setMinimumWidth(0);
        view.setPadding(dp(16), 0, dp(16), 0);
        view.setStateListAnimator(null);
        view.setBackgroundTintList(null);
        buttonColor(view, R.color.surface, R.color.ink, true);
        return view;
    }

    void buttonColor(Button view, int fill, int foreground, boolean border) {
        int normal = foreground == 0 ? Color.WHITE : color(foreground);
        view.setTextColor(new ColorStateList(new int[][]{
                {-android.R.attr.state_enabled}, {}}, new int[]{color(R.color.quiet), normal}));
        view.setBackground(touch(fill, border, foreground == 0));
    }

    void label(Button view, int label) {
        view.setText(label);
        view.setContentDescription(context.getString(label));
    }

    GradientDrawable shape(int fill, boolean border) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color(fill));
        shape.setCornerRadius(dp(12));
        if (border) shape.setStroke(dp(1), color(R.color.line));
        return shape;
    }

    RippleDrawable touch(int fill, boolean border, boolean onColor) {
        GradientDrawable shape = shape(fill, border);
        return new RippleDrawable(ColorStateList.valueOf(onColor ? 0x40FFFFFF : 0x300B5D57), shape, null);
    }

    LinearLayout column() {
        LinearLayout view = new LinearLayout(context);
        view.setOrientation(LinearLayout.VERTICAL);
        return view;
    }

    void add(LinearLayout parent, View item, int gap) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(gap);
        parent.addView(item, params);
    }

    void row(LinearLayout parent, int gap, int spacing, View... items) {
        LinearLayout row = new LinearLayout(context);
        row.setBaselineAligned(false);
        for (int i = 0; i < items.length; i++) {
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, -1, 1);
            if (i > 0) params.setMarginStart(dp(spacing));
            row.addView(items[i], params);
        }
        add(parent, row, gap);
    }
}
