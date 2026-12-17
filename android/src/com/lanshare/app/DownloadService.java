package com.lanshare.app;

import android.app.Notification;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.MediaScannerConnection;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;

/**
 * Downloads from another LanShare device with wget while the user does something else.
 *
 * A foreground service (so the transfer survives the screen turning off), running client.py in its machine
 * mode: it reads the job from a small file, prints one JSON line per step, and cancels when its input closes.
 */
public class DownloadService extends Service {
    static final String ACTION_CANCEL = "com.lanshare.app.action.CANCEL_DOWNLOAD";
    static final String EXTRA_CONFIG = "config";

    private static final long NOTIFY_EVERY_MILLIS = 700;
    private static final long CANCEL_GRACE_MILLIS = 10000;

    /**
     * True from the helper's last word until this service is gone. A start request in that moment would be taken
     * by the dying instance and ignored, so the bridge waits for this to clear first.
     */
    static volatile boolean ending;

    private final Locks locks = new Locks();
    private final Handler main = new Handler(Looper.getMainLooper());
    private PyEnv env;
    private Proc proc;
    private volatile File config;
    private boolean started;
    private boolean cancelling;
    private boolean finished;          // the final event (done or error) has been seen
    private volatile JSONObject last;  // the final event
    private long lastNotified;

    private final Runnable hardStop = new Runnable() {
        @Override
        public void run() {
            Proc p;
            synchronized (DownloadService.this) {
                p = proc;
            }
            if (p != null) {
                p.destroy();
            }
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        ending = false;
        env = new PyEnv(this);
        Notif.channels(this);
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (ACTION_CANCEL.equals(intent.getAction())) {
            cancel();
            return START_NOT_STICKY;
        }
        try {
            enterForeground(notification("Starting…", -1, true));
        } catch (RuntimeException e) {
            failEarly("Android would not let LanShare keep downloading in the background: " + e.getMessage());
            return START_NOT_STICKY;
        }
        synchronized (this) {
            if (started) {
                return START_NOT_STICKY;
            }
            started = true;
        }
        String path = intent.getStringExtra(EXTRA_CONFIG);
        if (path == null) {
            failEarly("The download could not start (no job was given).");
            return START_NOT_STICKY;
        }
        config = new File(path);
        locks.acquire(this, "download");
        launch(config);
        return START_NOT_STICKY;
    }

    private void launch(final File job) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    env.prepare();
                    Proc p = Proc.start(env.command("client.py", "--job", job.getPath()), env.home(), env, listener);
                    boolean cancelNow;
                    synchronized (DownloadService.this) {
                        proc = p;
                        cancelNow = cancelling;
                    }
                    if (cancelNow) {
                        p.closeInput();
                    }
                } catch (IOException e) {
                    failEarly("Could not start the download helper: " + e.getMessage());
                } catch (RuntimeException e) {
                    failEarly("Could not start the download helper: " + e);
                }
            }
        }, "download-start").start();
    }

    private final Proc.Listener listener = new Proc.Listener() {
        @Override
        public void onLine(String line) {
            deleteConfig();                           // it held the PIN, and the helper has read it by now
            JSONObject event;
            try {
                event = new JSONObject(line);
            } catch (JSONException notJson) {
                return;
            }
            String kind = event.optString("event");
            if ("progress".equals(kind)) {
                Hub.downloadEvent(event);
                progressNotification(event);
            } else if ("done".equals(kind) || "error".equals(kind)) {
                finish(event);
            }
        }

        @Override
        public void onExit(int code, String errors) {
            deleteConfig();
            boolean wasCancelled;
            synchronized (DownloadService.this) {
                proc = null;
                wasCancelled = cancelling;
            }
            if (last == null) {                       // it ended without a final word
                try {
                    JSONObject event = new JSONObject();
                    if (wasCancelled) {
                        event.put("event", "done").put("cancelled", true).put("saved", 0).put("skipped", 0)
                                .put("failed_count", 0).put("failed", new JSONArray()).put("count", 0).put("dest", "");
                    } else {
                        event.put("event", "error").put("message",
                                errors.length() > 0 ? errors : "The download stopped unexpectedly: " + Proc.describe(code) + ".");
                    }
                    finish(event);
                } catch (JSONException impossible) {
                    // constant keys cannot fail
                }
            }
            main.removeCallbacks(hardStop);
            stopForeground(true);
            if (last != null && !Hub.visible()) {
                Notif.notify(DownloadService.this, Notif.ID_RESULT, resultNotification(last));
            }
            ending = true;
            stopSelf();
        }
    };

    /** The helper's last word: tell the screen, and make the new files show up in Gallery and Files. */
    private void finish(JSONObject event) {
        synchronized (this) {
            if (finished) {
                return;
            }
            finished = true;
        }
        ending = true;
        JSONArray paths = event.optJSONArray("paths");
        if (paths != null && paths.length() > 0) {
            String[] files = new String[paths.length()];
            for (int i = 0; i < files.length; i++) {
                files[i] = paths.optString(i);
            }
            try {
                MediaScannerConnection.scanFile(getApplicationContext(), files, null, null);
            } catch (RuntimeException ignored) {
                // the files are saved either way
            }
        }
        event.remove("paths");                        // the screen does not need them
        last = event;
        Hub.downloadEvent(event);
    }

    private void cancel() {
        Proc p;
        boolean idle;
        boolean fresh;
        synchronized (this) {
            fresh = !started;                         // an instance made just for a late tap on a stale button
            idle = fresh || finished;
            if (!idle) {
                cancelling = true;
            }
            p = proc;
        }
        if (idle) {
            if (fresh) {
                stopSelf();
            }
            return;                                   // otherwise it is ending anyway
        }
        Notif.notify(this, Notif.ID_DOWNLOAD, notification("Cancelling…", -1, false));
        if (p != null) {
            p.closeInput();
        }
        main.postDelayed(hardStop, CANCEL_GRACE_MILLIS);
    }

    /** Something went wrong before the helper could run. */
    private void failEarly(String message) {
        try {
            finish(new JSONObject().put("event", "error").put("message", message));
        } catch (JSONException impossible) {
            // constant keys cannot fail
        }
        deleteConfig();
        stopForeground(true);
        stopSelf();
    }

    private void deleteConfig() {
        File file = config;
        if (file != null) {
            file.delete();
        }
    }

    // ---- notifications --------------------------------------------------------------------------------------------

    private void progressNotification(JSONObject event) {
        long now = System.currentTimeMillis();
        if (now - lastNotified < NOTIFY_EVERY_MILLIS) {
            return;
        }
        lastNotified = now;
        long total = event.optLong("total");
        long done = event.optLong("done");
        int percent = total > 0 ? (int) Math.min(100, done * 100 / total) : 0;
        String text = "File " + event.optInt("index") + " of " + event.optInt("count") + " · " + event.optString("name");
        synchronized (this) {
            if (cancelling) {
                return;
            }
        }
        Notif.notify(this, Notif.ID_DOWNLOAD, notification(text, percent, true));
    }

    private Notification notification(String text, int percent, boolean cancellable) {
        Notification.Builder builder = Notif.builder(this, Notif.CHANNEL_ACTIVE);
        builder.setContentTitle("LanShare is downloading");
        builder.setContentText(text);
        builder.setOngoing(true);
        builder.setProgress(100, Math.max(percent, 0), percent < 0);
        if (cancellable) {
            builder.addAction(Notif.action(this, "Cancel", DownloadService.class, ACTION_CANCEL));
        }
        return builder.build();
    }

    private Notification resultNotification(JSONObject event) {
        boolean error = "error".equals(event.optString("event"));
        boolean cancelled = event.optBoolean("cancelled");
        int problems = event.optInt("failed_count");
        String title = error ? "Download stopped" : cancelled ? "Download cancelled"
                : problems > 0 ? "Download finished with problems" : "Download finished";
        Notification.Builder builder = Notif.builder(this, Notif.CHANNEL_DONE);
        builder.setContentTitle(title);
        builder.setContentText(error ? event.optString("message") : summary(event));
        builder.setAutoCancel(true);
        return builder.build();
    }

    static String summary(JSONObject event) {
        int saved = event.optInt("saved");
        int skipped = event.optInt("skipped");
        int failed = event.optInt("failed_count");
        StringBuilder text = new StringBuilder();
        if (saved > 0) {
            text.append(saved).append(saved == 1 ? " file saved" : " files saved");
        }
        if (skipped > 0) {
            text.append(text.length() > 0 ? ", " : "").append(skipped).append(" already there");
        }
        if (failed > 0) {
            text.append(text.length() > 0 ? ", " : "").append(failed).append(" failed");
        }
        if (text.length() == 0) {
            return event.optBoolean("cancelled") ? "Nothing was saved." : "Nothing to download.";
        }
        return text.append('.').toString();
    }

    private void enterForeground(Notification notification) {
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(Notif.ID_DOWNLOAD, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(Notif.ID_DOWNLOAD, notification);
        }
    }

    @Override
    public void onDestroy() {
        Proc p;
        synchronized (this) {
            p = proc;
            started = false;
        }
        main.removeCallbacks(hardStop);
        if (p != null) {
            p.destroy();
        }
        deleteConfig();
        locks.release();
        stopForeground(true);
        Notif.cancel(this, Notif.ID_DOWNLOAD);        // nothing may be left behind saying we are still downloading
        ending = false;
        super.onDestroy();
    }
}
