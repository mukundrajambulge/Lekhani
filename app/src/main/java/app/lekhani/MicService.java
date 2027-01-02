package app.lekhani;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.graphics.drawable.Icon;
import android.os.Build;
import android.os.IBinder;

public final class MicService extends Service {
    private static final String STOP = "app.lekhani.STOP_MICROPHONE";
    private static final String CHANNEL = "microphone";
    private static final int NOTIFICATION = 1;

    interface Listener {
        void captured();
        void unavailable(int message);
    }

    // Service lifecycle and the accessibility overlay both use the main looper.
    private record Request(Recorder recorder, Listener listener) {}
    private static Request pending;
    private static MicService running;

    private Request active;

    static void start(Context context, Recorder recorder, Listener listener) {
        if (pending != null || (running != null && running.active != null)) {
            listener.unavailable(R.string.mic_busy);
            return;
        }
        pending = new Request(recorder, listener);
        try {
            context.startForegroundService(new Intent(context, MicService.class));
        } catch (IllegalStateException | SecurityException e) {
            // ForegroundServiceStartNotAllowedException is an IllegalStateException.
            pending = null;
            listener.unavailable(R.string.background_mic);
        }
    }

    static void stop(Recorder recorder) {
        if (pending != null && pending.recorder() == recorder) recorder.stop();
        if (running != null && running.active != null && running.active.recorder() == recorder) {
            recorder.stop();
        }
    }

    static void release(Recorder recorder) {
        if (running != null && running.active != null && running.active.recorder() == recorder) {
            MicService service = running;
            Request finished = service.active;
            service.active = null;
            service.stopForeground(STOP_FOREGROUND_REMOVE);
            service.stopSelf();
            finished.listener().captured();
        }
    }

    @Override public void onCreate() {
        super.onCreate();
        running = this;
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && STOP.equals(intent.getAction())) {
            if (active != null) active.recorder().stop();
            else if (pending == null) stopSelf(startId);
            return START_NOT_STICKY;
        }
        Request request = pending;
        pending = null;
        if (request == null) {
            if (active == null) stopSelf(startId);
            return START_NOT_STICKY;
        }

        int failure = 0;
        try {
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                failure = R.string.background_mic;
            } else {
                startForeground(NOTIFICATION, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
                active = request;
                if (!request.recorder().start()) failure = R.string.mic_busy;
            }
        } catch (IllegalStateException | SecurityException e) {
            failure = R.string.background_mic;
        }
        if (failure != 0) {
            active = null;
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf(startId);
            request.listener().unavailable(failure);
        }
        return START_NOT_STICKY;
    }

    private Notification notification() {
        NotificationChannel channel = new NotificationChannel(CHANNEL, getString(R.string.mic_channel),
                NotificationManager.IMPORTANCE_LOW);
        channel.setShowBadge(false);
        getSystemService(NotificationManager.class).createNotificationChannel(channel);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        PendingIntent stop = PendingIntent.getService(this, 0,
                new Intent(this, MicService.class).setAction(STOP), flags);
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), flags);
        Notification.Builder builder = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_mic)
                .setContentTitle(getString(R.string.listening))
                .setContentIntent(open)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setCategory(Notification.CATEGORY_SERVICE)
                .addAction(new Notification.Action.Builder(Icon.createWithResource(this, R.drawable.ic_mic),
                        getString(R.string.stop), stop).build());
        if (Build.VERSION.SDK_INT >= 31) {
            builder.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        }
        return builder.build();
    }

    @Override public void onDestroy() {
        if (active != null) {
            active.recorder().stop();
            active.listener().captured();
            active = null;
        }
        if (running == this) running = null;
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) {
        return null;
    }
}
