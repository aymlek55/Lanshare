package com.lanshare.app;

import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.util.List;

/**
 * A helper process we talk to in lines: JSON lines come back on its standard output, and a line (or just
 * closing the input) goes in. Its error output is kept so a failure can be explained.
 */
final class Proc {
    interface Listener {
        /** One line of standard output. Runs on a background thread. */
        void onLine(String line);

        /** The process has ended and all its output was delivered. */
        void onExit(int code, String errors);
    }

    private static final int ERRORS_MAX = 2000;

    private final Process process;
    private final OutputStream input;
    private final StringBuilder errors = new StringBuilder();
    private volatile boolean finished;

    static Proc start(List<String> command, File directory, PyEnv env, Listener listener) throws IOException {
        ProcessBuilder builder = new ProcessBuilder(command);
        builder.directory(directory);
        env.environment(builder.environment());
        return new Proc(builder.start(), listener);
    }

    private Proc(Process started, final Listener listener) {
        process = started;
        input = started.getOutputStream();

        final Thread errorReader = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    InputStream in = process.getErrorStream();
                    byte[] buffer = new byte[4096];
                    int n;
                    while ((n = in.read(buffer)) > 0) {
                        String text = new String(buffer, 0, n, "UTF-8");
                        synchronized (errors) {
                            errors.append(text);
                            if (errors.length() > ERRORS_MAX) {
                                errors.delete(0, errors.length() - ERRORS_MAX);
                            }
                        }
                    }
                } catch (IOException ignored) {
                    // the process is gone
                }
            }
        }, "proc-errors");
        errorReader.setDaemon(true);
        errorReader.start();

        Thread outputReader = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    BufferedReader reader = new BufferedReader(new InputStreamReader(process.getInputStream(), "UTF-8"));
                    String line;
                    while ((line = reader.readLine()) != null) {
                        try {
                            listener.onLine(line);
                        } catch (RuntimeException e) {
                            // one bad line must not stop us draining the pipe
                        }
                    }
                } catch (IOException ignored) {
                    // the process is gone
                }
                int code = -1;
                try {
                    code = process.waitFor();
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
                try {
                    errorReader.join(1000);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
                finished = true;
                listener.onExit(code, lastErrors());
            }
        }, "proc-output");
        outputReader.setDaemon(true);
        outputReader.start();
    }

    /** The most telling line of the process's error output (usually why it failed); the last line if none stands out. */
    private String lastErrors() {
        String text;
        synchronized (errors) {
            text = errors.toString().trim();
        }
        String[] lines = text.split("\n");
        for (int i = lines.length - 1; i >= 0; i--) {
            String line = lines[i].trim();
            if (line.contains("Error") || line.contains("Exception") || line.contains("Fatal")) {
                return line;
            }
        }
        int cut = text.lastIndexOf('\n');
        return cut >= 0 ? text.substring(cut + 1).trim() : text;
    }

    /** A few plain words for how a helper ended, for messages the person may have to pass on. */
    static String describe(int code) {
        if (code > 128 && code < 160) {
            int signal = code - 128;
            if (signal == 9) {
                return "Android ended the helper (signal 9)";
            }
            if (signal == 31) {
                return "Android blocked something the helper tried to do (signal 31)";
            }
            return "the helper crashed (signal " + signal + ")";
        }
        return "it exited with code " + code;
    }

    boolean alive() {
        return !finished;
    }

    /** Sends one line. Returns false when the process is no longer listening. */
    boolean send(String line) {
        try {
            synchronized (input) {
                input.write((line + "\n").getBytes("UTF-8"));
                input.flush();
            }
            return true;
        } catch (IOException e) {
            return false;
        }
    }

    /** Closing the input is how we ask our helpers to finish. */
    void closeInput() {
        try {
            synchronized (input) {
                input.close();
            }
        } catch (IOException ignored) {
            // already closed
        }
    }

    /** Asks politely, waits a little, then stops the process for good. */
    void stop(long graceMillis) {
        closeInput();
        long end = System.currentTimeMillis() + graceMillis;
        while (!finished && System.currentTimeMillis() < end) {
            try {
                Thread.sleep(50);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                break;
            }
        }
        if (!finished) {
            process.destroy();
        }
    }

    void destroy() {
        process.destroy();
    }
}
