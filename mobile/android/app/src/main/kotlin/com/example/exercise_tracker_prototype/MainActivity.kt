package com.example.exercise_tracker_prototype

import android.content.Intent
import android.net.Uri
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "retrace/updates")
            .setMethodCallHandler { call, result ->
                val tag = call.arguments as? String
                if (call.method != "download" || tag == null ||
                    !Regex("v?[0-9]+[.][0-9]+[.][0-9]+").matches(tag)) {
                    result.notImplemented()
                    return@setMethodCallHandler
                }
                val url = "https://github.com/relzabari/ReTrace/releases/download/$tag/ReTrace.apk"
                try {
                    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                    result.success(null)
                } catch (error: android.content.ActivityNotFoundException) {
                    result.error("NO_BROWSER", "No browser available", null)
                }
            }
    }
}
