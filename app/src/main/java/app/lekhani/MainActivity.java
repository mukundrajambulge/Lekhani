package app.lekhani;

import android.Manifest;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.NotificationManager;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.accessibility.AccessibilityManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;
import android.window.OnBackInvokedDispatcher;

import org.json.JSONException;

import java.io.File;
import java.io.IOException;
import java.text.DateFormat;
import java.util.Date;

public final class MainActivity extends Activity {
    private static final int PICK_MODEL = 1;
    private static final int MIC_PERMISSION = 2;
    private static final int NOTIFICATION_PERMISSION = 3;
    private static final int TEST_SAMPLES = Recorder.RATE * 10;

    private enum Page { MODEL, HOME, SPEED, PERMISSIONS, DISCLOSURE }

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable modelChanged = this::updateModelPage;
    private final Runnable checkForModel = new Runnable() {
        @Override public void run() {
            updateModelPage();
            if (page == Page.MODEL) main.postDelayed(this, 2000);
        }
    };
    private final DateFormat date = DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT);
    private Page page = Page.MODEL;
    private Paper paper;
    private History history;
    private LinearLayout body;
    private LinearLayout historyRows;
    private EditText editor;
    private Button speak;
    private Button speedRecord;
    private Button modelPicker;
    private ProgressBar progress;
    private TextView modelStatus;
    private TextView status;
    private TextView accessStatus;
    private Switch accessSwitch;
    private WaveView wave;
    private Recorder recorder;
    private boolean capturing;
    private boolean speedCapturing;
    private boolean busy;
    private boolean builderMode;
    private boolean builderPending;
    private int builderRun;
    private Intent queuedBuilder;
    private Page recordAfterPermission;
    private String draft = "";
    private String homeMessage = "";
    private String speedMessage = "";
    private Writer.Benchmark benchmark;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        paper = new Paper(this);
        history = new History(this);
        if (keepHistory()) {
            try {
                history.load();
            } catch (IOException | JSONException e) {
                toast(R.string.history_failed);
            }
        }
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::goBack);
        }
        boolean modelReady = ModelFile.ready(this) != null;
        page = modelReady ? Page.HOME : Page.MODEL;
        if (saved != null) {
            draft = saved.getString("draft", "");
            builderMode = saved.getBoolean("builderMode") && isBuilder();
            if (modelReady || builderMode) page = Page.valueOf(saved.getString("page", Page.HOME.name()));
            String afterPermission = saved.getString("recordAfterPermission");
            if (afterPermission != null) recordAfterPermission = Page.valueOf(afterPermission);
        }
        if (saved == null || saved.getBoolean("builderPending")) {
            if (startBuilderTest(getIntent())) return;
        }
        render();
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (!startBuilderTest(intent)) {
            builderMode = false;
            openPage(ModelFile.ready(this) == null ? Page.MODEL : Page.HOME);
        }
    }

    @Override protected void onStart() {
        super.onStart();
        ModelFile.changed = modelChanged;
    }

    @Override protected void onResume() {
        super.onResume();
        if (!builderMode && !busy && ModelFile.ready(this) == null && page != Page.MODEL) {
            openPage(Page.MODEL);
        } else {
            updateModelPage();
        }
        updatePermissions();
        if (page == Page.MODEL) scheduleModelCheck();
    }

    @Override protected void onStop() {
        if (ModelFile.changed == modelChanged) ModelFile.changed = null;
        main.removeCallbacks(checkForModel);
        if (recorder != null) recorder.stop();
        super.onStop();
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        state.putString("draft", draft);
        state.putString("page", page.name());
        state.putBoolean("builderMode", builderMode);
        state.putBoolean("builderPending", builderPending);
        if (recordAfterPermission != null) state.putString("recordAfterPermission", recordAfterPermission.name());
    }

    @Override public void onBackPressed() {
        goBack();
    }

    private void goBack() {
        switch (page) {
            case DISCLOSURE -> openPage(Page.PERMISSIONS);
            case PERMISSIONS -> openPage(Page.HOME);
            case SPEED -> {
                if (recorder != null && speedCapturing) recorder.stop();
                openPage(Page.HOME);
            }
            default -> finish();
        }
    }

    private void openPage(Page destination) {
        page = destination;
        render();
        if (page == Page.MODEL) scheduleModelCheck();
    }

    private void scheduleModelCheck() {
        main.removeCallbacks(checkForModel);
        main.postDelayed(checkForModel, 2000);
    }

    private void render() {
        editor = null;
        historyRows = null;
        speak = null;
        speedRecord = null;
        modelPicker = null;
        progress = null;
        modelStatus = null;
        accessSwitch = null;
        accessStatus = null;
        status = null;
        wave = null;
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(paper.color(R.color.page));
        body = paper.column();
        body.setPaddingRelative(paper.dp(20), paper.dp(24), paper.dp(20), paper.dp(24));
        body.setFocusableInTouchMode(true);
        scroll.addView(body, new ScrollView.LayoutParams(-1, -2));
        setContentView(scroll);
        applyInsets(scroll);
        switch (page) {
            case MODEL -> modelPage();
            case HOME -> homePage();
            case SPEED -> speedPage();
            case PERMISSIONS -> permissionsPage();
            case DISCLOSURE -> disclosurePage();
        }
        body.requestFocus();
    }

    private void applyInsets(View root) {
        Window window = getWindow();
        boolean light = getResources().getBoolean(R.bool.light_bars);
        if (Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false);
            WindowInsetsController controller = window.getInsetsController();
            int flags = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                    | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
            if (controller != null) controller.setSystemBarsAppearance(light ? flags : 0, flags);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets edges = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(edges.left, edges.top, edges.right, edges.bottom);
                return WindowInsets.CONSUMED;
            });
        } else {
            int appearance = View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION;
            if (light) appearance |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
            window.getDecorView().setSystemUiVisibility(appearance);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                        insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
                return insets.consumeSystemWindowInsets();
            });
        }
        window.setStatusBarColor(Color.TRANSPARENT);
        window.setNavigationBarColor(Color.TRANSPARENT);
        root.requestApplyInsets();
    }

    private void modelPage() {
        paper.add(body, paper.heading(R.string.app_name), 0);
        paper.add(body, paper.text(getString(R.string.model_note, getPackageName()), 18, R.color.quiet), 16);
        modelPicker = paper.button(R.string.choose_file, view -> chooseModel());
        paper.buttonColor(modelPicker, R.color.green, 0, false);
        paper.add(body, modelPicker, 24);
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        progress.setProgressTintList(ColorStateList.valueOf(paper.color(R.color.green_text)));
        paper.add(body, progress, 16);
        modelStatus = paper.text("", 16, R.color.quiet);
        paper.add(body, modelStatus, 8);
        updateCopyStatus();
    }

    private void chooseModel() {
        Intent picker = new Intent(Intent.ACTION_OPEN_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE)
                .setType("*/*");
        try {
            startActivityForResult(picker, PICK_MODEL);
        } catch (android.content.ActivityNotFoundException e) {
            toast(R.string.picker_failed);
        }
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == PICK_MODEL && result == RESULT_OK && data != null && data.getData() != null) {
            ModelFile.startCopy(this, data.getData());
        }
    }

    private void updateModelPage() {
        if (page != Page.MODEL) return;
        if (!ModelFile.copying && ModelFile.ready(this) != null) {
            openPage(Page.HOME);
        } else {
            updateCopyStatus();
        }
    }

    private void updateCopyStatus() {
        if (modelPicker == null) return;
        modelPicker.setEnabled(!ModelFile.copying);
        progress.setVisibility(ModelFile.copying ? View.VISIBLE : View.GONE);
        progress.setProgress(ModelFile.progress);
        String message = ModelFile.copying ? getString(R.string.copy_progress, ModelFile.progress)
                : ModelFile.error == 0 ? "" : getString(ModelFile.error);
        progress.setContentDescription(message);
        modelStatus.setText(message);
        modelStatus.setVisibility(message.isEmpty() ? View.GONE : View.VISIBLE);
    }

    private void homePage() {
        paper.add(body, paper.heading(R.string.app_name), 0);
        speak = paper.button(R.string.speak, view -> tapSpeak());
        speak.setTextSize(22);
        paper.add(body, speak, 16);
        wave = new WaveView(paper);
        LinearLayout.LayoutParams waveSize = new LinearLayout.LayoutParams(-1, paper.dp(32));
        waveSize.topMargin = paper.dp(8);
        body.addView(wave, waveSize);
        status = paper.text("", 16, R.color.quiet);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        paper.add(body, status, 8);

        editor = new EditText(this);
        paper.type(editor, 20, R.color.ink);
        editor.setHint(R.string.result);
        editor.setHintTextColor(paper.color(R.color.quiet));
        editor.setContentDescription(getString(R.string.result));
        editor.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE
                | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        editor.setGravity(Gravity.TOP | Gravity.START);
        editor.setMinLines(4);
        editor.setMaxLines(8);
        editor.setVerticalScrollBarEnabled(true);
        editor.setPadding(paper.dp(16), paper.dp(8), paper.dp(16), paper.dp(8));
        editor.setBackground(paper.touch(R.color.surface, true, false));
        editor.setHighlightColor(paper.color(R.color.soft_green));
        editor.setText(draft);
        editor.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) {
                draft = s.toString();
            }
            @Override public void afterTextChanged(Editable editable) {}
        });
        paper.add(body, editor, 16);
        View copy = paper.button(R.string.copy, view -> copy(draft));
        View share = paper.button(R.string.share, view -> share());
        View clear = paper.button(R.string.clear, view -> {
            draft = "";
            editor.setText("");
            homeMessage = "";
            updateHome();
        });
        paper.row(body, 8, 8, copy, share, clear);

        languageButtons();
        otherAppsRow();
        Button speed = paper.button(R.string.speed_test, view -> openPage(Page.SPEED));
        paper.buttonColor(speed, R.color.page, R.color.quiet, false);
        paper.add(body, speed, 8);
        paper.add(body, paper.heading(R.string.history), 24);
        Switch keep = new Switch(this);
        paper.type(keep, 18, R.color.ink);
        keep.setText(R.string.keep_texts);
        keep.setContentDescription(getString(R.string.keep_texts));
        keep.setMinimumHeight(paper.dp(48));
        keep.setPaddingRelative(paper.dp(8), 0, paper.dp(8), 0);
        keep.setBackground(paper.touch(R.color.page, false, false));
        keep.setChecked(keepHistory());
        keep.setOnCheckedChangeListener((button, checked) -> {
            if (!checked && !clearHistory()) {
                keep.setChecked(true);
                return;
            }
            AppSettings.of(this).edit().putBoolean("keep_history", checked).apply();
            renderHistory();
        });
        paper.add(body, keep, 8);
        historyRows = paper.column();
        paper.add(body, historyRows, 0);
        renderHistory();
        updateHome();
        updatePermissions();
    }

    private void languageButtons() {
        int[] labels = {R.string.marathi, R.string.hindi, R.string.english};
        Button[] buttons = new Button[labels.length];
        for (int i = 0; i < buttons.length; i++) {
            String code = AppSettings.LANGUAGES[i];
            buttons[i] = paper.button(labels[i], view -> {
                AppSettings.of(this).edit().putString("language", code).apply();
                selectLanguage(buttons);
            });
        }
        if (getResources().getConfiguration().fontScale > 1.3f) {
            LinearLayout group = paper.column();
            for (Button button : buttons) paper.add(group, button, 0);
            paper.add(body, group, 16);
        } else {
            paper.row(body, 16, 0, buttons);
        }
        selectLanguage(buttons);
    }

    private void selectLanguage(Button[] buttons) {
        String current = AppSettings.language(this);
        for (int i = 0; i < buttons.length; i++) {
            boolean selected = AppSettings.LANGUAGES[i].equals(current);
            buttons[i].setSelected(selected);
            paper.buttonColor(buttons[i], selected ? R.color.soft_green : R.color.surface,
                    selected ? R.color.green_text : R.color.ink, true);
        }
    }

    private void otherAppsRow() {
        LinearLayout row = paper.column();
        row.setPaddingRelative(paper.dp(12), paper.dp(4), paper.dp(12), paper.dp(8));
        row.setBackground(paper.touch(R.color.surface, true, false));
        row.setOnClickListener(view -> openPage(Page.PERMISSIONS));
        row.setFocusable(true);
        accessSwitch = new Switch(this);
        paper.type(accessSwitch, 18, R.color.ink);
        accessSwitch.setText(R.string.other_apps);
        accessSwitch.setMinHeight(paper.dp(48));
        accessSwitch.setClickable(false);
        accessSwitch.setFocusable(false);
        accessSwitch.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        paper.add(row, accessSwitch, 0);
        accessStatus = paper.text("", 15, R.color.quiet);
        accessStatus.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        paper.add(row, accessStatus, 0);
        paper.add(body, row, 16);
    }

    private void permissionsPage() {
        paper.add(body, paper.heading(R.string.other_apps), 0);
        accessStatus = paper.text("", 17, R.color.quiet);
        paper.add(body, accessStatus, 8);
        paper.add(body, paper.button(R.string.mic_permission, view -> {
            if (hasMic()) openAppSettings();
            else requestPermission(Manifest.permission.RECORD_AUDIO, MIC_PERMISSION);
        }), 24);
        paper.add(body, paper.button(R.string.notification_permission, view -> {
            if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                    != PackageManager.PERMISSION_GRANTED) {
                requestPermission(Manifest.permission.POST_NOTIFICATIONS, NOTIFICATION_PERMISSION);
            } else {
                launchSettings(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                        .putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName()));
            }
        }), 8);
        paper.add(body, paper.button(R.string.accessibility_settings,
                view -> openPage(Page.DISCLOSURE)), 8);
        paper.add(body, paper.button(R.string.back, view -> openPage(Page.HOME)), 24);
        updatePermissions();
    }

    private void disclosurePage() {
        paper.add(body, paper.heading(R.string.other_apps), 0);
        paper.add(body, paper.text(getString(R.string.accessibility_intro), 18, R.color.ink), 16);
        Button proceed = paper.button(R.string.continue_button, view -> {
            openPage(Page.PERMISSIONS);
            launchSettings(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
        });
        paper.buttonColor(proceed, R.color.green, 0, false);
        paper.add(body, proceed, 24);
        paper.add(body, paper.button(R.string.not_now, view -> openPage(Page.PERMISSIONS)), 8);
    }

    private void updatePermissions() {
        if (accessStatus == null) return;
        boolean microphone = hasMic();
        boolean accessibility = hasAccessibility();
        boolean notifications = getSystemService(NotificationManager.class).areNotificationsEnabled();
        String summary = getString(R.string.other_apps_status,
                allowed(microphone), allowed(notifications), allowed(accessibility));
        accessStatus.setText(summary);
        if (accessSwitch != null) {
            accessSwitch.setChecked(microphone && accessibility);
            ((View) accessSwitch.getParent()).setContentDescription(
                    getString(R.string.other_apps) + ". " + summary);
        }
    }

    private String allowed(boolean granted) {
        return getString(granted ? R.string.allowed : R.string.off);
    }

    private boolean hasAccessibility() {
        ComponentName name = new ComponentName(this, BubbleService.class);
        AccessibilityManager manager = getSystemService(AccessibilityManager.class);
        for (AccessibilityServiceInfo item : manager.getEnabledAccessibilityServiceList(
                AccessibilityServiceInfo.FEEDBACK_ALL_MASK)) {
            ServiceInfo service = item.getResolveInfo().serviceInfo;
            if (name.equals(new ComponentName(service.packageName, service.name))) return true;
        }
        return false;
    }

    private boolean hasMic() {
        return checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
    }

    private void requestPermission(String permission, int request) {
        boolean asked = AppSettings.of(this).getBoolean(permission, false);
        if (asked && !shouldShowRequestPermissionRationale(permission)) {
            if (request == MIC_PERMISSION) recordAfterPermission = null;
            openAppSettings();
        } else {
            requestPermissions(new String[]{permission}, request);
        }
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(request, permissions, grants);
        if ((request == MIC_PERMISSION || request == NOTIFICATION_PERMISSION) && grants.length > 0) {
            AppSettings.of(this).edit().putBoolean(permissions[0], true).apply();
        }
        updatePermissions();
        if (request == MIC_PERMISSION) {
            Page resume = recordAfterPermission;
            recordAfterPermission = null;
            if (grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED && resume == page) {
                if (page == Page.HOME) tapSpeak();
                if (page == Page.SPEED) recordSpeedTest();
            }
        }
    }

    private void openAppSettings() {
        launchSettings(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.fromParts("package", getPackageName(), null)));
    }

    private void launchSettings(Intent intent) {
        try {
            startActivity(intent);
        } catch (android.content.ActivityNotFoundException e) {
            toast(R.string.settings_unavailable);
        }
    }

    private void tapSpeak() {
        if (capturing && recorder != null) {
            capturing = false;
            recorder.stop();
            homeMessage = getString(R.string.writing);
            updateHome();
            return;
        }
        if (busy) return;
        File model = modelForRecording();
        if (model == null) return;
        Writer.Dictation dictation = new Writer.Dictation(this, model, this::level,
                error -> {
                    recorder = null;
                    capturing = false;
                    homeMessage = error == 0 ? getString(R.string.writing) : "";
                    updateHome();
                }, this::dictated);
        Recorder next = new Recorder(Recorder.MAX_SECONDS, dictation);
        if (!next.start()) {
            toast(R.string.mic_busy);
            return;
        }
        recorder = next;
        busy = true;
        capturing = true;
        homeMessage = "";
        if (wave != null) wave.reset();
        updateHome();
    }

    private File modelForRecording() {
        File model = ModelFile.ready(this);
        if (model == null) {
            openPage(Page.MODEL);
            return null;
        }
        if (!hasMic()) {
            recordAfterPermission = page;
            requestPermission(Manifest.permission.RECORD_AUDIO, MIC_PERMISSION);
            return null;
        }
        return model;
    }

    private void dictated(String text, String error) {
        busy = false;
        if (isDestroyed()) return;
        if (error != null) {
            homeMessage = error;
        } else if (text.isEmpty()) {
            homeMessage = getString(R.string.no_speech);
        } else {
            setDraft(text);
            homeMessage = "";
            if (keepHistory()) {
                try {
                    history.add(text);
                    renderHistory();
                } catch (IOException | JSONException e) {
                    toast(R.string.history_failed);
                }
            }
        }
        updateHome();
        if (speedRecord != null) speedRecord.setEnabled(true);
        startQueuedBuilder();
    }

    private void updateHome() {
        if (speak == null) return;
        boolean listeningHere = capturing && page == Page.HOME && recorder != null && !speedCapturing;
        paper.label(speak, listeningHere ? R.string.stop : R.string.speak);
        paper.buttonColor(speak, listeningHere ? R.color.red : R.color.green, 0, false);
        speak.setEnabled(listeningHere || !busy);
        wave.setVisibility(listeningHere ? View.VISIBLE : View.GONE);
        showStatus(homeMessage);
    }

    private void level(float rms) {
        if (wave != null && capturing && (page == Page.SPEED) == speedCapturing) wave.update(rms);
    }

    private void setDraft(String text) {
        draft = text;
        if (editor != null) editor.setText(text);
    }

    private void copy(String text) {
        if (text.isEmpty()) return;
        getSystemService(ClipboardManager.class).setPrimaryClip(
                ClipData.newPlainText(getString(R.string.app_name), text));
        if (Build.VERSION.SDK_INT < 33) toast(R.string.copied);
    }

    private void share() {
        if (draft.isEmpty()) return;
        Intent send = new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, draft);
        startActivity(Intent.createChooser(send, getString(R.string.share)));
    }

    private boolean keepHistory() {
        return AppSettings.of(this).getBoolean("keep_history", true);
    }

    private boolean clearHistory() {
        try {
            history.clear();
            return true;
        } catch (IOException | JSONException e) {
            toast(R.string.history_failed);
            return false;
        }
    }

    private void renderHistory() {
        if (historyRows == null) return;
        historyRows.removeAllViews();
        if (!keepHistory()) return;
        for (History.Entry item : history.entries()) {
            String label = getString(R.string.history_item, date.format(new Date(item.time())), item.text());
            TextView row = paper.text(label, 16, R.color.ink);
            row.setPadding(paper.dp(12), paper.dp(8), paper.dp(12), paper.dp(8));
            row.setMinimumHeight(paper.dp(48));
            row.setContentDescription(label);
            row.setBackground(paper.touch(R.color.surface, false, false));
            row.setFocusable(true);
            row.setOnClickListener(view -> copy(item.text()));
            row.setOnLongClickListener(view -> {
                new AlertDialog.Builder(this)
                        .setMessage(R.string.delete_text)
                        .setNegativeButton(R.string.cancel, null)
                        .setPositiveButton(R.string.delete, (dialog, which) -> {
                            try {
                                history.delete(item);
                                renderHistory();
                            } catch (IOException | JSONException e) {
                                toast(R.string.history_failed);
                            }
                        }).show();
                return true;
            });
            paper.add(historyRows, row, 8);
        }
    }

    private void speedPage() {
        paper.add(body, paper.heading(R.string.speed_test), 0);
        speedRecord = paper.button(R.string.record_test, view -> recordSpeedTest());
        paper.buttonColor(speedRecord, R.color.green, 0, false);
        speedRecord.setEnabled(!busy);
        paper.add(body, speedRecord, 16);
        if (speedCapturing) {
            wave = new WaveView(paper);
            LinearLayout.LayoutParams waveSize = new LinearLayout.LayoutParams(-1, paper.dp(32));
            waveSize.topMargin = paper.dp(8);
            body.addView(wave, waveSize);
        }
        status = paper.text("", 16, R.color.quiet);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        paper.add(body, status, 8);
        showStatus(speedMessage);
        if (benchmark != null) {
            SpeedResult result = new SpeedResult(paper, benchmark);
            result.render(body);
            Button fastest = paper.button(R.string.use_fastest, view -> {
                int threads = result.fastest();
                AppSettings.of(this).edit().putInt("threads", threads).apply();
                toast(getString(R.string.threads_saved, threads));
            });
            Button copy = paper.button(R.string.copy_result, view -> copy(result.report()));
            paper.row(body, 16, 8, fastest, copy);
        }
        paper.add(body, paper.button(R.string.back, view -> goBack()), 16);
    }

    private void recordSpeedTest() {
        if (busy) return;
        File model = modelForRecording();
        if (model == null) return;
        float[] audio = new float[TEST_SAMPLES];
        Recorder next = new Recorder(10, new Recorder.Listener() {
            private int used;

            @Override public void samples(float[] samples, int count, float rms) {
                System.arraycopy(samples, 0, audio, used, count);
                used += count;
                runOnUiThread(() -> level(rms));
            }

            @Override public void ended(int error) {
                int count = used;
                runOnUiThread(() -> {
                    recorder = null;
                    capturing = false;
                    speedCapturing = false;
                    if (page == Page.SPEED && wave != null) wave.setVisibility(View.GONE);
                    if (error != 0 || count != audio.length) {
                        finishSpeed(null, error == 0 ? "" : getString(error));
                        return;
                    }
                    speedMessage = getString(R.string.testing);
                    if (page == Page.SPEED) showStatus(speedMessage);
                    Writer.benchmark(MainActivity.this, model, audio, MainActivity.this::finishSpeed);
                });
            }
        });
        if (!next.start()) {
            toast(R.string.mic_busy);
            return;
        }
        recorder = next;
        busy = true;
        capturing = true;
        speedCapturing = true;
        benchmark = null;
        speedMessage = getString(R.string.test_listening);
        render();
    }

    private void finishSpeed(Writer.Benchmark result, String error) {
        busy = false;
        if (isDestroyed()) return;
        benchmark = result;
        speedMessage = error == null ? "" : error;
        if (page == Page.SPEED) render();
        else updateHome();
        startQueuedBuilder();
    }

    private boolean isBuilder() {
        return getPackageName().endsWith(".test");
    }

    private boolean startBuilderTest(Intent intent) {
        if (!isBuilder() || intent == null || !(intent.hasExtra("test_model")
                || intent.hasExtra("test_wav") || intent.hasExtra("test_lang"))) return false;
        if (busy && !builderPending) {
            queuedBuilder = intent;
            if (recorder != null) recorder.stop();
            return true;
        }
        builderMode = true;
        builderPending = true;
        busy = true;
        homeMessage = getString(R.string.writing);
        openPage(Page.HOME);
        int run = ++builderRun;
        Writer.builderTest(this, intent.getStringExtra("test_model"), intent.getStringExtra("test_wav"),
                intent.getStringExtra("test_lang"), (text, error) -> {
                    if (isDestroyed() || run != builderRun) return;
                    builderPending = false;
                    busy = false;
                    setDraft(text);
                    homeMessage = error == null ? "" : getString(R.string.write_failed_detail, error);
                    updateHome();
                    if (speedRecord != null) speedRecord.setEnabled(true);
                });
        return true;
    }

    private void startQueuedBuilder() {
        if (queuedBuilder == null) return;
        Intent intent = queuedBuilder;
        queuedBuilder = null;
        startBuilderTest(intent);
    }

    private void showStatus(String message) {
        status.setText(message);
        status.setVisibility(message.isEmpty() ? View.GONE : View.VISIBLE);
    }

    private void toast(int message) {
        toast(getString(message));
    }

    private void toast(String message) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show();
    }
}
