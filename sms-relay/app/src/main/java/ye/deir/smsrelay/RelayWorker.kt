package ye.deir.smsrelay
import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import okhttp3.OkHttpClient
import okhttp3.Request
import java.util.concurrent.TimeUnit
class RelayWorker(ctx:Context,params:WorkerParameters):CoroutineWorker(ctx,params){
 private val client=OkHttpClient.Builder().callTimeout(20,TimeUnit.SECONDS).build()
 override suspend fun doWork():Result{
 val p=applicationContext.getSharedPreferences("relay",Context.MODE_PRIVATE)
 val base=p.getString("url",null)?:return Result.failure()
 val token=p.getString("token",null)?:return Result.failure()
 val req=Request.Builder().url("$base/api/sms/device/claim").header("Authorization","Bearer $token").get().build()
 return try{client.newCall(req).execute().use{r->if(r.isSuccessful)Result.success() else if(r.code==429||r.code>=500)Result.retry() else Result.failure()}}catch(_:Exception){Result.retry()}
 }
}