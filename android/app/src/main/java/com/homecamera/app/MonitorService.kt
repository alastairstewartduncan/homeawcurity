package com.homecamera.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Keeps a connection open to the recorder's event stream and shows a notification,
 * with a snapshot, whenever a recording starts or a person is seen.
 */
class MonitorService : Service() {

    @Volatile private var running = false
    private var worker: Thread? = null
    @Volatile private var connection: HttpURLConnection? = null
    /** Last time the PC answered, and whether we've warned that it can't be reached. */
    @Volatile private var lastContact = System.currentTimeMillis()
    @Volatile private var warnedUnreachable = false

    override fun onBind(intent: Intent?): IBinder? = null

    /** Wi-Fi to mobile data or back: reconnect, choosing the home or away address again. */
    private val networkWatch = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) = switchedNetwork()
        override fun onLost(network: Network) = switchedNetwork()
    }
    @Volatile private var lastNetwork: Network? = null

    private fun switchedNetwork() {
        val now = try { getSystemService(ConnectivityManager::class.java).activeNetwork } catch (_: Exception) { null }
        if (now == lastNetwork) return
        lastNetwork = now
        Remote.forget()
        // On mobile data now: if the circle's "left" was put off while on the Wi-Fi, it counts now.
        if (now != null && !Remote.onLocalNetwork(this)) HomePresence.offHomeNetwork(this)
        if (Prefs(this).paired) Thread { connection?.disconnect() }.start()
    }

    override fun onCreate() {
        super.onCreate()
        createChannels(this)
        try {
            val cm = getSystemService(ConnectivityManager::class.java)
            lastNetwork = cm.activeNetwork
            cm.registerDefaultNetworkCallback(networkWatch)
        } catch (_: Exception) {
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        val ongoing = ongoingNotification()
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(ID_SERVICE, ongoing, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(ID_SERVICE, ongoing)
        }
        if (!running) {
            running = true
            worker = Thread(::loop, "events").also { it.start() }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        try {
            getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(networkWatch)
        } catch (_: Exception) {
        }
        running = false
        connection?.disconnect()
        worker?.interrupt()
        super.onDestroy()
    }

    private fun ongoingNotification(): Notification {
        val text = Prefs(this).presenceText
        return NotificationCompat.Builder(this, CHANNEL_SERVICE)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle("Watching for alerts")
            .setContentText(text.ifEmpty { "You'll be told when the camera records something" })
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .setContentIntent(openApp(this, null))
            .build()
    }

    private fun loop() {
        var backoff = 2_000L
        while (running) {
            val prefs = Prefs(this)
            if (prefs.serverUrl.isEmpty() || prefs.token.isEmpty()) {
                stopSelf()
                return
            }
            // Set up for away access: pick the home or the away address first.
            if (prefs.paired) Remote.ensure(prefs)
            if (prefs.serverUrl.isEmpty() || prefs.token.isEmpty()) continue
            try {
                val url = URL("${prefs.serverUrl}/api/events?since=${prefs.lastEventId}")
                val conn = (url.openConnection() as HttpURLConnection).apply {
                    setRequestProperty("Authorization", "Bearer ${prefs.token}")
                    setRequestProperty("Accept", "text/event-stream")
                    connectTimeout = 15_000
                    readTimeout = 60_000 // the server sends a keep-alive every 20 s
                }
                connection = conn
                if (prefs.paired && conn.responseCode == 404) {
                    // The PC may have removed this phone: checking again finds out (and unpairs).
                    Remote.choose(prefs)
                    throw IllegalStateException("The PC didn't accept this phone's key")
                }
                if (conn.responseCode == 401) {
                    showSignedOut()
                    prefs.token = ""
                    stopSelf()
                    return
                }
                if (conn.responseCode != 200) throw IllegalStateException("HTTP ${conn.responseCode}")
                backoff = 2_000L
                reachedPc()
                Updater.backgroundCheck(applicationContext)
                BufferedReader(InputStreamReader(conn.inputStream)).use { reader ->
                    val data = StringBuilder()
                    while (running) {
                        val line = reader.readLine() ?: break
                        lastContact = System.currentTimeMillis() // includes the keep-alive every 20 s
                        prefs.sawPc()
                        when {
                            line.startsWith("data:") -> data.append(line.substring(5).trim())
                            line.isEmpty() && data.isNotEmpty() -> {
                                handle(JSONObject(data.toString()))
                                data.clear()
                            }
                        }
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "Event stream: ${e.message}")
                Remote.forget()
            } finally {
                connection?.disconnect()
                connection = null
            }
            if (!running) return
            checkUnreachable()
            try {
                Thread.sleep(backoff)
            } catch (_: InterruptedException) {
                return
            }
            backoff = (backoff * 2).coerceAtMost(60_000L)
        }
    }

    private fun handle(e: JSONObject) {
        val prefs = Prefs(this)
        val seq = e.optLong("seq", 0)
        // Remember where we got to, so alerts missed while reconnecting are caught up.
        if (seq > 0) prefs.lastEventId = seq
        val type = e.optString("type")
        if (type == "health") {
            handleHealth(e)
            return
        }
        if (type == "presence") {
            prefs.presenceText = presenceLine(e)
            notify(ID_SERVICE, ongoingNotification())
            CameraWidget.presence(this, e.optString("where"), e.optString("alerts"))
            return
        }
        if (type == "ai_alert") {
            handleAiAlert(prefs, e)
            return
        }
        if (type == "ai_digest") {
            handleDigest(prefs, e)
            return
        }
        if (type == "night_summary") {
            handleNightSummary(prefs, e)
            return
        }
        if (type == "weekly_report") {
            handleWeeklyReport(e)
            return
        }
        if (type == "monthly_report") {
            handleMonthlyReport(e)
            return
        }
        if (type == "fridge_note") {
            handleFridgeNote(e)
            return
        }
        if (type == "area_note") {
            handleAreaNote(e)
            return
        }
        if (e.optBoolean("smart")) {
            handleSmart(prefs, e)
            return
        }
        if (type != "clip_started" && type != "person") return
        // Home and away: the PC says whether to alert (someone's home, so it's held back).
        if (e.has("alert") && !e.optBoolean("alert", true)) return
        val clip = e.optString("clip")
        val cam = e.optString("camera_name", e.optString("camera"))
        val person = type == "person" || e.optBoolean("person")
        val time = try {
            val t = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.UK).parse(e.optString("time"))
            SimpleDateFormat("HH:mm", Locale.UK).format(t ?: Date())
        } catch (_: Exception) {
            SimpleDateFormat("HH:mm", Locale.UK).format(Date())
        }
        val picture = fetchThumb(prefs, clip)
        // Part of an event story: one notification for the whole visit, updated as it goes.
        val storyTitle = e.optString("story_title")
        CameraWidget.alert(this, if (person) "Person at $cam" else "Movement at $cam", clip, picture)
        val n = NotificationCompat.Builder(this, if (person) CHANNEL_PERSON else CHANNEL_MOTION)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle(storyTitle.ifEmpty { if (person) "$cam: person seen" else "$cam: movement" })
            .setContentText((if (storyTitle.isNotEmpty()) "$cam at $time. Tap to watch." else "Recording started at $time. Tap to watch.") +
                (if (e.optBoolean("windy") && !person) " " + e.optString("windy_note", "Windy: could be plants moving.") else ""))
            .setAutoCancel(true)
            .setOnlyAlertOnce(e.optBoolean("story_quiet"))
            .setWhen(System.currentTimeMillis())
            .setCategory(NotificationCompat.CATEGORY_EVENT)
            .setPriority(if (person) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
            .setContentIntent(openApp(this, clip))
        if (picture != null) {
            n.setLargeIcon(picture)
            n.setStyle(NotificationCompat.BigPictureStyle().bigPicture(picture).bigLargeIcon(null as Bitmap?))
        }
        // Thumbs up and down: the PC holds back alerts marked "not useful" a few times.
        val id = storyId(e) ?: clip.hashCode()
        n.addAction(0, "👍 Useful", RateReceiver.rate(this, e, "up", id))
        n.addAction(0, "👎 Not useful", RateReceiver.rate(this, e, "down", id))
        notify(id, n.build())
    }

    /** The notification id shared by every alert in one event story (stories.py), or null. */
    private fun storyId(e: JSONObject): Int? {
        val story = e.optString("story")
        return if (story.isEmpty()) null else ("story$story").hashCode()
    }

    private fun presenceLine(e: JSONObject): String {
        val where = if (e.optString("where") == "home") "Home" else "Away"
        val alerts = when (e.optString("alerts")) {
            "all" -> "alerts on"
            "people" -> "alerts for people only"
            else -> "motion alerts paused"
        }
        return "$where: $alerts"
    }

    /** Camera offline or tampered with, disk nearly full, recording failed, and when each is fixed. */
    /** The Beer Fridge app (fridgeapp.py): beer o'clock, the beers are ready, last orders... */
    private fun handleFridgeNote(e: JSONObject) {
        val title = e.optString("title").ifEmpty { "Beer fridge" }
        val message = e.optString("message")
        val n = NotificationCompat.Builder(this, CHANNEL_FRIDGE)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle(title)
            .setContentText(message)
            .setStyle(NotificationCompat.BigTextStyle().bigText(message))
            .setAutoCancel(true)
            .setWhen(System.currentTimeMillis())
            .setCategory(NotificationCompat.CATEGORY_RECOMMENDATION)
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .setContentIntent(openApp(this, "fridge:alerts"))
        notify(("fridge:" + e.optString("kind") + ":" + e.optString("time")).hashCode(), n.build())
    }

    /** Your area (area.py): a monthly crime heads-up, or frost likely tonight. */
    private fun handleAreaNote(e: JSONObject) {
        val title = e.optString("title").ifEmpty { "Your area" }
        val message = e.optString("message")
        val n = NotificationCompat.Builder(this, CHANNEL_HEALTH)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle(title)
            .setContentText(message)
            .setStyle(NotificationCompat.BigTextStyle().bigText(message))
            .setAutoCancel(true)
            .setWhen(System.currentTimeMillis())
            .setCategory(NotificationCompat.CATEGORY_RECOMMENDATION)
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .setContentIntent(openApp(this, null))
        notify(("area:" + e.optString("kind") + ":" + e.optString("time")).hashCode(), n.build())
    }

    private fun handleHealth(e: JSONObject) {
        val id = ("health:" + e.optString("key")).hashCode()
        when (e.optString("state")) {
            "cleared" -> {
                NotificationManagerCompat.from(this).cancel(id)
                return
            }
            "problem", "ok" -> {}
            else -> return
        }
        val problem = e.optString("state") == "problem"
        val title = e.optString("title").ifEmpty { "A.S.D Home Security" }
        val message = e.optString("message")
        val n = NotificationCompat.Builder(this, CHANNEL_HEALTH)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle(title)
            .setContentText(message)
            .setStyle(NotificationCompat.BigTextStyle().bigText(message))
            .setAutoCancel(true)
            .setWhen(System.currentTimeMillis())
            .setCategory(if (problem) NotificationCompat.CATEGORY_ERROR else NotificationCompat.CATEGORY_STATUS)
            .setPriority(if (problem) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_LOW)
            .setSilent(!problem)
            .setContentIntent(openApp(this, if (e.optString("kind").startsWith("room_")) "climate" else null))
        // Tamper alerts come with a before and after picture.
        val path = e.optString("picture")
        val picture = if (problem && path.startsWith("/")) fetchPicture(Prefs(this), path) else null
        if (picture != null) {
            n.setLargeIcon(picture)
            n.setStyle(NotificationCompat.BigPictureStyle().bigPicture(picture).bigLargeIcon(null as Bitmap?)
                .setSummaryText(message))
        }
        notify(id, n.build())
    }

    /** The PC answered: clear any "can't reach" warning and catch up on home/away. */
    private fun reachedPc() {
        lastContact = System.currentTimeMillis()
        val p = Prefs(this)
        p.sawPc()
        // Not set up for away: the home address only answers on the home Wi-Fi, so this phone is home.
        if (!p.paired && HomePresence.isHomeAddress(p.serverUrl) && Remote.onLocalNetwork(this)) {
            HomePresence.onHomeNetwork(this)
        }
        HomePresence.sendIfDue(this)
        if (warnedUnreachable) {
            warnedUnreachable = false
            val n = NotificationCompat.Builder(this, CHANNEL_UNREACHABLE)
                .setSmallIcon(R.drawable.ic_stat_camera)
                .setContentTitle("A.S.D Home Security PC is back")
                .setContentText("Your phone can reach the recorder again.")
                .setAutoCancel(true)
                .setSilent(true)
                .setTimeoutAfter(6 * 3600_000L)
                .setContentIntent(openApp(this, null))
                .build()
            notify(ID_UNREACHABLE, n)
        }
    }

    /**
     * The PC can't send anything when it's off or has lost its internet, so the phone warns by
     * itself. Only when the phone itself is online, so a flat signal doesn't set it off.
     */
    private fun checkUnreachable() {
        if (warnedUnreachable) return
        if (System.currentTimeMillis() - lastContact < UNREACHABLE_MS) return
        if (!phoneOnline()) return
        warnedUnreachable = true
        val mins = (System.currentTimeMillis() - lastContact) / 60_000
        val text = "Your phone hasn't been able to reach A.S.D Home Security for $mins minutes, so recordings " +
            "and alerts may have stopped. The PC may be off, asleep or without internet, or there may " +
            "have been a power cut."
        val n = NotificationCompat.Builder(this, CHANNEL_UNREACHABLE)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle("Can't reach A.S.D Home Security")
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_ERROR)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setContentIntent(openApp(this, null))
            .build()
        notify(ID_UNREACHABLE, n)
    }

    private fun phoneOnline(): Boolean = try {
        val cm = getSystemService(ConnectivityManager::class.java)
        val caps = cm.getNetworkCapabilities(cm.activeNetwork)
        caps != null && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
    } catch (_: Exception) {
        false
    }

    /** An AI agent on the PC decided this is worth telling the owner about. */
    private fun handleAiAlert(prefs: Prefs, e: JSONObject) {
        val cam = e.optString("camera_name", e.optString("camera"))
        val agent = e.optString("agent_name", "AI agent")
        val message = e.optString("message").ifEmpty { e.optString("summary") }
        val clip = e.optString("clip")
        val run = e.optString("run")
        val picture = if (run.isNotEmpty()) fetchPicture(prefs, "/api/ai/runs/$run/picture.jpg") else null
        CameraWidget.alert(this, "$cam: $message", clip.ifEmpty { null }, picture)
        val n = NotificationCompat.Builder(this, CHANNEL_AI)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle("$cam: $message")
            .setContentText(e.optString("summary").ifEmpty { agent })
            .setSubText(agent)
            .setAutoCancel(true)
            .setWhen(System.currentTimeMillis())
            .setCategory(NotificationCompat.CATEGORY_EVENT)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setContentIntent(openApp(this, clip.ifEmpty { null }))
        if (picture != null) {
            n.setLargeIcon(picture)
            n.setStyle(NotificationCompat.BigPictureStyle().bigPicture(picture).bigLargeIcon(null as Bitmap?)
                .setSummaryText(message))
        } else {
            n.setStyle(NotificationCompat.BigTextStyle().bigText(e.optString("summary").ifEmpty { message }))
        }
        notify(("ai$run").hashCode(), n.build())
    }

    /**
     * Smart alerts from the PC: a stranger, an unknown vehicle, a parcel left or taken, someone
     * loitering or crossing a line, or a question ("Is this Sarah?") with Yes and No buttons.
     * The PC decides whether to alert (family and home/away).
     */
    private fun handleSmart(prefs: Prefs, e: JSONObject) {
        if (e.has("alert") && !e.optBoolean("alert", true)) return
        // In an event story, the story so far ("A courier left a parcel and drove off") replaces
        // the separate alerts, in one notification.
        val title = e.optString("story_title").ifEmpty { e.optString("title") }
            .ifEmpty { e.optString("camera_name", "A.S.D Home Security") }
        val message = e.optString("story_text").ifEmpty { e.optString("message") }
        val clip = e.optString("clip")
        val target = e.optString("open").ifEmpty { clip }
        val path = e.optString("picture")
        val picture = if (path.startsWith("/")) fetchPicture(prefs, path) else fetchThumb(prefs, clip)
        CameraWidget.alert(this, if (message.isNotEmpty()) "$title: $message" else title, clip.ifEmpty { null }, picture)
        val n = NotificationCompat.Builder(this, CHANNEL_SMART)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle(title)
            .setContentText(message)
            .setAutoCancel(true)
            .setWhen(System.currentTimeMillis())
            .setCategory(NotificationCompat.CATEGORY_EVENT)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setOnlyAlertOnce(e.optBoolean("story_quiet"))
            .setContentIntent(openApp(this, target.ifEmpty { null }))
        if (e.optString("type") == "evening_summary") n.setSubText("Evening summary")
        if (picture != null) {
            n.setLargeIcon(picture)
            n.setStyle(NotificationCompat.BigPictureStyle().bigPicture(picture).bigLargeIcon(null as Bitmap?)
                .setSummaryText(message))
        } else {
            n.setStyle(NotificationCompat.BigTextStyle().bigText(message))
        }
        val id = storyId(e) ?: ("smart" + e.optLong("seq")).hashCode()
        val question = e.optString("question")
        if (e.optString("type") == "who_is_this" && question.isNotEmpty()) {
            // "Is this Sarah?": answer from the notification, and the PC learns from it.
            val name = e.optString("person_name", "them")
            n.addAction(0, "Yes, it's $name", QuestionReceiver.answer(this, question, "yes", id))
            n.addAction(0, "No", QuestionReceiver.answer(this, question, "no", id))
            n.addAction(0, "Someone else", openApp(this, "smart=questions"))
            n.setContentIntent(openApp(this, "smart=questions"))
            n.setAutoCancel(false)
        } else if (e.optString("type") == "auto_response") {
            // Done by itself while you're away: Stop switches the light off and the camera back.
            if (!e.optBoolean("test")) n.addAction(0, "Stop", RateReceiver.stop(this, id))
            n.addAction(0, "Watch", openApp(this, clip.ifEmpty { null }))
        } else {
            // Thumbs up and down: "not useful" a few times and the PC holds these back;
            // on an unusual-time alert it means "this is normal".
            val normal = e.optString("type") in listOf("unusual", "lingering", "repeat_vehicle")
            n.addAction(0, "👍 Useful", RateReceiver.rate(this, e, "up", id))
            n.addAction(0, if (normal) "👎 This is normal" else "👎 Not useful", RateReceiver.rate(this, e, "down", id))
        }
        notify(id, n.build())
    }

    /** The morning summary of last night's recordings. */
    private fun handleDigest(prefs: Prefs, e: JSONObject) {
        val text = e.optString("text")
        val lines = text.split("\n", limit = 2)
        val clip = e.optString("clip")
        val picture = fetchThumb(prefs, clip)
        val n = NotificationCompat.Builder(this, CHANNEL_AI)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle(lines[0])
            .setContentText(if (lines.size > 1) lines[1] else "Tap to see the recordings")
            .setSubText("Morning digest")
            .setAutoCancel(true)
            .setWhen(System.currentTimeMillis())
            .setContentIntent(openApp(this, clip.ifEmpty { null }))
        if (picture != null) n.setLargeIcon(picture)
        n.setStyle(NotificationCompat.BigTextStyle().bigText(text))
        notify(ID_DIGEST, n.build())
    }

    /** Each morning: the night's recordings as one short video. Tap to watch it. */
    private fun handleNightSummary(prefs: Prefs, e: JSONObject) {
        val date = e.optString("date")
        val count = e.optInt("count", 0)
        val picture = if (count > 0) fetchPicture(prefs, "/api/summaries/$date/picture.jpg") else null
        val n = NotificationCompat.Builder(this, CHANNEL_SUMMARY)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle(if (count > 0) "Your night in one short video" else "Quiet night")
            .setContentText(e.optString("text"))
            .setAutoCancel(true)
            .setWhen(System.currentTimeMillis())
            .setContentIntent(openApp(this, "summary=$date"))
        if (picture != null) {
            n.setLargeIcon(picture)
            n.setStyle(NotificationCompat.BigPictureStyle().bigPicture(picture).bigLargeIcon(null as Bitmap?)
                .setSummaryText(e.optString("text")))
        } else {
            n.setStyle(NotificationCompat.BigTextStyle().bigText(e.optString("text")))
        }
        notify(ID_SUMMARY, n.build())
    }

    /** Monday morning: last week in one line, for example "42 visitors, 3 strangers". Tap for the Stats tab. */
    /** The monthly PDF is ready: tap opens Stats, Download PDF saves it to Downloads. */
    private fun handleMonthlyReport(e: JSONObject) {
        val month = e.optString("month")
        if (!Regex("\\d{4}-\\d{2}").matches(month)) return
        val title = e.optString("title").ifEmpty { "Your monthly security report" }
        val text = e.optString("text")
        val n = NotificationCompat.Builder(this, CHANNEL_MONTHLY)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle(title)
            .setContentText(text)
            .setSubText("Monthly report")
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .setWhen(System.currentTimeMillis())
            .setContentIntent(openApp(this, "stats"))
            .addAction(0, "Download PDF", openApp(this, "report=$month"))
        notify(ID_MONTHLY, n.build())
    }

    private fun handleWeeklyReport(e: JSONObject) {
        val title = e.optString("title").ifEmpty { "Your week" }
        val text = e.optString("text")
        val n = NotificationCompat.Builder(this, CHANNEL_WEEKLY)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle(title)
            .setContentText(text)
            .setSubText("Weekly report")
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .setWhen(System.currentTimeMillis())
            .setContentIntent(openApp(this, "stats"))
        notify(ID_WEEKLY, n.build())
    }

    private fun fetchThumb(prefs: Prefs, clip: String): Bitmap? {
        if (clip.isEmpty()) return null
        return fetchPicture(prefs, "/api/clips/$clip/thumb")
    }

    private fun fetchPicture(prefs: Prefs, path: String): Bitmap? {
        repeat(3) { attempt ->
            try {
                val conn = URL("${prefs.serverUrl}$path").openConnection() as HttpURLConnection
                conn.setRequestProperty("Authorization", "Bearer ${prefs.token}")
                conn.connectTimeout = 10_000
                conn.readTimeout = 15_000
                if (conn.responseCode == 200) return conn.inputStream.use { shrink(BitmapFactory.decodeStream(it)) }
                conn.disconnect()
            } catch (_: Exception) {
            }
            Thread.sleep(700L * (attempt + 1))
        }
        return null
    }

    /** Alert photos now come from the camera's full quality stream. A notification can only
     *  carry so big a picture, so keep it phone-screen sized. */
    private fun shrink(picture: Bitmap?): Bitmap? {
        if (picture == null || picture.width <= MAX_PICTURE_WIDTH) return picture
        val h = (picture.height.toLong() * MAX_PICTURE_WIDTH / picture.width).toInt().coerceAtLeast(1)
        return Bitmap.createScaledBitmap(picture, MAX_PICTURE_WIDTH, h, true)
    }

    private fun showSignedOut() {
        val n = NotificationCompat.Builder(this, CHANNEL_MOTION)
            .setSmallIcon(R.drawable.ic_stat_camera)
            .setContentTitle("A.S.D Home Security alerts are off")
            .setContentText("Open the app and sign in again to get alerts.")
            .setAutoCancel(true)
            .setContentIntent(openApp(this, null))
            .build()
        notify(ID_SIGNED_OUT, n)
    }

    private fun notify(id: Int, n: Notification) {
        try {
            NotificationManagerCompat.from(this).notify(id, n)
        } catch (_: SecurityException) {
            // Notifications not allowed by the user.
        }
    }

    companion object {
        private const val TAG = "MonitorService"
        private const val MAX_PICTURE_WIDTH = 1600
        const val CHANNEL_SERVICE = "service"
        const val CHANNEL_PERSON = "person"
        const val CHANNEL_MOTION = "motion"
        const val CHANNEL_HEALTH = "health"
        const val CHANNEL_FRIDGE = "fridge"
        const val CHANNEL_UNREACHABLE = "unreachable"
        const val ID_UNREACHABLE = 4
        private const val UNREACHABLE_MS = 15 * 60_000L
        const val CHANNEL_AI = "ai"
        const val CHANNEL_SMART = "smart"
        const val ID_SERVICE = 1
        const val ID_SIGNED_OUT = 2
        const val ID_DIGEST = 3
        const val ID_SUMMARY = 5
        const val CHANNEL_SUMMARY = "summary"
        const val ID_WEEKLY = 6
        const val ID_MONTHLY = 7
        const val CHANNEL_MONTHLY = "monthly"
        const val CHANNEL_WEEKLY = "weekly"
        const val ACTION_STOP = "stop"
        const val EXTRA_CLIP = "clip"

        fun start(context: Context) {
            ContextCompat.startForegroundService(context, Intent(context, MonitorService::class.java))
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, MonitorService::class.java))
        }

        fun createChannels(context: Context) {
            val nm = context.getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_PERSON, "Person seen", NotificationManager.IMPORTANCE_HIGH)
                    .apply { description = "A person was seen and recording started" }
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_MOTION, "Movement", NotificationManager.IMPORTANCE_DEFAULT)
                    .apply { description = "Movement was seen and recording started" }
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_HEALTH, "Camera and PC problems", NotificationManager.IMPORTANCE_HIGH)
                    .apply { description = "A camera is offline, the disk is nearly full, or a recording failed" }
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_UNREACHABLE, "Can't reach the PC", NotificationManager.IMPORTANCE_HIGH)
                    .apply { description = "Your phone hasn't been able to reach the A.S.D Home Security PC for a while" }
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_AI, "AI agent alerts", NotificationManager.IMPORTANCE_HIGH)
                    .apply { description = "One of your AI agents spotted something you asked to hear about" }
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_SUMMARY, "Night summary", NotificationManager.IMPORTANCE_DEFAULT)
                    .apply { description = "Each morning, the night's recordings as one short video" }
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_WEEKLY, "Weekly report", NotificationManager.IMPORTANCE_DEFAULT)
                    .apply { description = "Each Monday, a short summary of the week before" }
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_MONTHLY, "Monthly report", NotificationManager.IMPORTANCE_DEFAULT)
                    .apply { description = "On the 1st of each month, the PDF security report for the month before" }
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_SMART, "Strangers, cars, parcels and loitering", NotificationManager.IMPORTANCE_HIGH)
                    .apply { description = "A stranger or unknown vehicle, a parcel left or taken, or someone loitering or crossing a line" }
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_FRIDGE, "Beer fridge", NotificationManager.IMPORTANCE_DEFAULT)
                    .apply { description = "Beer o'clock, the beers are ready, last orders and other fridge news" }
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_SERVICE, "Background connection", NotificationManager.IMPORTANCE_MIN)
                    .apply { description = "Shown while the app listens for alerts"; setShowBadge(false) }
            )
        }

        fun openApp(context: Context, clip: String?): PendingIntent {
            val cls = when {
                clip == "fridge" || clip?.startsWith("fridge:") == true -> FridgeActivity::class.java
                clip == "climate" -> ClimateActivity::class.java
                else -> MainActivity::class.java
            }
            val i = Intent(context, cls)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            if (!clip.isNullOrEmpty()) i.putExtra(EXTRA_CLIP, clip)
            return PendingIntent.getActivity(
                context, clip?.hashCode() ?: 0, i,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )
        }
    }
}
