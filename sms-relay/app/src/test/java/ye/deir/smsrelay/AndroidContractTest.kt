package ye.deir.smsrelay

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class AndroidContractTest {
    @Test fun manifestDeclaresLauncherAndForegroundService() {
        val manifest = File("src/main/AndroidManifest.xml").readText()
        assertTrue(manifest.contains("android.intent.action.MAIN"))
        assertTrue(manifest.contains("android.intent.category.LAUNCHER"))
        assertTrue(manifest.contains("android.permission.FOREGROUND_SERVICE"))
        assertTrue(manifest.contains("android.permission.RECEIVE_BOOT_COMPLETED"))
    }

    @Test fun appUsesExpectedApplicationIdAndTheme() {
        val gradle = File("build.gradle.kts").readText()
        val styles = File("src/main/res/values/styles.xml").readText()
        assertTrue(gradle.contains("applicationId = \"ye.deir.smsrelay\""))
        assertTrue(styles.contains("name=\"AppTheme\""))
    }
}
