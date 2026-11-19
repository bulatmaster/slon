package ru.bulat.slon

import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "slon/platform")
            .setMethodCallHandler { call, result ->
                if (call.method == "supportDirectory") result.success(filesDir.absolutePath)
                else result.notImplemented()
            }
    }
}
