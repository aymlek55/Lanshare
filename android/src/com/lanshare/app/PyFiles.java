package com.lanshare.app;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.List;

/**
 * Puts Python's own files in place: the standard library zip and EVERY script that ships in the app's assets/py
 * folder (server.py, client.py, discovery.py, ...).
 *
 * It copies whatever it finds there instead of a list of names. A list written out in PyEnv once went stale when
 * discovery.py was added: phones that updated got the new server.py but not the module it imports, and no helper
 * could start. This class uses no Android classes, so a test on an ordinary Java runtime
 * (android/tests/layout_test.py) can run exactly this code against a built APK.
 */
final class PyFiles {
    /** Where the files come from: the app's assets on the phone, the zip of a built APK in tests. */
    interface Assets {
        String[] list(String directory) throws IOException;

        InputStream open(String path) throws IOException;
    }

    static final String STDLIB = "python313.zip";

    private PyFiles() {
    }

    /** The names of the scripts that ship with the app, such as "server.py". */
    static List<String> scripts(Assets assets) throws IOException {
        List<String> found = new ArrayList<String>();
        String[] names = assets.list("py");
        if (names != null) {
            for (String name : names) {
                if (name.endsWith(".py")) {
                    found.add(name);
                }
            }
        }
        if (!found.contains("server.py") || !found.contains("client.py")) {
            throw new IOException("LanShare's helper scripts are missing from the app.");
        }
        return found;
    }

    /**
     * Makes sure home holds the files of the version that is installed (the stamp changes with every update).
     * Returns true when it copied, false when everything was already in place, which is the usual quick case.
     * A start that was interrupted, or a file that has gone missing, is repaired the same way.
     */
    static boolean install(Assets assets, File home, String stamp) throws IOException {
        List<String> scripts = scripts(assets);
        File marker = new File(home, ".stamp");
        boolean complete = new File(home, "lib/" + STDLIB).isFile();
        for (String name : scripts) {
            complete = complete && new File(home, name).isFile();
        }
        if (complete && stamp.equals(readText(marker))) {
            return false;
        }
        marker.delete();
        copy(assets, "py/" + STDLIB, new File(home, "lib/" + STDLIB));
        for (String name : scripts) {
            copy(assets, "py/" + name, new File(home, name));
        }
        writeText(marker, stamp);
        return true;
    }

    private static void copy(Assets assets, String asset, File target) throws IOException {
        File parent = target.getParentFile();
        if (parent != null && !parent.isDirectory() && !parent.mkdirs()) {
            throw new IOException("Could not create " + parent);
        }
        File temp = new File(target.getPath() + ".tmp");
        InputStream in = assets.open(asset);
        try {
            OutputStream out = new FileOutputStream(temp);
            try {
                byte[] buffer = new byte[64 * 1024];
                int n;
                while ((n = in.read(buffer)) > 0) {
                    out.write(buffer, 0, n);
                }
            } finally {
                out.close();
            }
        } finally {
            in.close();
        }
        if (!temp.renameTo(target)) {
            temp.delete();
            throw new IOException("Could not write " + target);
        }
    }

    private static String readText(File file) {
        try {
            InputStream in = new FileInputStream(file);
            try {
                byte[] data = new byte[(int) Math.min(file.length(), 4096)];
                int n = in.read(data);
                return n <= 0 ? "" : new String(data, 0, n, "UTF-8");
            } finally {
                in.close();
            }
        } catch (IOException e) {
            return "";
        }
    }

    private static void writeText(File file, String text) throws IOException {
        OutputStream out = new FileOutputStream(file);
        try {
            out.write(text.getBytes("UTF-8"));
        } finally {
            out.close();
        }
    }
}
