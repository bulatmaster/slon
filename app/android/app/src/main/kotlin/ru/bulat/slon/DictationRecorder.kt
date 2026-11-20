package ru.bulat.slon

import android.content.Context
import android.media.MediaRecorder
import android.os.Build
import java.io.File

internal class DictationRecorder(private val context: Context) {
    private val active = File(context.filesDir, "dictation-active.m4a")
    private val pending = File(context.filesDir, "dictation-pending.m4a")
    private var recorder: MediaRecorder? = null

    val pendingPath: String?
        get() = pending.takeIf { it.isFile }?.absolutePath

    @Suppress("DEPRECATION")
    fun start() {
        check(recorder == null) { "Запись уже идёт" }
        check(pendingPath == null) { "Сначала обработай сохранённую запись" }
        val media = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            MediaRecorder(context)
        } else {
            MediaRecorder()
        }
        try {
            media.setAudioSource(MediaRecorder.AudioSource.MIC)
            media.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            media.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            media.setAudioChannels(1)
            media.setAudioSamplingRate(16000)
            media.setAudioEncodingBitRate(48000)
            media.setOutputFile(active.absolutePath)
            media.prepare()
            media.start()
            recorder = media
        } catch (error: Exception) {
            media.release()
            active.delete()
            throw error
        }
    }

    fun stop(): Boolean {
        val media = recorder ?: return pendingPath != null
        recorder = null
        try {
            media.stop()
        } catch (error: RuntimeException) {
            active.delete()
            return false
        } finally {
            media.release()
        }
        check(active.renameTo(pending)) { "Не удалось сохранить запись" }
        return true
    }

    fun discard() {
        check(!pending.exists() || pending.delete()) { "Не удалось удалить запись" }
    }
}
