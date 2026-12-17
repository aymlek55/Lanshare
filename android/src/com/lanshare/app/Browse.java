package com.lanshare.app;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.ArrayDeque;
import java.util.HashMap;

/**
 * Looks at what another LanShare device shares. One long-lived helper (client.py --browse) answers one request
 * line with one reply line, in order, so replies are matched to requests by their place in the queue.
 */
final class Browse {
    private static final long TIMEOUT_MILLIS = 45000;

    private final PyEnv env;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ArrayDeque<Integer> waiting = new ArrayDeque<Integer>();
    private final HashMap<Integer, Runnable> timers = new HashMap<Integer, Runnable>();
    private Proc proc;
    private int generation;       // changes whenever a helper is replaced, so a stale helper is ignored

    Browse(PyEnv env) {
        this.env = env;
    }

    /** Sends a request. Returns null when it is on its way, or a message saying why it could not be sent. */
    synchronized String request(final int id, String line) {
        try {
            ensureHelper();
        } catch (IOException e) {
            return "Could not start the helper: " + e.getMessage();
        }
        waiting.addLast(id);
        if (!proc.send(line)) {
            waiting.removeLast();
            return "The helper stopped. Please try again.";
        }
        Runnable timer = new Runnable() {
            @Override
            public void run() {
                timedOut(id);
            }
        };
        timers.put(id, timer);
        main.postDelayed(timer, TIMEOUT_MILLIS);
        return null;
    }

    /** Ends the helper (the page is going away); anything still waiting gets an answer. */
    synchronized void close() {
        generation++;
        Proc p = proc;
        proc = null;
        failAll("Closed.");
        if (p != null) {
            p.closeInput();
        }
    }

    private void ensureHelper() throws IOException {
        if (proc != null && proc.alive()) {
            return;
        }
        env.prepare();
        final int mine = ++generation;
        proc = Proc.start(env.command("client.py", "--browse"), env.home(), env, new Proc.Listener() {
            @Override
            public void onLine(String line) {
                answered(mine, line);
            }

            @Override
            public void onExit(int code, String errors) {
                ended(mine, errors);
            }
        });
    }

    private synchronized void answered(int mine, String line) {
        if (mine != generation) {
            return;
        }
        JSONObject reply;
        try {
            reply = new JSONObject(line);
        } catch (JSONException notJson) {
            return;
        }
        Integer id = waiting.pollFirst();
        if (id == null) {
            return;
        }
        cancelTimer(id);
        Hub.browse(id, reply);
    }

    private synchronized void ended(int mine, String errors) {
        if (mine != generation) {
            return;
        }
        proc = null;
        failAll(errors.length() > 0 ? errors : "The helper stopped. Please try again.");
    }

    private synchronized void timedOut(int id) {
        if (!waiting.contains(id)) {
            return;
        }
        generation++;
        Proc p = proc;
        proc = null;
        failAll("The other device took too long to answer.");
        if (p != null) {
            p.destroy();
        }
    }

    private void failAll(String message) {
        while (!waiting.isEmpty()) {
            int id = waiting.pollFirst();
            cancelTimer(id);
            JSONObject reply = new JSONObject();
            try {
                reply.put("ok", false).put("error", message);
            } catch (JSONException impossible) {
                // constant keys cannot fail
            }
            Hub.browse(id, reply);
        }
    }

    private void cancelTimer(int id) {
        Runnable timer = timers.remove(id);
        if (timer != null) {
            main.removeCallbacks(timer);
        }
    }
}
