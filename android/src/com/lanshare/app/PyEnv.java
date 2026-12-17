package com.lanshare.app;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Where Python and wget live and how to start them.
 *
 * The two programs ship inside the APK as lib/arm64-v8a/libpython.so and libwget.so. They are not libraries:
 * Android only unpacks files named like that into the app's native library folder, and that folder is the one
 * place an app may run programs from. The Python standard library (one zip) and our scripts are copied out
 * of the APK's assets into the app's private folder the first time, and again after each update (see PyFiles).
 */
final class PyEnv {
    private static final Object LOCK = new Object();

    private final Context context;
    private final File home;

    PyEnv(Context context) {
        this.context = context.getApplicationContext();
        this.home = new File(this.context.getFilesDir(), "py");
    }

    File home() {
        return home;
    }

    File script(String name) {
        return new File(home, name);
    }

    String python() {
        return new File(nativeDir(), "libpython.so").getPath();
    }

    String wget() {
        return new File(nativeDir(), "libwget.so").getPath();
    }

    private File nativeDir() {
        return new File(context.getApplicationInfo().nativeLibraryDir);
    }

    /** A command line that runs one of our scripts with the bundled Python. */
    List<String> command(String script, String... args) {
        List<String> command = new ArrayList<String>();
        command.add(python());
        command.add("-B");           // no .pyc files
        command.add("-S");           // no site-packages
        command.add(script(script).getPath());
        for (String arg : args) {
            command.add(arg);
        }
        return command;
    }

    /** The environment a Python process needs, on top of what it inherits. */
    void environment(Map<String, String> env) {
        env.put("PYTHONHOME", home.getPath());
        env.put("PYTHONUTF8", "1");
        env.put("PYTHONDONTWRITEBYTECODE", "1");
        env.put("HOME", home.getPath());
        env.put("TMPDIR", context.getCacheDir().getPath());
        env.remove("PYTHONPATH");
        env.remove("LD_PRELOAD");
    }

    /** Makes sure everything Python needs is in place. Quick when nothing has changed. */
    void prepare() throws IOException {
        synchronized (LOCK) {                      // the share, download and browse parts each have their own PyEnv
            prepareLocked();
        }
    }

    private void prepareLocked() throws IOException {
        if (!new File(python()).canExecute() || !new File(wget()).canExecute()) {
            throw new IOException("This phone cannot run LanShare's helper programs. It needs a 64-bit ARM phone.");
        }
        // PyFiles copies every script in assets/py, so a script added later cannot be forgotten here.
        PyFiles.install(new PyFiles.Assets() {
            @Override
            public String[] list(String directory) throws IOException {
                return context.getAssets().list(directory);
            }

            @Override
            public InputStream open(String path) throws IOException {
                return context.getAssets().open(path);
            }
        }, home, stamp());
    }

    private String stamp() {
        try {
            PackageInfo info = context.getPackageManager().getPackageInfo(context.getPackageName(), 0);
            return info.versionName + ":" + info.lastUpdateTime;
        } catch (PackageManager.NameNotFoundException e) {
            return "unknown";
        }
    }
}
