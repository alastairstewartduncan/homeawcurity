package com.homecamera.app

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * The thumbs up and down buttons on alert notifications ("Useful" / "Not useful"), and "Stop" on
 * an automatic response. The vote goes straight to the PC, which learns from it, and the
 * notification is replaced by a short answer.
 */
class RateReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        val app = context.applicationContext
        val id = intent.getIntExtra(EXTRA_NOTIFICATION, 0)
        val path: String
        val body: JSONObject
        when (intent.action) {
            ACTION_RATE -> {
                val alert = intent.getStringExtra(EXTRA_ALERT) ?: return
                val vote = intent.getStringExtra(EXTRA_VOTE) ?: return
                body = try { JSONObject(alert).put("vote", vote) } catch (_: Exception) { return }
                path = "/api/guard/vote"
            }
            ACTION_STOP -> {
                body = JSONObject()
                path = "/api/guard/response/stop"
            }
            else -> return
        }
        val pending = goAsync()
        Thread({
            try {
                val res = send(app, path, body)
                val said = if (intent.action == ACTION_STOP) {
                    val done = res.optJSONArray("done")
                    if (done != null && done.length() > 0) "Stopped: " + (0 until done.length()).joinToString(", ") { done.optString(it) }
                    else "Nothing to stop."
                } else res.optString("said", "Thanks, noted.")
                done(app, id, said)
            } catch (e: Exception) {
                Log.w(TAG, "Couldn't reach the PC", e)
                done(app, id, "Couldn't reach the PC, so that wasn't saved. Try again from the Smart tab.")
            } finally {
                pending.finish()
            }
        }, "rate").start()
    }

    private fun send(context: Context, path: String, body: JSONObject): JSONObject {
        val prefs = Prefs(context)
        if (prefs.paired) Remote.ensure(prefs)
        val conn = URL("${prefs.serverUrl}$path").openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 8_000
            conn.readTimeout = 15_000
            conn.setRequestProperty("Authorization", "Bearer ${prefs.token}")
            conn.setRequestProperty("Content-Type", "application/json")
            conn.doOutput = true
            conn.outputStream.use { it.write(body.toString().toByteArray()) }
            if (conn.responseCode != 200) throw IllegalStateException("HTTP ${conn.responseCode}")
            return JSONObject(conn.inputStream.bufferedReader().use { it.readText() })
        } finally {
            conn.disconnect()
        }
    }

    private fun done(context: Context, id: Int, text: String) {
        val n = NotificationCompat.Builder(context, MonitorService.CHANNEL_SMART)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle("A.S.D Home Security")
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .setSilent(true)
            .setTimeoutAfter(15_000)
            .setContentIntent(MonitorService.openApp(context, null))
            .build()
        try {
            NotificationManagerCompat.from(context).notify(id, n)
        } catch (_: SecurityException) {
        }
    }

    companion object {
        private const val TAG = "RateReceiver"
        const val ACTION_RATE = "com.homecamera.app.RATE"
        const val ACTION_STOP = "com.homecamera.app.STOP_RESPONSE"
        const val EXTRA_ALERT = "alert"
        const val EXTRA_VOTE = "vote"
        const val EXTRA_NOTIFICATION = "notification"
        private val KEEP = listOf("type", "camera", "camera_name", "time", "rule", "person", "hour",
            "kind", "vehicle_ref", "title")

        /** Only the parts of the alert the PC needs to know what was rated. */
        private fun slim(e: JSONObject): String {
            val o = JSONObject()
            for (k in KEEP) if (e.has(k) && !e.isNull(k)) o.put(k, e.get(k))
            return o.toString()
        }

        fun rate(context: Context, e: JSONObject, vote: String, notification: Int): PendingIntent =
            PendingIntent.getBroadcast(
                context, (notification.toString() + vote).hashCode(),
                Intent(context, RateReceiver::class.java)
                    .setAction(ACTION_RATE)
                    .putExtra(EXTRA_ALERT, slim(e))
                    .putExtra(EXTRA_VOTE, vote)
                    .putExtra(EXTRA_NOTIFICATION, notification),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )

        fun stop(context: Context, notification: Int): PendingIntent =
            PendingIntent.getBroadcast(
                context, ("stop$notification").hashCode(),
                Intent(context, RateReceiver::class.java)
                    .setAction(ACTION_STOP)
                    .putExtra(EXTRA_NOTIFICATION, notification),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )
    }
}
