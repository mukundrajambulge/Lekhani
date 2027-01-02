package app.lekhani;

import android.Manifest;
import android.accessibilityservice.AccessibilityService;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.Point;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.ProgressBar;
import android.widget.Toast;

import java.io.File;

public final class BubbleService extends AccessibilityService {
    private WindowManager windows;
    private WindowManager.LayoutParams position;
    private FrameLayout bubble;
    private ImageView mic;
    private LevelRing ring;
    private ProgressBar spinner;
    private AccessibilityNodeInfo target;
    private Recorder recorder;
    private boolean recording;
    private boolean connected;
    private boolean attached;
    private float downY;
    private int startY;
    private boolean dragging;

    @Override protected void onServiceConnected() {
        connected = true;
        windows = getSystemService(WindowManager.class);
        updateFocus();
    }

    @Override public void onAccessibilityEvent(AccessibilityEvent event) {
        if (connected) updateFocus();
    }

    @Override public void onInterrupt() {
        if (recorder != null) MicService.stop(recorder);
    }

    @Override public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        if (connected) {
            hide();
            bubble = null;
            updateFocus();
        }
    }

    @Override public void onDestroy() {
        connected = false;
        if (recorder != null) MicService.stop(recorder);
        forgetTarget();
        hide();
        super.onDestroy();
    }

    private AccessibilityNodeInfo focusedEditor() {
        AccessibilityNodeInfo node = findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (node == null) return null;
        AccessibilityWindowInfo window = node.getWindow();
        boolean appWindow = window != null && window.getType() == AccessibilityWindowInfo.TYPE_APPLICATION;
        if (window != null) window.recycle();
        if (appWindow && node.isEditable() && node.isFocused() && node.isEnabled()
                && node.isVisibleToUser() && !password(node) && node.getPackageName() != null
                && !getPackageName().contentEquals(node.getPackageName())) return node;
        node.recycle();
        return null;
    }

    private static boolean password(AccessibilityNodeInfo node) {
        if (node.isPassword()) return true;
        int type = node.getInputType() & (InputType.TYPE_MASK_CLASS | InputType.TYPE_MASK_VARIATION);
        return type == (InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD)
                || type == (InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD)
                || type == (InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD)
                || type == (InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_VARIATION_PASSWORD);
    }

    private void updateFocus() {
        AccessibilityNodeInfo field = focusedEditor();
        if (target != null && !target.equals(field)) {
            forgetTarget();
            if (recording && recorder != null) MicService.stop(recorder);
        }
        if (field == null) {
            hide();
        } else {
            field.recycle();
            show();
        }
    }

    private void show() {
        if (attached) return;
        if (bubble == null) createBubble();
        position.y = Math.round(maxY() * AppSettings.of(this).getFloat("bubble_y", 0.45f));
        render();
        try {
            windows.addView(bubble, position);
            attached = true;
        } catch (WindowManager.BadTokenException | IllegalStateException e) {
            attached = false;
        }
    }

    private void hide() {
        if (!attached) return;
        attached = false;
        windows.removeViewImmediate(bubble);
    }

    private void createBubble() {
        int size = dp(48);
        position = new WindowManager.LayoutParams(size, size, WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                PixelFormat.TRANSLUCENT);
        position.gravity = Gravity.TOP | Gravity.RIGHT;
        position.setTitle(getString(R.string.app_name));
        bubble = new FrameLayout(this);
        bubble.setFocusable(true);
        bubble.setOnClickListener(view -> tap());
        bubble.setOnTouchListener(this::drag);
        mic = new ImageView(this);
        mic.setImageResource(R.drawable.ic_mic);
        mic.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        bubble.addView(mic, centered(24));
        ring = new LevelRing();
        bubble.addView(ring, centered(48));
        spinner = new ProgressBar(this);
        spinner.setIndeterminateTintList(ColorStateList.valueOf(Color.WHITE));
        spinner.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        bubble.addView(spinner, centered(24));
    }

    private FrameLayout.LayoutParams centered(int size) {
        return new FrameLayout.LayoutParams(dp(size), dp(size), Gravity.CENTER);
    }

    private void render() {
        if (bubble == null) return;
        boolean working = recorder != null && !recording;
        bubble.setContentDescription(getString(recording ? R.string.stop : working ? R.string.writing : R.string.speak));
        bubble.setEnabled(!working);
        GradientDrawable circle = new GradientDrawable();
        circle.setShape(GradientDrawable.OVAL);
        circle.setColor(getColor(recording ? R.color.red : R.color.green));
        bubble.setBackground(new RippleDrawable(ColorStateList.valueOf(0x44FFFFFF), circle, null));
        mic.setVisibility(recording || working ? View.GONE : View.VISIBLE);
        ring.setVisibility(recording ? View.VISIBLE : View.GONE);
        spinner.setVisibility(working ? View.VISIBLE : View.GONE);
    }

    private boolean drag(View view, MotionEvent event) {
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                downY = event.getRawY();
                startY = position.y;
                dragging = false;
                view.setPressed(true);
                return true;
            case MotionEvent.ACTION_MOVE:
                float delta = event.getRawY() - downY;
                if (Math.abs(delta) > ViewConfiguration.get(this).getScaledTouchSlop()) dragging = true;
                if (dragging && attached) {
                    view.setPressed(false);
                    position.y = Math.max(0, Math.min(maxY(), startY + Math.round(delta)));
                    windows.updateViewLayout(bubble, position);
                }
                return true;
            case MotionEvent.ACTION_UP:
                view.setPressed(false);
                if (dragging) {
                    AppSettings.of(this).edit().putFloat("bubble_y", (float) position.y / maxY()).apply();
                } else {
                    view.performClick();
                }
                return true;
            case MotionEvent.ACTION_CANCEL:
                view.setPressed(false);
                return true;
            default:
                return false;
        }
    }

    private int maxY() {
        if (Build.VERSION.SDK_INT >= 30) {
            android.view.WindowMetrics metrics = windows.getCurrentWindowMetrics();
            android.graphics.Insets insets = metrics.getWindowInsets().getInsetsIgnoringVisibility(
                    WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            return Math.max(1, metrics.getBounds().height() - insets.top - insets.bottom - dp(48));
        }
        Point size = new Point();
        windows.getDefaultDisplay().getSize(size);
        return Math.max(1, size.y - dp(48));
    }

    private void tap() {
        if (recorder != null) {
            if (recording) {
                recording = false;
                MicService.stop(recorder);
                render();
            }
            return;
        }
        File model = ModelFile.ready(this);
        if (model == null || checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            openMain();
            return;
        }
        target = focusedEditor();
        if (target == null) {
            hide();
            return;
        }
        Writer.Dictation dictation = new Writer.Dictation(this, model, rms -> {
            if (ring != null && recording) {
                ring.level = rms;
                ring.invalidate();
            }
        }, error -> {
            if (recorder != null) MicService.release(recorder);
        }, this::finish);
        recorder = new Recorder(Recorder.MAX_SECONDS, dictation);
        recording = true;
        ring.level = 0;
        render();
        MicService.start(this, recorder, new MicService.Listener() {
            @Override public void captured() {
                recording = false;
                render();
            }

            @Override public void unavailable(int message) {
                recording = false;
                recorder = null;
                forgetTarget();
                render();
                toast(getString(message));
                if (message == R.string.background_mic) openMain();
            }
        });
    }

    private void finish(String heard, String error) {
        String text = heard.isEmpty() && error == null ? builderText() : heard;
        recorder = null;
        recording = false;
        if (!connected) {
            if (error == null && !text.isEmpty()) pasteFallback(text);
            return;
        }
        if (error != null) {
            toast(getString(R.string.write_failed_detail, error));
        } else if (text.isEmpty()) {
            toast(getString(R.string.no_speech));
        } else {
            AccessibilityNodeInfo field = focusedEditor();
            try {
                if (field == null || !field.equals(target) || !insert(field, text)) pasteFallback(text);
            } finally {
                if (field != null) field.recycle();
            }
        }
        forgetTarget();
        render();
        updateFocus();
    }

    /** The pretend phone of our builder hears nothing: in the test copy a file says what was "heard". */
    private String builderText() {
        File file = new File(getExternalFilesDir(null), "say.txt");
        if (!getPackageName().endsWith(".test") || !file.exists()) return "";
        try {
            return new String(java.nio.file.Files.readAllBytes(file.toPath()), java.nio.charset.StandardCharsets.UTF_8).trim();
        } catch (java.io.IOException e) {
            return "";
        }
    }

    private boolean insert(AccessibilityNodeInfo field, String dictated) {
        if (!field.refresh() || !field.isFocused() || !field.isEditable() || password(field)) return false;
        CharSequence current = field.getText();
        boolean empty = field.isShowingHintText() || current == null || current.length() == 0;
        String original = empty ? "" : current.toString();
        int start = empty ? 0 : field.getTextSelectionStart();
        int end = empty ? 0 : field.getTextSelectionEnd();
        if (start < 0 || end < 0 || start > original.length() || end > original.length()) return false;
        int left = Math.min(start, end);
        int right = Math.max(start, end);
        int previous = left == 0 ? ' ' : original.codePointBefore(left);
        String insertion = Character.isWhitespace(previous) || Character.isSpaceChar(previous)
                ? dictated : " " + dictated;
        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,
                original.substring(0, left) + insertion + original.substring(right));
        if (!field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)) return false;
        int cursor = left + insertion.length();
        Bundle selection = new Bundle();
        selection.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, cursor);
        selection.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, cursor);
        field.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, selection);
        return true; // The text is there even when an app doesn't let us move its cursor.
    }

    private void forgetTarget() {
        if (target != null) target.recycle();
        target = null;
    }

    private void pasteFallback(String text) {
        getSystemService(ClipboardManager.class).setPrimaryClip(
                ClipData.newPlainText(getString(R.string.app_name), text));
        toast(getString(R.string.paste_fallback));
    }

    private void toast(String text) {
        Toast.makeText(this, text, Toast.LENGTH_LONG).show();
    }

    private void openMain() {
        startActivity(new Intent(this, MainActivity.class).addFlags(
                Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP));
    }

    private int dp(int size) {
        return Math.round(size * getResources().getDisplayMetrics().density);
    }

    private final class LevelRing extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private float level;

        LevelRing() {
            super(BubbleService.this);
            setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        }

        @Override protected void onDraw(Canvas canvas) {
            float center = getWidth() / 2f;
            paint.setColor(Color.WHITE);
            paint.setStyle(Paint.Style.FILL);
            canvas.drawRoundRect(center - dp(6), center - dp(6), center + dp(6), center + dp(6),
                    dp(2), dp(2), paint);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(dp(2));
            float radius = center - dp(4);
            paint.setAlpha(80);
            canvas.drawCircle(center, center, radius, paint);
            paint.setAlpha(255);
            canvas.drawArc(center - radius, center - radius, center + radius, center + radius,
                    -90, 32 + 328 * Math.min(1, level * 12), false, paint);
        }
    }
}
