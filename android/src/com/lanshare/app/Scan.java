package com.lanshare.app;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;

/**
 * Looks for LanShare devices on the networks the phone is on. Each sweep is one short-lived helper
 * (client.py --scan): it prints a line for every device it finds and a last line when it is done.
 * Starting a sweep ends the one before it. Nothing is reported about a sweep that was cancelled.
 */
final class Scan {
    private static final long LIMIT_MILLIS = 40000;   // a full sweep of a quiet /24 takes about ten seconds

    private final PyEnv env;
    private final Handler main = new Handler(Looper.getMainLooper());
    private Proc proc;
    private Runnable timer;
    private int generation;       // changes when a sweep starts or is cancelled, so a stale helper is ignored
    private boolean ended;        // the current sweep has already reported its end

    Scan(PyEnv env) {
        this.env = env;
    }

    /** Starts a sweep. Returns null when it is on its way, or a message saying why it could not start. */
    synchronized String start(final int id, String request) {
        stopLocked();
        final int mine = ++generation;
        ended = false;
        try {
            env.prepare();
            proc = Proc.start(env.command("client.py", "--scan"), env.home(), env, new Proc.Listener() {
                @Override
                public void onLine(String line) {
                    line(mine, id, line);
                }

                @Override
                public void onExit(int code, String errors) {
                    exited(mine, id, code, errors);
                }
            });
        } catch (IOException e) {
            return "Could not start the helper: " + e.getMessage();
        }
        if (!proc.send(request)) {
            stopLocked();
            return "The helper stopped. Please try again.";
        }
        timer = new Runnable() {
            @Override
            public void run() {
                timedOut(mine, id);
            }
        };
        main.postDelayed(timer, LIMIT_MILLIS);
        return null;
    }

    /** Ends the running sweep, if any, without a word to the page. */
    synchronized void cancel() {
        generation++;
        stopLocked();
    }

    private void stopLocked() {
        if (timer != null) {
            main.removeCallbacks(timer);
            timer = null;
        }
        if (proc != null) {
            proc.destroy();
            proc = null;
        }
    }

    private synchronized void line(int mine, int id, String line) {
        if (mine != generation) {
            return;
        }
        JSONObject event;
        try {
            event = new JSONObject(line);
        } catch (JSONException notJson) {
            return;
        }
        String kind = event.optString("event");
        if ("done".equals(kind) || "error".equals(kind)) {
            ended = true;
            if (timer != null) {
                main.removeCallbacks(timer);
                timer = null;
            }
        }
        Hub.scan(id, event);
    }

    private synchronized void exited(int mine, int id, int code, String errors) {
        if (mine != generation) {
            return;
        }
        proc = null;
        if (timer != null) {
            main.removeCallbacks(timer);
            timer = null;
        }
        if (!ended) {
            ended = true;
            Hub.scan(id, error(errors.length() > 0 ? errors : "The search for devices stopped: " + Proc.describe(code) + "."));
        }
    }

    private synchronized void timedOut(int mine, int id) {
        if (mine != generation || ended) {
            return;
        }
        ended = true;
        generation++;
        Proc p = proc;
        proc = null;
        timer = null;
        if (p != null) {
            p.destroy();
        }
        Hub.scan(id, error("The search for devices took too long."));
    }

    private static JSONObject error(String message) {
        JSONObject event = new JSONObject();
        try {
            event.put("event", "error").put("message", message);
        } catch (JSONException impossible) {
            // constant keys cannot fail
        }
        return event;
    }
}
