package com.lanshare.app;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.os.Build;
import android.os.Environment;
import android.provider.Settings;
import android.webkit.JavascriptInterface;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;

/**
 * What the page can ask of the app. The page is our own (it is loaded from the APK and cannot go anywhere else),
 * but every value that comes in is still checked here: file paths must be inside the phone's storage, numbers
 * must make sense, and sizes are limited.
 *
 * Methods answer with a small JSON text; anything that takes time reports back later through {@link Hub}.
 */
public final class Bridge {
    private static final int LIST_MAX = 5000;
    private static final int PICKS_MAX = 200;
    private static final int SELECTIONS_MAX = 20000;
    private static final int SEARCH_RESULTS_MAX = 300;      // a search stops here, and tells the page it was cut short
    private static final int SEARCH_VISITED_MAX = 100000;
    private static final long SEARCH_MILLIS_MAX = 5000;

    private static final class Root {
        final String name;
        final File dir;

        Root(String name, File dir) {
            this.name = name;
            this.dir = dir;
        }
    }

    /** One line of a folder listing, with what the page needs asked of the file system only once. */
    private static final class Item {
        final File file;
        final boolean dir;
        final long size;

        Item(File file) {
            this.file = file;
            this.dir = file.isDirectory();
            this.size = dir ? 0 : file.length();
        }
    }

    private final MainActivity activity;
    private final Context context;
    private final PyEnv env;
    private final Browse browse;
    private final Scan scan;
    private final SharedPreferences store;
    private volatile boolean backWanted;
    private volatile int searchId;     // the search that is current; an older one stops by itself

    Bridge(MainActivity activity) {
        this.activity = activity;
        this.context = activity.getApplicationContext();
        this.env = new PyEnv(context);
        this.browse = new Browse(env);
        this.scan = new Scan(env);
        this.store = context.getSharedPreferences("lanshare", Context.MODE_PRIVATE);
    }

    boolean backWanted() {
        return backWanted;
    }

    /** The page is going away: stop the browsing helper and any search. Sharing and downloads carry on in their services. */
    void close() {
        browse.close();
        scan.cancel();
        searchId = 0;
    }

    private static String ok() {
        return "{\"ok\":true}";
    }

    private static String fail(String message) {
        try {
            return new JSONObject().put("ok", false).put("error", message).toString();
        } catch (JSONException impossible) {
            return "{\"ok\":false}";
        }
    }

    // ---- start-up ---------------------------------------------------------------------------------------------

    @JavascriptInterface
    public String getInit() {
        try {
            JSONObject out = new JSONObject();
            out.put("sdk", Build.VERSION.SDK_INT);
            out.put("version", versionName());
            out.put("device", deviceName());
            out.put("dark", activity.isDark());
            out.put("filesAccess", activity.filesAccess());
            out.put("notifications", activity.notificationsAllowed());
            out.put("prefs", prefs());
            out.put("downloadDir", new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "LanShare").getPath());
            return out.toString();
        } catch (JSONException e) {
            return fail("Could not start.");
        }
    }

    @JavascriptInterface
    public String getState() {
        return Hub.snapshot().toString();
    }

    @JavascriptInterface
    public String savePrefs(String json) {
        if (json == null || json.length() > 200000) {
            return fail("Too much to save.");
        }
        try {
            JSONObject prefs = new JSONObject(json);
            store.edit().putString("prefs", prefs.toString()).apply();
            return ok();
        } catch (JSONException e) {
            return fail("Could not save.");
        }
    }

    private JSONObject prefs() {
        try {
            return new JSONObject(store.getString("prefs", "{}"));
        } catch (JSONException e) {
            return new JSONObject();
        }
    }

    private String versionName() {
        try {
            PackageInfo info = context.getPackageManager().getPackageInfo(context.getPackageName(), 0);
            return info.versionName;
        } catch (Exception e) {
            return "";
        }
    }

    /** The name other devices see: the phone's own name if it has one, else its model. */
    private String deviceName() {
        String name = null;
        try {
            name = Settings.Global.getString(context.getContentResolver(), "device_name");
        } catch (RuntimeException ignored) {
            // fall back to the model
        }
        if (name == null || name.trim().length() == 0) {
            name = Build.MODEL;
        }
        name = name == null ? "Phone" : name.trim();
        return name.length() > 60 ? name.substring(0, 60) : name;
    }

    // ---- permissions --------------------------------------------------------------------------------------------

    @JavascriptInterface
    public String askFileAccess() {
        activity.runOnUiThread(new Runnable() {
            @Override
            public void run() {
                activity.requestFileAccess();
            }
        });
        return ok();
    }

    @JavascriptInterface
    public String askNotifications() {
        activity.runOnUiThread(new Runnable() {
            @Override
            public void run() {
                activity.requestNotifications();
            }
        });
        return ok();
    }

    // ---- the phone's files ----------------------------------------------------------------------------------------

    private List<Root> storageRoots() {
        List<Root> list = new ArrayList<Root>();
        list.add(new Root("Internal storage", Environment.getExternalStorageDirectory()));
        File[] dirs = context.getExternalFilesDirs(null);       // the first is the internal storage again
        int cards = 0;
        for (int i = 1; dirs != null && i < dirs.length; i++) {
            if (dirs[i] == null) {
                continue;
            }
            String path = dirs[i].getAbsolutePath();
            int cut = path.indexOf("/Android/data/");
            if (cut <= 0) {
                continue;
            }
            File root = new File(path.substring(0, cut));
            if (root.isDirectory() && root.canRead()) {
                cards++;
                list.add(new Root(cards == 1 ? "SD card" : "SD card " + cards, root));
            }
        }
        return list;
    }

    /** The canonical file for a path from the page, or null if it is not inside the phone's storage. */
    private File allowed(String path) {
        if (path == null || path.length() == 0 || path.length() > 4096 || path.indexOf('\0') >= 0 || !path.startsWith("/")) {
            return null;
        }
        try {
            String canonical = new File(path).getCanonicalPath();
            for (Root root : storageRoots()) {
                String base = root.dir.getCanonicalPath();
                if (canonical.equals(base) || canonical.startsWith(base + "/")) {
                    return new File(canonical);
                }
            }
        } catch (IOException ignored) {
            // not usable
        }
        return null;
    }

    private boolean isRoot(File dir) {
        try {
            for (Root root : storageRoots()) {
                if (root.dir.getCanonicalPath().equals(dir.getCanonicalPath())) {
                    return true;
                }
            }
        } catch (IOException ignored) {
            // not a root we can tell
        }
        return false;
    }

    /** [{name, path}]: where the page may start looking. */
    @JavascriptInterface
    public String roots() {
        JSONArray out = new JSONArray();
        try {
            for (Root root : storageRoots()) {
                out.put(new JSONObject().put("name", root.name).put("path", root.dir.getPath()));
            }
        } catch (JSONException impossible) {
            // constant keys cannot fail
        }
        return out.toString();
    }

    @JavascriptInterface
    public String listDir(String path) {
        File dir = allowed(path);
        if (dir == null) {
            return fail("That folder is not available.");
        }
        while (!dir.isDirectory() && !isRoot(dir)) {              // a folder that is not made yet: the nearest one that is
            dir = dir.getParentFile();
            if (dir == null) {
                return fail("That folder is not available.");
            }
        }
        File[] children = dir.listFiles();
        if (children == null) {
            return fail("Android does not let LanShare open this folder.");
        }
        List<Item> shown = new ArrayList<Item>();
        for (File child : children) {
            if (!child.getName().startsWith(".")) {
                shown.add(new Item(child));
            }
        }
        Collections.sort(shown, new Comparator<Item>() {
            @Override
            public int compare(Item a, Item b) {
                if (a.dir != b.dir) {
                    return a.dir ? -1 : 1;
                }
                return String.CASE_INSENSITIVE_ORDER.compare(a.file.getName(), b.file.getName());
            }
        });
        try {
            JSONArray entries = new JSONArray();
            for (int i = 0; i < shown.size() && i < LIST_MAX; i++) {
                Item item = shown.get(i);
                entries.put(new JSONObject().put("name", item.file.getName()).put("path", item.file.getPath())
                        .put("dir", item.dir).put("size", item.size));
            }
            JSONObject out = new JSONObject();
            out.put("ok", true);
            out.put("path", dir.getPath());
            out.put("parent", isRoot(dir) ? JSONObject.NULL : dir.getParent());
            out.put("entries", entries);
            out.put("truncated", shown.size() > LIST_MAX);
            return out.toString();
        } catch (JSONException e) {
            return fail("Could not list that folder.");
        }
    }

    /**
     * Looks for files and folders whose names contain every word of the query, below one folder or, with no
     * folder given, everywhere on the phone. Matches come back through {@link Hub} a few at a time. A newer search,
     * or {@link #cancelSearch}, stops an older one.
     */
    @JavascriptInterface
    public String search(int id, String json) {
        try {
            JSONObject request = new JSONObject(json);
            String query = request.optString("query").trim();
            if (query.length() == 0 || query.length() > 100) {
                return fail("Type something to search for.");
            }
            if (!activity.filesAccess()) {
                return fail("Allow access to your files first.");
            }
            final List<File> starts = new ArrayList<File>();
            String root = request.optString("root");
            if (root.length() > 0) {
                File dir = allowed(root);
                if (dir == null || !dir.isDirectory()) {
                    return fail("That folder is not available.");
                }
                starts.add(dir);
            } else {
                for (Root each : storageRoots()) {
                    starts.add(each.dir);
                }
            }
            final boolean dirsOnly = request.optBoolean("dirsOnly", false);
            final String[] words = query.toLowerCase(Locale.ROOT).split("\\s+");
            final int mine = id;
            searchId = id;
            Thread worker = new Thread(new Runnable() {
                @Override
                public void run() {
                    runSearch(mine, starts, words, dirsOnly);
                }
            }, "search");
            worker.setDaemon(true);
            worker.start();
            return ok();
        } catch (JSONException e) {
            return fail("Unknown request.");
        } catch (RuntimeException e) {
            return fail("Could not search: " + e.getMessage());
        }
    }

    @JavascriptInterface
    public String cancelSearch() {
        searchId = 0;
        return ok();
    }

    private void runSearch(int id, List<File> starts, String[] words, boolean dirsOnly) {
        long end = System.currentTimeMillis() + SEARCH_MILLIS_MAX;
        ArrayDeque<File> queue = new ArrayDeque<File>();
        for (File start : starts) {
            queue.addLast(start);
        }
        JSONArray batch = new JSONArray();
        long lastSent = System.currentTimeMillis();
        int found = 0;
        int visited = 0;
        boolean cut = false;
        try {
            while (!queue.isEmpty() && !cut) {
                if (searchId != id) {
                    return;                                   // someone asked for something else meanwhile
                }
                File[] children = queue.pollFirst().listFiles();
                if (children == null) {
                    continue;
                }
                for (File child : children) {
                    String name = child.getName();
                    if (name.startsWith(".")) {
                        continue;
                    }
                    boolean isDir = child.isDirectory();
                    visited++;
                    if ((isDir || !dirsOnly) && matches(name, words)) {
                        batch.put(new JSONObject().put("name", name).put("path", child.getPath())
                                .put("parent", child.getParent()).put("dir", isDir).put("size", isDir ? 0 : child.length()));
                        found++;
                    }
                    if (isDir && !isLink(child)) {
                        queue.addLast(child);
                    }
                    if (found >= SEARCH_RESULTS_MAX || visited >= SEARCH_VISITED_MAX || System.currentTimeMillis() > end) {
                        cut = true;
                        break;
                    }
                }
                if (batch.length() > 0 && (batch.length() >= 25 || System.currentTimeMillis() - lastSent > 350)) {
                    if (searchId != id) {
                        return;
                    }
                    Hub.search(id, batch, false, false);
                    batch = new JSONArray();
                    lastSent = System.currentTimeMillis();
                }
            }
        } catch (JSONException impossible) {
            // constant keys cannot fail
        } catch (RuntimeException e) {
            // a folder that misbehaves ends the search with what it has
        }
        if (searchId == id) {
            Hub.search(id, batch, true, cut);
        }
    }

    private static boolean matches(String name, String[] words) {
        String lower = name.toLowerCase(Locale.ROOT);
        for (String word : words) {
            if (word.length() > 0 && !lower.contains(word)) {
                return false;
            }
        }
        return true;
    }

    /**
     * A folder that is really a link to somewhere else is not followed (it could lead round in circles). It is
     * judged against its own parent folder, not against how the search was started: the start may itself be reached
     * through a link (such as /sdcard), and then no folder below it may be called a link.
     */
    private static boolean isLink(File dir) {
        try {
            File parent = dir.getParentFile();
            return parent != null && !dir.getCanonicalFile().equals(new File(parent.getCanonicalFile(), dir.getName()));
        } catch (IOException e) {
            return true;
        }
    }

    // ---- sharing ------------------------------------------------------------------------------------------------------

    @JavascriptInterface
    public String startShare(String json) {
        try {
            JSONObject request = new JSONObject(json);
            JSONArray picks = request.getJSONArray("paths");
            if (picks.length() == 0 || picks.length() > PICKS_MAX) {
                return fail("Pick something to share first.");
            }
            JSONArray paths = new JSONArray();
            for (int i = 0; i < picks.length(); i++) {
                File file = allowed(picks.optString(i));
                if (file == null || !file.exists()) {
                    return fail("\"" + new File(picks.optString(i)).getName() + "\" is no longer there. Remove it from the list.");
                }
                paths.put(file.getPath());
            }
            int port = request.optInt("port", 8000);
            if (port < 1024 || port > 65535) {
                port = 8000;
            }
            String pin = request.optString("pin", "");
            if (pin.length() > 0 && (pin.length() < 4 || pin.length() > 32)) {
                return fail("Use a PIN of 4 to 32 characters.");
            }
            letOldOneEnd(true);
            JSONObject config = new JSONObject();
            config.put("paths", paths).put("port", port).put("pin", pin).put("name", deviceName());
            File file = new File(context.getFilesDir(), "share.json");
            write(file, config.toString());

            Hub.shareState(Hub.state("starting"));
            Intent intent = new Intent(context, ShareService.class);
            intent.putExtra(ShareService.EXTRA_CONFIG, file.getPath());
            intent.putExtra(ShareService.EXTRA_COUNT, paths.length());
            intent.putExtra(ShareService.EXTRA_HAS_PIN, pin.length() > 0);
            startService(intent);
            return ok();
        } catch (JSONException e) {
            return fail("Could not start sharing.");
        } catch (IOException e) {
            return fail("Could not save the sharing settings: " + e.getMessage());
        } catch (RuntimeException e) {
            Hub.shareState(Hub.state("stopped"));
            return fail("Android would not start sharing: " + e.getMessage());
        }
    }

    @JavascriptInterface
    public String stopShare() {
        try {
            Intent intent = new Intent(context, ShareService.class);
            intent.setAction(ShareService.ACTION_STOP);
            context.startService(intent);
        } catch (RuntimeException e) {
            Hub.shareState(Hub.state("stopped"));
        }
        return ok();
    }

    // ---- looking at another device and downloading -------------------------------------------------------------------

    @JavascriptInterface
    public String browse(int id, String json) {
        try {
            JSONObject request = new JSONObject(json);
            String action = request.optString("action");
            if (!"connect".equals(action) && !"list".equals(action)) {
                return fail("Unknown request.");
            }
            String server = request.optString("server");
            String pin = request.optString("pin");
            String path = request.optString("path");
            if (server.length() > 200 || pin.length() > 64 || path.length() > 4096) {
                return fail("That is too long.");
            }
            JSONObject clean = new JSONObject();
            clean.put("action", action).put("server", server).put("pin", pin).put("path", path);
            String problem = browse.request(id, clean.toString());
            return problem == null ? ok() : fail(problem);
        } catch (JSONException e) {
            return fail("Unknown request.");
        }
    }

    /** [{ip, label, prefix}]: the networks this phone is on, for looking for devices on them. */
    @JavascriptInterface
    public String networks() {
        return Net.addresses(context).toString();
    }

    /** Looks for LanShare devices. Answers come through {@link Hub} as found / done / error. */
    @JavascriptInterface
    public String scan(int id, String json) {
        try {
            JSONObject request = new JSONObject(json);
            JSONArray given = request.getJSONArray("networks");
            JSONArray clean = new JSONArray();
            for (int i = 0; i < given.length() && clean.length() < 8; i++) {
                JSONObject item = given.getJSONObject(i);
                String ip = item.optString("ip");
                int prefix = item.optInt("prefix", 24);
                if (!isIpv4(ip)) {
                    continue;
                }
                clean.put(new JSONObject().put("ip", ip).put("prefix", prefix < 8 || prefix > 30 ? 24 : prefix));
            }
            if (clean.length() == 0) {
                return fail("This phone is not on a network.");
            }
            JSONObject out = new JSONObject();
            out.put("networks", clean).put("deep", request.optBoolean("deep", false));
            String problem = scan.start(id, out.toString());
            return problem == null ? ok() : fail(problem);
        } catch (JSONException e) {
            return fail("Unknown request.");
        }
    }

    @JavascriptInterface
    public String cancelScan() {
        scan.cancel();
        return ok();
    }

    private static boolean isIpv4(String text) {
        String[] parts = text.split("\\.", -1);
        if (parts.length != 4) {
            return false;
        }
        for (String part : parts) {
            if (part.length() == 0 || part.length() > 3) {
                return false;
            }
            for (int i = 0; i < part.length(); i++) {
                if (part.charAt(i) < '0' || part.charAt(i) > '9') {
                    return false;
                }
            }
            if (Integer.parseInt(part) > 255) {
                return false;
            }
        }
        return true;
    }

    @JavascriptInterface
    public String startDownload(String json) {
        try {
            JSONObject request = new JSONObject(json);
            String server = request.getString("server");
            String pin = request.optString("pin", "");
            File dest = allowed(request.getString("dest"));
            JSONArray selections = request.getJSONArray("selections");
            if (dest == null) {
                return fail("Choose a folder on this phone to save into.");
            }
            if (server.length() == 0 || server.length() > 200 || pin.length() > 64) {
                return fail("The other device's address is not valid.");
            }
            if (selections.length() == 0 || selections.length() > SELECTIONS_MAX) {
                return fail("Choose what to download.");
            }
            if (!activity.filesAccess()) {
                return fail("Allow access to your files first.");
            }
            letOldOneEnd(false);
            JSONObject config = new JSONObject();
            config.put("server", server).put("pin", pin).put("dest", dest.getPath())
                    .put("selections", selections).put("wget", env.wget());
            File file = new File(context.getFilesDir(), "download.json");
            write(file, config.toString());

            Hub.downloadStarted();
            Intent intent = new Intent(context, DownloadService.class);
            intent.putExtra(DownloadService.EXTRA_CONFIG, file.getPath());
            startService(intent);
            return ok();
        } catch (JSONException e) {
            return fail("Could not start the download.");
        } catch (IOException e) {
            return fail("Could not save the download job: " + e.getMessage());
        } catch (RuntimeException e) {
            try {
                Hub.downloadEvent(new JSONObject().put("event", "error")
                        .put("message", "Android would not start the download: " + e.getMessage()));
            } catch (JSONException ignored) {
                // nothing more to do
            }
            return fail("Android would not start the download: " + e.getMessage());
        }
    }

    @JavascriptInterface
    public String cancelDownload() {
        try {
            Intent intent = new Intent(context, DownloadService.class);
            intent.setAction(DownloadService.ACTION_CANCEL);
            context.startService(intent);
        } catch (RuntimeException ignored) {
            // nothing is running
        }
        return ok();
    }

    // ---- small conveniences -------------------------------------------------------------------------------------------

    @JavascriptInterface
    public String copy(final String text) {
        activity.runOnUiThread(new Runnable() {
            @Override
            public void run() {
                ClipboardManager clipboard = (ClipboardManager) activity.getSystemService(Context.CLIPBOARD_SERVICE);
                if (clipboard != null && text != null) {
                    clipboard.setPrimaryClip(ClipData.newPlainText("LanShare address", text));
                }
            }
        });
        return ok();
    }

    @JavascriptInterface
    public String toast(final String text) {
        activity.runOnUiThread(new Runnable() {
            @Override
            public void run() {
                if (text != null && text.length() < 200) {
                    Toast.makeText(activity, text, Toast.LENGTH_SHORT).show();
                }
            }
        });
        return ok();
    }

    @JavascriptInterface
    public String setBack(boolean wanted) {
        backWanted = wanted;
        return ok();
    }

    // ---- helpers ------------------------------------------------------------------------------------------------------

    /**
     * A service that has just been told to end is still around for a moment (the page already shows it as
     * finished). A new one started in that moment would be taken by the old instance and ignored, and the old
     * one would delete the new one's settings file. So wait, briefly, until the old one is gone.
     */
    private static void letOldOneEnd(boolean sharing) {
        long end = System.currentTimeMillis() + 5000;
        while ((sharing ? ShareService.ending : DownloadService.ending) && System.currentTimeMillis() < end) {
            try {
                Thread.sleep(50);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return;
            }
        }
    }

    /** Starts a service in the foreground (needed from Android 8 on). */
    private void startService(Intent intent) {
        if (Build.VERSION.SDK_INT >= 26) {
            context.startForegroundService(intent);
        } else {
            context.startService(intent);
        }
    }

    private static void write(File file, String text) throws IOException {
        OutputStream out = new FileOutputStream(file);
        try {
            out.write(text.getBytes("UTF-8"));
        } finally {
            out.close();
        }
    }
}
