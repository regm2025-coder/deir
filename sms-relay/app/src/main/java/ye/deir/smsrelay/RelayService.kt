package ye.deir.smsrelay

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.IBinder

class RelayService : Service() {
    override fun onCreate() {
        super.onCreate()
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "SMS Relay", NotificationManager.IMPORTANCE_LOW))
        startForeground(NOTIFICATION_ID, notification("العامل يعمل — لا توجد واجهة SMS مركزية جاهزة بعد"))
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    override fun onBind(intent: Intent?): IBinder? = null

    private fun notification(text: String): Notification = Notification.Builder(this, CHANNEL)
        .setSmallIcon(android.R.drawable.stat_notify_sync)
        .setContentTitle("SMS Relay")
        .setContentText(text)
        .setOngoing(true)
        .build()

    companion object {
        private const val CHANNEL = "sms-relay-worker"
        private const val NOTIFICATION_ID = 1001
    }
}
