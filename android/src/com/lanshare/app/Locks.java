package com.lanshare.app;

import android.content.Context;
import android.net.wifi.WifiManager;
import android.os.PowerManager;

/** Keeps the phone's CPU and Wi-Fi awake while a transfer is going, so it does not stall when the screen turns off. */
final class Locks {
    private PowerManager.WakeLock wake;
    private WifiManager.WifiLock wifi;
    private boolean closed;       // after release() nothing may be taken again, so a late caller cannot leak a lock

    @SuppressWarnings("deprecation")
    synchronized void acquire(Context context, String tag) {
        if (closed) {
            return;
        }
        Context app = context.getApplicationContext();
        try {
            if (wake == null) {
                PowerManager power = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
                if (power != null) {
                    wake = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "LanShare:" + tag);
                    wake.setReferenceCounted(false);
                    wake.acquire();
                }
            }
            if (wifi == null) {
                WifiManager manager = (WifiManager) app.getSystemService(Context.WIFI_SERVICE);
                if (manager != null) {
                    wifi = manager.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "LanShare:" + tag);
                    wifi.setReferenceCounted(false);
                    wifi.acquire();
                }
            }
        } catch (RuntimeException ignored) {
            // locks are a nicety; the transfer still works without them
        }
    }

    synchronized void release() {
        closed = true;
        try {
            if (wake != null && wake.isHeld()) {
                wake.release();
            }
            if (wifi != null && wifi.isHeld()) {
                wifi.release();
            }
        } catch (RuntimeException ignored) {
            // already released
        }
        wake = null;
        wifi = null;
    }
}
