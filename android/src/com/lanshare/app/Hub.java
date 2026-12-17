package com.lanshare.app;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;

/**
 * Carries news from the background work (sharing, downloading, browsing) to the screen, and remembers the
 * latest state so that a screen opened later can catch up.
 *
 * Everything the page receives goes through {@link #post}; it arrives in the order it was sent.
 */
final class Hub {
    /** Where messages for the page end up. The activity supplies one while it is on screen. */
    interface Sink {
        void deliver(String script);
    }

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final int LOG_MAX = 60;
    private static final int AWAY_MAX = 8;

    private static Sink sink;
    private static final ArrayList<String> AWAY = new ArrayList<String>();   // answers that arrived while the screen was stopped
    private static JSONObject share = state("stopped");
    private static final ArrayList<JSONObject> LOG = new ArrayList<JSONObject>();
    private static boolean dlRunning;
    private static JSONObject dlEvent;

    private Hub() {
    }

    static JSONObject state(String name) {
        JSONObject object = new JSONObject();
        try {
            object.put("state", name);
        } catch (JSONException impossible) {
            // a constant key cannot fail
        }
        return object;
    }

    /** A screen is on show: give it what it missed while it was stopped, in order. Call on the main thread. */
    static void attach(Sink newSink) {
        ArrayList<String> missed;
        synchronized (Hub.class) {
            sink = newSink;
            missed = new ArrayList<String>(AWAY);
            AWAY.clear();
        }
        for (String script : missed) {
            newSink.deliver(script);
        }
    }

    static synchronized void detach(Sink oldSink) {
        if (sink == oldSink) {
            sink = null;
        }
    }

    /** The page is gone for good, so answers meant for it are not wanted by the next one. */
    static synchronized void forgetMissed() {
        AWAY.clear();
    }

    /** True while a screen is showing (used to skip notifications nobody needs). */
    static synchronized boolean visible() {
        return sink != null;
    }

    /** JSON may contain U+2028 and U+2029, which older JavaScript engines refuse inside a string. */
    private static String safe(String json) {
        return json.replace(String.valueOf((char) 0x2028), "\\u2028").replace(String.valueOf((char) 0x2029), "\\u2029");
    }

    /**
     * Sends a message to the page, if one is open. Call with the Hub lock held to keep messages in order.
     * An answer to a request (keep = true) is held back for a stopped screen; other news is recovered by the
     * page asking for the state when it comes back.
     */
    private static void send(JSONObject message, final boolean keep) {
        final String script = "if(window.LS&&LS.native)LS.native(" + safe(message.toString()) + ")";
        MAIN.post(new Runnable() {
            @Override
            public void run() {
                Sink target;
                synchronized (Hub.class) {
                    target = sink;
                    if (target == null && keep) {
                        AWAY.add(script);
                        while (AWAY.size() > AWAY_MAX) {
                            AWAY.remove(0);
                        }
                    }
                }
                if (target != null) {
                    target.deliver(script);
                }
            }
        });
    }

    private static JSONObject copy(JSONObject source) {
        try {
            return new JSONObject(source.toString());
        } catch (JSONException impossible) {
            return new JSONObject();
        }
    }

    // ---- sharing ---------------------------------------------------------------------------------------------

    static synchronized void shareState(JSONObject newState) {
        share = copy(newState);
        String name = share.optString("state");
        if (!"running".equals(name)) {
            LOG.clear();
        }
        JSONObject message = copy(newState);
        try {
            message.put("type", "share");
        } catch (JSONException impossible) {
            return;
        }
        send(message, false);
    }

    static synchronized void shareEvent(JSONObject event) {
        try {
            event.put("ts", System.currentTimeMillis());
            LOG.add(copy(event));
            while (LOG.size() > LOG_MAX) {
                LOG.remove(0);
            }
            JSONObject message = new JSONObject();
            message.put("type", "shareEvent");
            message.put("event", event);
            send(message, false);
        } catch (JSONException ignored) {
            // a malformed event is dropped
        }
    }

    // ---- downloading -----------------------------------------------------------------------------------------

    static synchronized void downloadStarted() {
        dlRunning = true;
        dlEvent = null;
    }

    static synchronized void downloadEvent(JSONObject event) {
        try {
            event.put("ts", System.currentTimeMillis());
            dlEvent = copy(event);
            dlRunning = "progress".equals(event.optString("event"));
            JSONObject message = new JSONObject();
            message.put("type", "dl");
            message.put("event", event);
            send(message, false);
        } catch (JSONException ignored) {
            // a malformed event is dropped
        }
    }

    // ---- browsing and permissions ----------------------------------------------------------------------------

    static synchronized void browse(int id, JSONObject reply) {
        try {
            JSONObject message = new JSONObject();
            message.put("type", "browse");
            message.put("id", id);
            message.put("reply", reply);
            send(message, true);
        } catch (JSONException ignored) {
            // nothing to send
        }
    }

    /** News from a sweep for other devices. Not kept for a stopped screen: the page starts a new sweep when it returns. */
    static synchronized void scan(int id, JSONObject event) {
        try {
            JSONObject message = new JSONObject();
            message.put("type", "scan");
            message.put("id", id);
            message.put("event", event);
            send(message, false);
        } catch (JSONException ignored) {
            // nothing to send
        }
    }

    /** Matches found by a search of the phone's files, a few at a time; `done` marks the last message. */
    static synchronized void search(int id, JSONArray items, boolean done, boolean truncated) {
        try {
            JSONObject message = new JSONObject();
            message.put("type", "search");
            message.put("id", id);
            message.put("items", items);
            message.put("done", done);
            message.put("truncated", truncated);
            send(message, false);
        } catch (JSONException ignored) {
            // nothing to send
        }
    }

    static synchronized void permissions(boolean files, boolean notifications) {
        try {
            JSONObject message = new JSONObject();
            message.put("type", "perm");
            message.put("filesAccess", files);
            message.put("notifications", notifications);
            send(message, false);
        } catch (JSONException ignored) {
            // nothing to send
        }
    }

    /** What a page that has just opened needs to know. */
    static synchronized JSONObject snapshot() {
        JSONObject out = new JSONObject();
        try {
            out.put("share", copy(share));
            JSONArray log = new JSONArray();
            for (JSONObject event : LOG) {
                log.put(copy(event));
            }
            out.put("log", log);
            JSONObject dl = new JSONObject();
            dl.put("running", dlRunning);
            dl.put("event", dlEvent == null ? JSONObject.NULL : copy(dlEvent));
            out.put("dl", dl);
        } catch (JSONException impossible) {
            // constant keys cannot fail
        }
        return out;
    }
}
