package ru.bulat.slon

import android.Manifest
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.view.inputmethod.InputMethodManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.ByteArrayOutputStream

class MainActivity : FlutterActivity() {
    private var pendingImage: MethodChannel.Result? = null
    private val dictation by lazy { DictationRecorder(this) }
    private var pendingMicPermission: MethodChannel.Result? = null
    private val micPermissionRequest = 82
    private var connectionServiceRequested = false

    private fun updateConnectionService(keepAlive: Boolean) {
        if (connectionServiceRequested == keepAlive) return
        val service = Intent(this, TerminalConnectionService::class.java).apply {
            if (!keepAlive) action = TerminalConnectionService.ACTION_STOP
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            startForegroundService(service)
        } else {
            startService(service)
        }
        connectionServiceRequested = keepAlive
    }

    private fun dictationCall(result: MethodChannel.Result, action: () -> Any?) {
        try {
            result.success(action())
        } catch (error: Exception) {
            result.error("dictation", error.message, null)
        }
    }

    private fun startDictation(result: MethodChannel.Result) {
        val permission = Manifest.permission.RECORD_AUDIO
        if (checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED) {
            dictationCall(result) { dictation.start(); null }
        } else if (pendingMicPermission == null) {
            pendingMicPermission = result
            requestPermissions(arrayOf(permission), micPermissionRequest)
        } else {
            result.error("permission", "Микрофон ещё не разрешён", null)
        }
    }

    private fun readImage(uri: Uri, result: MethodChannel.Result) {
        Thread {
            try {
                val raw = contentResolver.openInputStream(uri)!!.use { it.readNBytes(20 * 1024 * 1024 + 1) }
                require(raw.size <= 20 * 1024 * 1024) { "Изображение больше 20 МБ" }
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(raw, 0, raw.size, bounds)
                require(bounds.outWidth > 0 && bounds.outHeight > 0) { "Не удалось прочитать изображение" }
                val options = BitmapFactory.Options().apply { inSampleSize = 1 }
                while (maxOf(bounds.outWidth, bounds.outHeight) / options.inSampleSize > 2048) options.inSampleSize *= 2
                val bitmap = BitmapFactory.decodeByteArray(raw, 0, raw.size, options)
                    ?: error("Не удалось открыть изображение")
                val output = ByteArrayOutputStream()
                bitmap.compress(Bitmap.CompressFormat.PNG, 100, output)
                bitmap.recycle()
                val png = output.toByteArray()
                require(png.size <= 20 * 1024 * 1024) { "Изображение больше 20 МБ" }
                runOnUiThread { result.success(png) }
            } catch (e: Exception) {
                runOnUiThread { result.error("image", e.message, null) }
            }
        }.start()
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "slon/platform")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "keepConnectionInBackground" -> {
                        try {
                            updateConnectionService(call.arguments == true)
                            result.success(null)
                        } catch (e: IllegalStateException) {
                            result.error("connectionService", e.message, null)
                        }
                    }
                    "isRussianKeyboard" -> {
                        val subtype = getSystemService(InputMethodManager::class.java)?.currentInputMethodSubtype
                        @Suppress("DEPRECATION")
                        val language = subtype?.languageTag?.ifEmpty { subtype.locale }
                        result.success(language?.substringBefore('-')?.substringBefore('_') == "ru")
                    }
                    "openUrl" -> {
                        try {
                            val uri = Uri.parse(call.arguments as String)
                            require(uri.scheme == "https" || uri.scheme == "http")
                            startActivity(Intent(Intent.ACTION_VIEW, uri))
                            result.success(null)
                        } catch (e: Exception) { result.error("url", "Не удалось открыть ссылку", null) }
                    }
                    "supportDirectory" -> result.success(filesDir.absolutePath)
                    "startDictation" -> startDictation(result)
                    "stopDictation" -> dictationCall(result) { dictation.stop() }
                    "pendingDictationPath" -> result.success(dictation.pendingPath)
                    "discardDictation" -> dictationCall(result) { dictation.discard(); null }
                    "clipboardImage" -> {
                        val clip = (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager).primaryClip
                        val uri = if (clip != null && clip.itemCount > 0) clip.getItemAt(0).uri else null
                        if (uri == null) result.success(null) else readImage(uri, result)
                    }
                    "pickImage" -> {
                        if (pendingImage != null) result.error("busy", "Выбор уже открыт", null)
                        else {
                            pendingImage = result
                            try {
                                startActivityForResult(Intent(Intent.ACTION_GET_CONTENT).apply {
                                    type = "image/*"
                                    addCategory(Intent.CATEGORY_OPENABLE)
                                }, 81)
                            } catch (e: Exception) {
                                pendingImage = null
                                result.error("image", e.message, null)
                            }
                        }
                    }
                    else -> result.notImplemented()
                }
            }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != 81) return
        val result = pendingImage ?: return
        pendingImage = null
        val uri = data?.data
        if (resultCode == RESULT_OK && uri != null) readImage(uri, result)
        else result.success(null)
    }

    override fun onRequestPermissionsResult(
        requestCode: Int, permissions: Array<out String>, grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode != micPermissionRequest) return
        val result = pendingMicPermission ?: return
        pendingMicPermission = null
        if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
            dictationCall(result) { dictation.start(); null }
        } else {
            result.error("permission", "Разреши доступ к микрофону в настройках SLON", null)
        }
    }

    override fun onDestroy() {
        runCatching { dictation.stop() }
        runCatching { updateConnectionService(false) }
        super.onDestroy()
    }
}
