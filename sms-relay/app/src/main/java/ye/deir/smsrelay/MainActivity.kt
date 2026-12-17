package ye.deir.smsrelay
import android.content.Context
import android.os.Bundle
import android.widget.*
import androidx.appcompat.app.AppCompatActivity
import androidx.work.*
import java.util.concurrent.TimeUnit
class MainActivity:AppCompatActivity(){
 override fun onCreate(savedInstanceState:Bundle?){super.onCreate(savedInstanceState)
 val p=getSharedPreferences("relay",Context.MODE_PRIVATE)
 val box=LinearLayout(this).apply{orientation=1;setPadding(24,32,24,24)}
 box.addView(TextView(this).apply{text="SMS Relay";textSize=26f})
 box.addView(TextView(this).apply{text="خدمة ربط الرسائل المركزية بهاتفك"})
 val url=EditText(this).apply{hint="رابط الخادم HTTPS";setText(p.getString("url",""))}
 val token=EditText(this).apply{hint="رمز الجهاز";inputType=129;setText(p.getString("token",""))}
 val status=TextView(this).apply{text="الحالة: متوقف"}
 box.addView(url);box.addView(token);box.addView(status)
 box.addView(Button(this).apply{text="حفظ وتشغيل";setOnClickListener{
 val u=url.text.toString().trim().trimEnd('/');val t=token.text.toString().trim()
 if(!u.startsWith("https://")||t.length<24){Toast.makeText(this@MainActivity,"أدخل رابط HTTPS ورمزاً قوياً",Toast.LENGTH_LONG).show();return@setOnClickListener}
 p.edit().putString("url",u).putString("token",t).apply()
 val w=PeriodicWorkRequestBuilder<RelayWorker>(15,TimeUnit.MINUTES).setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()).build()
 WorkManager.getInstance(this@MainActivity).enqueueUniquePeriodicWork("sms-relay",ExistingPeriodicWorkPolicy.UPDATE,w);status.text="الحالة: المزامنة مجدولة"
 }})
 box.addView(Button(this).apply{text="إيقاف";setOnClickListener{WorkManager.getInstance(this@MainActivity).cancelUniqueWork("sms-relay");status.text="الحالة: متوقف"}})
 setContentView(ScrollView(this).apply{addView(box)})
 }
}