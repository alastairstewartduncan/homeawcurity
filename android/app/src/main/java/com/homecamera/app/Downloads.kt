package com.homecamera.app

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.webkit.CookieManager
import android.widget.Toast
import androidx.core.content.FileProvider
import java.io.File
import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.URL

/**
 * Saves a recording from the PC into Downloads. Used instead of Android's download manager
 * when the phone is set up for away access, because the download manager runs outside the
 * app and wouldn't accept the PC's own certificate.
 */
object Downloads {
    fun save(context: Context, prefs: Prefs, url: String, name: String, mime: String?) {
        val app = context.applicationContext
        Thread {
            val message = try {
                val conn = URL(url).openConnection() as HttpURLConnection
                conn.setRequestProperty("Authorization", "Bearer ${prefs.token}")
                CookieManager.getInstance().getCookie(url)?.let { conn.setRequestProperty("Cookie", it) }
                conn.connectTimeout = 15_000
                conn.readTimeout = 60_000
                try {
                    if (conn.responseCode != 200) throw IllegalStateException("the PC answered ${conn.responseCode}")
                    val where = conn.inputStream.use { input -> write(app, name, mime ?: "application/octet-stream") { input.copyTo(it, 64 * 1024) } }
                    "Saved $name to $where"
                } finally {
                    conn.disconnect()
                }
            } catch (e: Exception) {
                "Couldn't download $name: ${e.message}"
            }
            Handler(Looper.getMainLooper()).post { Toast.makeText(app, message, Toast.LENGTH_LONG).show() }
        }.start()
    }

    /**
     * Fetches a file the PC makes on request (an evidence zip) and opens Android's share sheet
     * with it, so it can go by email, WhatsApp, Drive or Save to Files. The copy is kept in the
     * app's cache (old ones are cleared each time), so nothing is left in your Downloads.
     */
    fun share(activity: android.app.Activity, prefs: Prefs, url: String) {
        val app = activity.applicationContext
        Thread {
            val dir = File(app.cacheDir, "shared").apply { mkdirs() }
            dir.listFiles()?.forEach { it.delete() }
            val problem = try {
                val conn = URL(url).openConnection() as HttpURLConnection
                conn.setRequestProperty("Authorization", "Bearer ${prefs.token}")
                CookieManager.getInstance().getCookie(url)?.let { conn.setRequestProperty("Cookie", it) }
                conn.connectTimeout = 15_000
                conn.readTimeout = 180_000      // the PC makes the zip before it starts sending
                try {
                    if (conn.responseCode != 200) {
                        throw IllegalStateException(if (conn.responseCode == 404) "it has been deleted" else "the PC answered ${conn.responseCode}")
                    }
                    val name = fileName(conn.getHeaderField("Content-Disposition")) ?: "Evidence.zip"
                    val file = File(dir, name)
                    conn.inputStream.use { input -> file.outputStream().use { input.copyTo(it, 64 * 1024) } }
                    val uri = FileProvider.getUriForFile(app, "${app.packageName}.files", file)
                    val send = Intent(Intent.ACTION_SEND).apply {
                        type = conn.contentType?.substringBefore(';') ?: "application/zip"
                        putExtra(Intent.EXTRA_STREAM, uri)
                        putExtra(Intent.EXTRA_SUBJECT, name.removeSuffix(".zip").replace('-', ' '))
                        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    }
                    Handler(Looper.getMainLooper()).post {
                        activity.startActivity(Intent.createChooser(send, "Share evidence"))
                    }
                    null
                } finally {
                    conn.disconnect()
                }
            } catch (e: Exception) {
                "Couldn't make the evidence zip: ${e.message}"
            }
            if (problem != null) {
                Handler(Looper.getMainLooper()).post { Toast.makeText(app, problem, Toast.LENGTH_LONG).show() }
            }
        }.start()
    }

    /** The file name from a Content-Disposition header, kept to plain characters. */
    private fun fileName(header: String?): String? {
        val m = Regex("filename=\"?([^\";]+)").find(header ?: return null) ?: return null
        return m.groupValues[1].replace(Regex("[^A-Za-z0-9._-]"), "-").takeIf { it.isNotBlank() }
    }

    private fun write(context: Context, name: String, mime: String, copy: (OutputStream) -> Unit): String {
        if (Build.VERSION.SDK_INT >= 29) {
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, name)
                put(MediaStore.Downloads.MIME_TYPE, mime)
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val resolver = context.contentResolver
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: throw IllegalStateException("no room in Downloads")
            try {
                resolver.openOutputStream(uri)?.use(copy) ?: throw IllegalStateException("couldn't write")
                values.clear()
                values.put(MediaStore.Downloads.IS_PENDING, 0)
                resolver.update(uri, values, null, null)
            } catch (e: Exception) {
                resolver.delete(uri, null, null)
                throw e
            }
            return "Downloads"
        }
        // Android 8 and 9: the app's own Downloads folder, which needs no permission.
        val dir = context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: context.filesDir
        val file = File(dir, name)
        file.outputStream().use(copy)
        return file.absolutePath
    }
}
