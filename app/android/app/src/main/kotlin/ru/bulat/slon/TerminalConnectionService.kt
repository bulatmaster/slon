package ru.bulat.slon

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.IBinder

class TerminalConnectionService : Service() {
    companion object {
        const val ACTION_STOP = "ru.bulat.slon.STOP_CONNECTION_SERVICE"
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        val channelId = "terminal_connection"
        val notification = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(channelId, "Соединение с терминалом", NotificationManager.IMPORTANCE_LOW),
            )
            Notification.Builder(this, channelId)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this).setPriority(Notification.PRIORITY_LOW)
        }
        val openSlon = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        }
        startForeground(
            1,
            notification.setSmallIcon(R.drawable.ic_terminal_notification)
                .setContentTitle("SLON")
                .setContentText("Терминал подключён")
                .setOngoing(true)
                .setContentIntent(PendingIntent.getActivity(this, 0, openSlon, PendingIntent.FLAG_IMMUTABLE))
                .build(),
        )
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            // A later start can already be queued; do not stop that request.
            stopSelfResult(startId)
        }
        return START_NOT_STICKY
    }
}
