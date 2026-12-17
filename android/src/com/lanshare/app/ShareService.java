package com.lanshare.app;

import android.app.Notification;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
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
 * Runs the Python file server while the user has sharing switched on.
 *
 * It is a foreground service (Android keeps those alive with the screen off and shows the notification with
 * its Stop button). The server itself is server.py in the machine mode: it reads its settings from a small file,
 * prints one JSON line per event, and ends when its input is closed.
 */
public class ShareService extends Service {
    static final String ACTION_STOP = "com.lanshare.app.action.STOP_SHARING";
    static final String EXTRA_CONFIG = "config";
    static final String EXTRA_COUNT = "count";
    static final String EXTRA_HAS_PIN = "hasPin";

    private static final long START_TIMEOUT_MILLIS = 30000;

    /**
     * True from the moment a service has been told to end until it is gone. A start request in that moment
     * would be taken by the dying instance and ignored, so the bridge waits for this to clear first.
     */
    static volatile boolean ending;

    private final Locks locks = new Locks();
    private final Handler main = new Handler(Looper.getMainLooper());
    private PyEnv env;
    private Proc proc;
    private volatile File config;
    private volatile int count;
    private volatile boolean hasPin;
    private boolean started;      // a start request was accepted
    private boolean stopping;     // the user (or the system) asked us to end
    private boolean reported;     // the final error has been shown already

    private final Runnable startTimeout = new Runnable() {
        @Override
        public void run() {
            fail("Sharing did not start in time. Please try again.");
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
        if (intent == null) {                       // the system restarted us after killing the app: nothing to restore
            stopSelf();
            return START_NOT_STICKY;
        }
        if (ACTION_STOP.equals(intent.getAction())) {
            requestStop();
            return START_NOT_STICKY;
        }
        try {
            enterForeground(notification("Starting…"));
        } catch (RuntimeException e) {
            fail("Android would not let LanShare keep sharing in the background: " + e.getMessage());
            return START_NOT_STICKY;
        }
        synchronized (this) {
            if (started) {
                return START_NOT_STICKY;            // already sharing
            }
            started = true;
            stopping = false;
            reported = false;
        }
        String path = intent.getStringExtra(EXTRA_CONFIG);
        count = intent.getIntExtra(EXTRA_COUNT, 0);
        hasPin = intent.getBooleanExtra(EXTRA_HAS_PIN, false);
        if (path == null) {
            fail("Sharing could not start (no settings were given).");
            return START_NOT_STICKY;
        }
        config = new File(path);
        main.postDelayed(startTimeout, START_TIMEOUT_MILLIS);
        launch(config);
        return START_NOT_STICKY;
    }

    private void launch(final File configFile) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    env.prepare();
                    Proc started = Proc.start(env.command("server.py", "--config", configFile.getPath()), env.home(), env, listener);
                    boolean stopNow;
                    synchronized (ShareService.this) {
                        proc = started;
                        stopNow = stopping;
                    }
                    if (stopNow) {
                        started.destroy();
                    }
                } catch (IOException e) {
                    fail("Could not start the sharing helper: " + e.getMessage());
                } catch (RuntimeException e) {
                    fail("Could not start the sharing helper: " + e);
                }
            }
        }, "share-start").start();
    }

    private final Proc.Listener listener = new Proc.Listener() {
        @Override
        public void onLine(String line) {
            JSONObject event;
            try {
                event = new JSONObject(line);
            } catch (JSONException notJson) {
                return;
            }
            String kind = event.optString("event");
            if ("ready".equals(kind)) {
                ready(event.optInt("port"));
            } else if ("error".equals(kind)) {
                fail(event.optString("message", "Sharing could not start."));
            } else if ("client".equals(kind) || "download".equals(kind)) {
                Hub.shareEvent(event);
            }
        }

        @Override
        public void onExit(int code, String errors) {
            boolean expected;
            synchronized (ShareService.this) {
                expected = stopping;
                proc = null;
            }
            deleteConfig();
            if (!expected) {
                fail(errors.length() > 0 ? errors : "Sharing stopped unexpectedly: " + Proc.describe(code) + ".");
            }
            ending = true;
            stopSelf();
        }
    };

    private void ready(final int port) {
        synchronized (this) {
            if (stopping) {
                return;                               // stopped while starting: stay stopped
            }
        }
        main.removeCallbacks(startTimeout);
        deleteConfig();
        final JSONArray urls = Net.addresses(this);
        // Everything that touches the service's state happens on the main thread, where a stop request or
        // onDestroy cannot slip in halfway: either it came first (and we do nothing) or it comes after.
        main.post(new Runnable() {
            @Override
            public void run() {
                synchronized (ShareService.this) {
                    if (stopping) {
                        return;
                    }
                }
                try {
                    JSONObject state = Hub.state("running");
                    state.put("port", port);
                    state.put("urls", urls);
                    state.put("count", count);
                    state.put("pin", hasPin);
                    Hub.shareState(state);
                } catch (JSONException impossible) {
                    return;
                }
                locks.acquire(ShareService.this, "share");
                String where = urls.length() > 0 ? urls.optJSONObject(0).optString("ip") + ":" + port : "port " + port;
                Notif.notify(ShareService.this, Notif.ID_SHARE,
                        notification("Sharing " + count + (count == 1 ? " item" : " items") + " at " + where));
            }
        });
    }

    private void fail(String message) {
        synchronized (this) {
            if (reported) {
                return;
            }
            reported = true;
        }
        main.removeCallbacks(startTimeout);
        try {
            JSONObject state = Hub.state("error");
            state.put("message", message);
            Hub.shareState(state);
        } catch (JSONException impossible) {
            // constant keys cannot fail
        }
        Proc p;
        synchronized (this) {
            stopping = true;
            p = proc;
        }
        ending = true;
        if (p != null) {
            p.destroy();
        }
        stopSelf();
    }

    private void requestStop() {
        final Proc p;
        synchronized (this) {
            stopping = true;
            reported = true;                          // a stop is not an error
            p = proc;
        }
        ending = true;
        main.removeCallbacks(startTimeout);
        Hub.shareState(Hub.state("stopped"));
        new Thread(new Runnable() {
            @Override
            public void run() {
                if (p != null) {
                    p.stop(3000);
                }
                stopSelf();
            }
        }, "share-stop").start();
    }

    private void deleteConfig() {
        File file = config;
        if (file != null) {
            file.delete();                            // it held the PIN
        }
    }

    private Notification notification(String text) {
        Notification.Builder builder = Notif.builder(this, Notif.CHANNEL_ACTIVE);
        builder.setContentTitle("LanShare is sharing");
        builder.setContentText(text);
        builder.setOngoing(true);
        builder.addAction(Notif.action(this, "Stop", ShareService.class, ACTION_STOP));
        return builder.build();
    }

    private void enterForeground(Notification notification) {
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(Notif.ID_SHARE, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(Notif.ID_SHARE, notification);
        }
    }

    @Override
    public void onDestroy() {
        Proc p;
        boolean told;
        synchronized (this) {
            stopping = true;
            started = false;
            told = reported;
            p = proc;
        }
        main.removeCallbacks(startTimeout);
        if (p != null) {
            p.destroy();
        }
        deleteConfig();
        locks.release();
        stopForeground(true);
        Notif.cancel(this, Notif.ID_SHARE);           // nothing may be left behind saying we are still sharing
        if (!told) {
            Hub.shareState(Hub.state("stopped"));     // Android ended us without anyone asking: do not leave the page waiting
        }
        ending = false;
        super.onDestroy();
    }
}
