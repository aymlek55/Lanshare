package com.lanshare.app;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Enumeration;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/**
 * Runs the phone's real file-copying code (PyFiles) against a built APK and checks what the phone ends up with.
 * Started by layout_test.py:
 *
 *   java com.lanshare.app.PyFilesCheck LanShare.apk HOME COMMON_DIR
 *
 * HOME must not exist yet. It is left in place, filled in the way the phone would fill it, so that the scripts can
 * then be run from it. COMMON_DIR is the source folder of the shared scripts: every one of them must arrive.
 */
public final class PyFilesCheck {
    private static int failures;

    private static void check(boolean good, String what) {
        System.out.println((good ? "ok    " : "FAIL  ") + what);
        if (!good) {
            failures++;
        }
    }

    /** The assets of a built APK, as the phone's AssetManager would give them. */
    private static class ApkAssets implements PyFiles.Assets {
        private final ZipFile zip;

        ApkAssets(ZipFile zip) {
            this.zip = zip;
        }

        @Override
        public String[] list(String directory) {
            String prefix = "assets/" + directory + "/";
            List<String> names = new ArrayList<String>();
            Enumeration<? extends ZipEntry> entries = zip.entries();
            while (entries.hasMoreElements()) {
                String name = entries.nextElement().getName();
                if (name.startsWith(prefix) && name.indexOf('/', prefix.length()) < 0 && name.length() > prefix.length()) {
                    names.add(name.substring(prefix.length()));
                }
            }
            return names.toArray(new String[0]);
        }

        @Override
        public InputStream open(String path) throws IOException {
            ZipEntry entry = zip.getEntry("assets/" + path);
            if (entry == null) {
                throw new FileNotFoundException(path);
            }
            return zip.getInputStream(entry);
        }
    }

    private static byte[] bytes(InputStream in) throws IOException {
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[64 * 1024];
            int n;
            while ((n = in.read(buffer)) > 0) {
                out.write(buffer, 0, n);
            }
            return out.toByteArray();
        } finally {
            in.close();
        }
    }

    private static byte[] bytes(File file) throws IOException {
        return bytes(new FileInputStream(file));
    }

    private static List<String> pyFiles(File folder) {
        List<String> names = new ArrayList<String>();
        String[] all = folder.list();
        if (all != null) {
            for (String name : all) {
                if (name.endsWith(".py")) {
                    names.add(name);
                }
            }
        }
        return names;
    }

    private static void deleteTree(File file) {
        File[] children = file.listFiles();
        if (children != null) {
            for (File child : children) {
                deleteTree(child);
            }
        }
        file.delete();
    }

    public static void main(String[] args) throws Exception {
        ZipFile zip = new ZipFile(args[0]);
        File home = new File(args[1]);
        File common = new File(args[2]);
        ApkAssets assets = new ApkAssets(zip);

        List<String> sources = pyFiles(common);
        check(sources.size() >= 3 && sources.contains("discovery.py"), "the shared scripts are found: " + sources);

        // The first start after an install or an update.
        check(!home.exists(), "the phone's folder starts empty");
        check(PyFiles.install(assets, home, "stamp-1"), "the first start copies the files");
        for (String name : sources) {
            File copy = new File(home, name);
            check(copy.isFile() && Arrays.equals(bytes(copy), bytes(new File(common, name))),
                    name + " is on the phone and is the same file as in the source");
        }
        File stdlib = new File(home, "lib/" + PyFiles.STDLIB);
        check(stdlib.isFile() && stdlib.length() == zip.getEntry("assets/py/" + PyFiles.STDLIB).getSize(),
                "the Python standard library zip is on the phone, whole");
        check(new File(home, ".stamp").isFile() && "stamp-1".equals(new String(bytes(new File(home, ".stamp")), "UTF-8")),
                "the start is recorded");
        check(new File(home, "lib").list().length == 1 && !new File(home, "server.py.tmp").exists(), "no half-written leftovers");

        // The error on the phone: a script imports a sibling module, and that module must be there too.
        Pattern importLine = Pattern.compile("^\\s*(?:from\\s+([A-Za-z_]\\w*)|import\\s+([A-Za-z_][\\w\\s,.]*))", Pattern.MULTILINE);
        Set<String> imported = new HashSet<String>();
        for (String script : pyFiles(home)) {
            Matcher matcher = importLine.matcher(new String(bytes(new File(home, script)), "UTF-8"));
            while (matcher.find()) {
                if (matcher.group(1) != null) {
                    imported.add(matcher.group(1));
                } else {
                    for (String part : matcher.group(2).split(",")) {
                        String name = part.trim().split("[\\s.]")[0];
                        if (name.length() > 0) {
                            imported.add(name);
                        }
                    }
                }
            }
        }
        List<String> missing = new ArrayList<String>();
        for (String name : imported) {
            if (new File(common, name + ".py").isFile() && !new File(home, name + ".py").isFile()) {
                missing.add(name);
            }
        }
        check(missing.isEmpty(), "every module our scripts import from each other is on the phone" + (missing.isEmpty() ? "" : " (missing: " + missing + ")"));

        // Later starts.
        check(!PyFiles.install(assets, home, "stamp-1"), "a later start with nothing new copies nothing");
        check(new File(home, "discovery.py").delete() && PyFiles.install(assets, home, "stamp-1")
                && new File(home, "discovery.py").isFile(), "a file that went missing is put back");
        check(new File(home, "server.py").delete() && PyFiles.install(assets, home, "stamp-1")
                && new File(home, "server.py").isFile(), "a missing server.py is put back too");
        File client = new File(home, "client.py");
        check(PyFiles.install(assets, home, "stamp-2") && "stamp-2".equals(new String(bytes(new File(home, ".stamp")), "UTF-8")),
                "an update (new stamp) copies everything again");
        new File(home, ".stamp").delete();
        check(client.isFile() && PyFiles.install(assets, home, "stamp-2"), "a start that was interrupted (no record) is redone");

        // The mistake that happened: a script added later must be copied without anyone listing it by name.
        final ApkAssets real = assets;
        PyFiles.Assets withExtra = new PyFiles.Assets() {
            @Override
            public String[] list(String directory) {
                List<String> names = new ArrayList<String>(Arrays.asList(real.list(directory)));
                if (directory.equals("py")) {
                    names.add("brand_new_module.py");
                }
                return names.toArray(new String[0]);
            }

            @Override
            public InputStream open(String path) throws IOException {
                if (path.equals("py/brand_new_module.py")) {
                    return new java.io.ByteArrayInputStream("VALUE = 1\n".getBytes("UTF-8"));
                }
                return real.open(path);
            }
        };
        File other = new File(home.getPath() + "-extra");
        deleteTree(other);
        check(PyFiles.install(withExtra, other, "stamp-3") && new File(other, "brand_new_module.py").isFile(),
                "a script that is added to the app later is copied without being listed anywhere");
        deleteTree(other);

        // An APK without its helper scripts says so instead of starting something broken.
        PyFiles.Assets empty = new PyFiles.Assets() {
            @Override
            public String[] list(String directory) {
                return new String[0];
            }

            @Override
            public InputStream open(String path) throws IOException {
                throw new FileNotFoundException(path);
            }
        };
        boolean refused = false;
        try {
            PyFiles.install(empty, new File(home.getPath() + "-none"), "stamp-4");
        } catch (IOException expected) {
            refused = expected.getMessage().contains("helper scripts are missing");
        }
        check(refused, "an app with no helper scripts is reported, not started");

        zip.close();
        System.out.println(failures == 0 ? "PYFILES OK" : failures + " PYFILES CHECK(S) FAILED");
        System.exit(failures == 0 ? 0 : 1);
    }
}
