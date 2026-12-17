package com.lanshare.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.graphics.drawable.Icon;
import android.os.Build;

/** The notifications shown while sharing or downloading, and when a download has finished. */
final class Notif {
    static final String CHANNEL_ACTIVE = "lanshare_active";
    static final String CHANNEL_DONE = "lanshare_done";
    static final int ID_SHARE = 1;
    static final int ID_DOWNLOAD = 2;
    static final int ID_RESULT = 3;

    private Notif() {
    }

    static void channels(Context context) {
        if (Build.VERSION.SDK_INT < 26) {
            return;
        }
        NotificationManager manager = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        NotificationChannel active = new NotificationChannel(CHANNEL_ACTIVE, "Sharing and downloading",
                NotificationManager.IMPORTANCE_LOW);
        active.setDescription("Shown while LanShare is sharing or downloading, so Android keeps it running.");
        active.setShowBadge(false);
        manager.createNotificationChannel(active);
        NotificationChannel done = new NotificationChannel(CHANNEL_DONE, "Finished downloads",
                NotificationManager.IMPORTANCE_DEFAULT);
        done.setSound(null, null);
        done.setShowBadge(false);
        manager.createNotificationChannel(done);
    }

    static Notification.Builder builder(Context context, String channel) {
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(context, channel)
                : new Notification.Builder(context);
        builder.setSmallIcon(R.drawable.ic_stat);
        builder.setContentIntent(openApp(context));
        builder.setShowWhen(false);
        return builder;
    }

    static PendingIntent openApp(Context context) {
        Intent intent = new Intent(context, MainActivity.class);
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        return PendingIntent.getActivity(context, 0, intent, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    static Notification.Action action(Context context, String title, Class<?> service, String action) {
        Intent intent = new Intent(context, service);
        intent.setAction(action);
        PendingIntent pending = PendingIntent.getService(context, 0, intent,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Action.Builder(Icon.createWithResource(context, R.drawable.ic_stat), title, pending).build();
    }

    static void notify(Context context, int id, Notification notification) {
        NotificationManager manager = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager != null) {
            manager.notify(id, notification);
        }
    }

    static void cancel(Context context, int id) {
        NotificationManager manager = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager != null) {
            manager.cancel(id);
        }
    }
}
