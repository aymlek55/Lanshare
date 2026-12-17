package com.lanshare.app;

import android.Manifest;
import android.app.Activity;
import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.Settings;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import java.io.ByteArrayInputStream;

/**
 * The one screen: a WebView showing the app's own page (assets/ui), plus the permission requests that need an
 * Activity. The page is loaded from the APK, may not load or open anything else, and talks to the app only
 * through {@link Bridge}.
 */
public class MainActivity extends Activity implements Hub.Sink {
    private static final String PAGE = "file:///android_asset/ui/index.html";
    private static final String PAGE_FOLDER = "file:///android_asset/ui/";
    private static final int REQUEST_STORAGE = 1;
    private static final int REQUEST_NOTIFICATIONS = 2;

    private WebView web;
    private Bridge bridge;
    private boolean pageLoaded;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        applyBars();
        bridge = new Bridge(this);
        web = new WebView(this);
        web.setBackgroundColor(isDark() ? 0xFF0F131A : 0xFFF4F6FA);
        configure(web);
        web.addJavascriptInterface(bridge, "Android");
        web.setWebViewClient(new Guard());
        setContentView(web);
        web.loadUrl(PAGE);
    }

    private void configure(WebView view) {
        WebSettings settings = view.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setAllowFileAccess(false);                 // does not affect file:///android_asset
        settings.setAllowContentAccess(false);
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setBlockNetworkLoads(true);                // the page never needs the internet
        settings.setDomStorageEnabled(false);
        settings.setGeolocationEnabled(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setSupportMultipleWindows(false);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        if (Build.VERSION.SDK_INT >= 26) {
            settings.setSafeBrowsingEnabled(false);
        }
        if (Build.VERSION.SDK_INT >= 29) {
            settings.setForceDark(WebSettings.FORCE_DARK_OFF); // the page has its own dark theme
        }
        view.setOverScrollMode(View.OVER_SCROLL_NEVER);
    }

    /** Keeps the WebView on our own page: nothing else may load, and no link may take it anywhere. */
    private final class Guard extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            return true;
        }

        @Override
        @SuppressWarnings("deprecation")
        public boolean shouldOverrideUrlLoading(WebView view, String url) {
            return true;
        }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            if (request.getUrl().toString().startsWith(PAGE_FOLDER)) {
                return null;                                // our own files
            }
            return new WebResourceResponse("text/plain", "UTF-8", new ByteArrayInputStream(new byte[0]));
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            pageLoaded = true;
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            pageLoaded = false;
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    recreate();                             // a fresh page picks up where the app's state left off
                }
            });
            return true;
        }
    }

    // ---- life cycle ---------------------------------------------------------------------------------------------

    @Override
    protected void onStart() {
        super.onStart();
        Hub.attach(this);
        if (pageLoaded) {
            run("LS.resync&&LS.resync()");
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        pushPermissions();                                  // the user may have just come back from Settings
    }

    @Override
    protected void onPause() {
        web.onPause();
        super.onPause();
    }

    @Override
    protected void onStop() {
        Hub.detach(this);
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        Hub.detach(this);
        Hub.forgetMissed();
        bridge.close();
        ViewGroup parent = (ViewGroup) web.getParent();
        if (parent != null) {
            parent.removeView(web);
        }
        web.destroy();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (bridge.backWanted() && pageLoaded) {
            run("LS.back()");
        } else {
            super.onBackPressed();
        }
    }

    @Override
    public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        applyBars();
        web.setBackgroundColor(isDark() ? 0xFF0F131A : 0xFFF4F6FA);
        run("LS.setTheme&&LS.setTheme(" + isDark() + ")");
    }

    @Override
    public void deliver(String script) {
        run(script);
    }

    private void run(String script) {
        if (web != null) {
            web.evaluateJavascript(script, null);
        }
    }

    // ---- look ----------------------------------------------------------------------------------------------------

    boolean isDark() {
        return (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
    }

    @SuppressWarnings("deprecation")
    private void applyBars() {
        boolean dark = isDark();
        int color = dark ? 0xFF181E27 : 0xFFFFFFFF;           // the page's header and tab colours
        Window window = getWindow();
        window.setStatusBarColor(color);
        if (Build.VERSION.SDK_INT >= 26) {
            window.setNavigationBarColor(color);
        }
        View decor = window.getDecorView();
        int flags = decor.getSystemUiVisibility();
        int light = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
        if (Build.VERSION.SDK_INT >= 26) {
            light |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        }
        decor.setSystemUiVisibility(dark ? flags & ~light : flags | light);
    }

    // ---- permissions (they need an Activity) ----------------------------------------------------------------------------

    boolean filesAccess() {
        if (Build.VERSION.SDK_INT >= 30) {
            return Environment.isExternalStorageManager();
        }
        return checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED
                && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED;
    }

    boolean notificationsAllowed() {
        if (Build.VERSION.SDK_INT >= 33) {
            return checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED;
        }
        NotificationManager manager = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        return manager == null || manager.areNotificationsEnabled();
    }

    void requestFileAccess() {
        if (Build.VERSION.SDK_INT >= 30) {
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:" + getPackageName())));
            } catch (RuntimeException e) {
                try {
                    startActivity(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
                } catch (RuntimeException again) {
                    Toast.makeText(this, "Open Settings > Apps > LanShare > Permissions and allow access to all files.", Toast.LENGTH_LONG).show();
                }
            }
        } else {
            requestPermissions(new String[] {Manifest.permission.READ_EXTERNAL_STORAGE, Manifest.permission.WRITE_EXTERNAL_STORAGE},
                    REQUEST_STORAGE);
        }
    }

    void requestNotifications() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, REQUEST_NOTIFICATIONS);
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        pushPermissions();
    }

    private void pushPermissions() {
        Hub.permissions(filesAccess(), notificationsAllowed());
    }
}
