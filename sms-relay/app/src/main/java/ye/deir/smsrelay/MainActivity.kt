package ye.deir.smsrelay

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat

class MainActivity : AppCompatActivity() {
    private lateinit var secureStore: SecureStore
    private lateinit var status: TextView
    private lateinit var serverUrl: EditText
    private lateinit var deviceToken: EditText

    private val notificationPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        secureStore = SecureStore(this)
        render()
    }

    private fun render() {
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.RIGHT
            layoutDirection = LinearLayout.LAYOUT_DIRECTION_RTL
            setPadding(32, 40, 32, 32)
        }
        root.addView(TextView(this).apply { text = "SMS Relay"; textSize = 28f })
        root.addView(TextView(this).apply {
            text = "ترحيل الرسائل من الخادم إلى هاتف يمن موبايل"
            textSize = 16f
        })
        serverUrl = EditText(this).apply {
            hint = "رابط الخادم HTTPS"
            setText(prefs.getString(KEY_URL, ""))
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
        }
        deviceToken = EditText(this).apply {
            hint = "رمز الجهاز"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setText(secureStore.get(KEY_TOKEN))
        }
        status = TextView(this).apply {
            text = "الحالة: متوقف\nلا توجد واجهات SMS مركزية منفذة في الخادم حالياً"
            textSize = 15f
        }
        root.addView(serverUrl)
        root.addView(deviceToken)
        root.addView(status)
        root.addView(Button(this).apply {
            text = "حفظ وتشغيل العامل"
            setOnClickListener { startRelay() }
        })
        root.addView(Button(this).apply {
            text = "إيقاف العامل"
            setOnClickListener {
                stopService(Intent(this@MainActivity, RelayService::class.java))
                status.text = "الحالة: متوقف"
            }
        })
        root.addView(Button(this).apply {
            text = "فتح إعدادات البطارية"
            setOnClickListener { startActivity(Intent(android.provider.Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
        })
        setContentView(ScrollView(this).apply { addView(root) })
    }

    private fun startRelay() {
        val url = serverUrl.text.toString().trim().trimEnd('/')
        val token = deviceToken.text.toString().trim()
        if (!url.startsWith("https://") || token.length < 24) {
            Toast.makeText(this, "أدخل رابط HTTPS ورمز جهاز بطول 24 محرفاً على الأقل", Toast.LENGTH_LONG).show()
            return
        }
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(KEY_URL, url).apply()
        secureStore.put(KEY_TOKEN, token)
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        ContextCompat.startForegroundService(this, Intent(this, RelayService::class.java))
        status.text = "الحالة: العامل يعمل في الخلفية\nآخر مزامنة: لم تبدأ بعد"
    }

    companion object {
        const val PREFS = "relay"
        const val KEY_URL = "url"
        const val KEY_TOKEN = "token"
    }
}
