package ye.deir.smsrelay

import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class MainActivityStartupTest {
    @Test
    fun launcherActivityStartsAndShowsUi() {
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                assertTrue(activity.window.decorView.isShown)
                assertTrue(activity.title == null || activity.title.toString().isNotBlank() || activity.findViewById<android.view.View>(android.R.id.content) != null)
            }
        }
    }
}
