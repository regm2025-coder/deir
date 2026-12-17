package ye.deir.smsrelay

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED &&
            context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).contains(MainActivity.KEY_URL)
        ) {
            ContextCompat.startForegroundService(context, Intent(context, RelayService::class.java))
        }
    }
}
