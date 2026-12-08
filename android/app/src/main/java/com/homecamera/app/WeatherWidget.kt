package com.homecamera.app

import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.os.Bundle
import android.util.Log
import android.view.View
import android.widget.RemoteViews
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.Calendar
import java.util.Locale
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * The weather widget: a picture drawn on the phone from the PC's weather (GET /api/weather/widget).
 * Garden temperature now with today's low and high, what the camera sees (sunny, raining...), a
 * graph of the last 24 hours, today's light, sunshine, rain and snow along a strip, sunshine and
 * daylight totals, sunrise and sunset, the last 7 days' lows and highs (when it's tall enough),
 * gusts, frost tonight and any Met Office warning. Tap to open the Weather tab.
 *
 * It refreshes every 30 minutes, when tapped refresh, and when its size changes (redraw only).
 */
class WeatherWidget : AppWidgetProvider() {

    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        refresh(context)
    }

    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) {
        draw(context.applicationContext)
    }

    override fun onReceive(context: Context, intent: Intent) {
        super.onReceive(context, intent)
        if (intent.action == ACTION_REFRESH) refresh(context)
    }

    private fun refresh(context: Context) {
        val app = context.applicationContext
        busy = true
        draw(app)
        val pending = goAsync()
        Thread({
            try {
                fetch(app)
            } finally {
                busy = false
                draw(app)
                pending.finish()
            }
        }, "weather-widget").start()
    }

    companion object {
        private const val TAG = "WeatherWidget"
        const val ACTION_REFRESH = "com.homecamera.app.weatherwidget.REFRESH"
        private const val FILE = "weather_widget.json"
        private const val MAX_PX = 1080

        @Volatile private var busy = false
        @Volatile private var error: String? = null

        private fun fetch(context: Context) {
            val prefs = Prefs(context)
            if (prefs.serverUrl.isEmpty() || prefs.token.isEmpty()) {
                error = "Open the app and sign in to see the weather"
                return
            }
            try {
                if (prefs.paired) Remote.ensure(prefs)
                val body = CameraWidget.request(prefs, "/api/weather/widget", "GET", null)
                JSONObject(body) // check it reads before keeping it
                val tmp = File(context.filesDir, "$FILE.tmp")
                tmp.writeText(body)
                tmp.renameTo(File(context.filesDir, FILE))
                error = null
            } catch (e: Exception) {
                Log.w(TAG, "Weather refresh: ${e.message}")
                Remote.forget()
                error = "Can't reach the PC just now"
            }
        }

        private fun load(context: Context): JSONObject? = try {
            val f = File(context.filesDir, FILE)
            if (f.exists()) JSONObject(f.readText()) else null
        } catch (_: Exception) {
            null
        }

        private fun hasWidgets(context: Context): Boolean = try {
            AppWidgetManager.getInstance(context)
                .getAppWidgetIds(ComponentName(context, WeatherWidget::class.java)).isNotEmpty()
        } catch (_: Exception) {
            false
        }

        /** Called when new readings may be in (the camera widget refreshing): refresh too. */
        fun poke(context: Context) {
            if (!hasWidgets(context)) return
            context.sendBroadcast(Intent(context, WeatherWidget::class.java).setAction(ACTION_REFRESH))
        }

        /** Redraws every copy of the widget, each at its own size, from the saved weather. */
        fun draw(context: Context) {
            val manager = AppWidgetManager.getInstance(context)
            val ids = manager.getAppWidgetIds(ComponentName(context, WeatherWidget::class.java))
            if (ids.isEmpty()) return
            val data = load(context)
            val density = context.resources.displayMetrics.density
            for (id in ids) {
                val v = RemoteViews(context.packageName, R.layout.widget_weather)
                val o = manager.getAppWidgetOptions(id)
                var wDp = o.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH, 0)
                var hDp = o.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, 0)
                if (wDp <= 0) wDp = 300
                if (hDp <= 0) hDp = 260
                if (data == null) {
                    v.setViewVisibility(R.id.ww_empty, View.VISIBLE)
                    v.setViewVisibility(R.id.ww_picture, View.GONE)
                    v.setTextViewText(R.id.ww_empty, error ?: if (busy) "Getting the weather…" else context.getString(R.string.weather_widget_loading))
                } else {
                    // Keep the picture within what a widget may send (about a screenful).
                    val scale = min(density, MAX_PX.toFloat() / max(wDp, hDp))
                    val bmp = try {
                        paint(data, wDp, hDp, scale)
                    } catch (e: Exception) {
                        Log.w(TAG, "Couldn't draw the weather: ${e.message}")
                        null
                    }
                    if (bmp != null) {
                        v.setImageViewBitmap(R.id.ww_picture, bmp)
                        v.setViewVisibility(R.id.ww_picture, View.VISIBLE)
                        v.setViewVisibility(R.id.ww_empty, View.GONE)
                        v.setContentDescription(R.id.ww_picture, describe(data) + " Tap to open the Weather tab.")
                    }
                }
                v.setTextViewText(R.id.ww_status, if (busy) "Updating…" else error ?: "")
                v.setViewVisibility(R.id.ww_status, if (busy || error != null && data != null) View.VISIBLE else View.GONE)
                v.setOnClickPendingIntent(R.id.ww_picture, MonitorService.openApp(context, "tab=weather"))
                v.setOnClickPendingIntent(R.id.ww_empty, MonitorService.openApp(context, "tab=weather"))
                v.setOnClickPendingIntent(R.id.ww_refresh, android.app.PendingIntent.getBroadcast(
                    context, 41, Intent(context, WeatherWidget::class.java).setAction(ACTION_REFRESH),
                    android.app.PendingIntent.FLAG_UPDATE_CURRENT or android.app.PendingIntent.FLAG_IMMUTABLE))
                manager.updateAppWidget(id, v)
            }
        }

        private fun num(o: JSONObject, k: String): Double? = if (o.has(k) && !o.isNull(k)) o.optDouble(k).takeIf { !it.isNaN() } else null

        private fun describe(d: JSONObject): String {
            val bits = mutableListOf<String>()
            num(d, "temperature")?.let { bits.add("${d.optString("name", "Garden")} ${fmt(it)} C") }
            d.optString("sky").takeIf { it.isNotEmpty() }?.let { bits.add(it) }
            val lines = d.optJSONArray("lines")
            for (i in 0 until (lines?.length() ?: 0)) bits.add(lines!!.optString(i))
            d.optString("warning").takeIf { it.isNotEmpty() }?.let { bits.add(it) }
            return bits.joinToString(". ") + "."
        }

        private fun fmt(v: Double) = String.format(Locale.UK, "%.1f°", v)

        private fun hm(minutes: Int): String {
            val h = minutes / 60
            val m = minutes % 60
            return if (h > 0) String.format(Locale.UK, "%dh %02dm", h, m) else "${m}m"
        }

        // ---- the picture ---------------------------------------------------------------------

        private val BG = Color.parseColor("#0B1020")
        private val PANEL = Color.parseColor("#151C33")
        private val TEXT = Color.WHITE
        private val MUTED = Color.parseColor("#8E9BB3")
        private val WARM = Color.parseColor("#F59E0B")
        private val HOT = Color.parseColor("#F97316")
        private val COLD = Color.parseColor("#38BDF8")
        private val RAIN = Color.parseColor("#60A5FA")
        private val SNOW = Color.parseColor("#E2E8F0")
        private val SUN = Color.parseColor("#FBBF24")
        private val AMBER = Color.parseColor("#FBBF24")
        private val DAY = Color.parseColor("#22305A")
        private val NIGHT = Color.parseColor("#0E1428")

        private fun paint(d: JSONObject, wDp: Int, hDp: Int, scale: Float): Bitmap {
            val w = (wDp * scale).roundToInt().coerceAtLeast(10)
            val h = (hDp * scale).roundToInt().coerceAtLeast(10)
            val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
            val c = Canvas(bmp)
            fun dp(x: Float) = x * scale
            val p = Paint(Paint.ANTI_ALIAS_FLAG)
            val tp = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = TEXT }
            fun text(s: String, x: Float, y: Float, size: Float, col: Int, bold: Boolean = false, align: Paint.Align = Paint.Align.LEFT) {
                tp.textSize = dp(size)
                tp.color = col
                tp.typeface = if (bold) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
                tp.textAlign = align
                c.drawText(s, x, y, tp)
            }
            fun fit(s: String, maxW: Float, size: Float, bold: Boolean = false): String {
                tp.textSize = dp(size)
                tp.typeface = if (bold) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
                if (tp.measureText(s) <= maxW) return s
                var t = s
                while (t.length > 1 && tp.measureText("$t…") > maxW) t = t.dropLast(1)
                return "$t…"
            }

            // Background card.
            p.color = BG
            c.drawRoundRect(RectF(0f, 0f, w.toFloat(), h.toFloat()), dp(22f), dp(22f), p)

            val pad = dp(14f)
            val left = pad
            val right = w - pad
            var y = pad
            val frosty = d.optBoolean("frosty", false)
            val temp = num(d, "temperature")
            val low = num(d, "low")
            val high = num(d, "high")
            val sky = d.optString("sky", "")
            val warning = d.optString("warning", "")
            val graph = d.optJSONArray("graph") ?: JSONArray()
            val week = d.optJSONArray("week") ?: JSONArray()
            val runs = d.optJSONArray("runs")
            val wruns = d.optJSONArray("wruns")

            // Which parts fit, in order of how much they matter.
            val hAvail = hDp - 28f
            val warnH = if (warning.isNotEmpty()) 26f else 0f
            val headH = 62f
            val chipsH = 44f
            val stripH = if (runs != null || wruns != null) 30f else 0f
            val footH = 14f
            var rest = hAvail - warnH - headH - footH
            val showChips = rest >= chipsH + 40f
            if (showChips) rest -= chipsH
            val showStrip = stripH > 0 && rest >= stripH + 40f
            if (showStrip) rest -= stripH
            val showWeek = week.length() >= 2 && rest >= 70f + 80f
            if (showWeek) rest -= 76f
            val showGraph = graph.length() >= 2 && rest >= 36f
            val graphH = if (showGraph) rest else 0f

            // ---- warning banner ----
            if (warning.isNotEmpty()) {
                p.color = Color.argb(46, 251, 191, 36)
                c.drawRoundRect(RectF(left, y, right, y + dp(20f)), dp(10f), dp(10f), p)
                drawWarnIcon(c, left + dp(12f), y + dp(10f), dp(6f), p)
                text(fit(warning, right - left - dp(30f), 11f, true), left + dp(24f), y + dp(14f), 11f, AMBER, true)
                y += dp(warnH)
            }

            // ---- header: sky picture, big temperature, words, low and high ----
            val iconR = dp(20f)
            drawSky(c, left + iconR, y + dp(26f), iconR, sky, frosty, p)
            var x = left + iconR * 2 + dp(10f)
            val big = if (temp != null) String.format(Locale.UK, "%.1f°", temp) else "–"
            tp.textSize = dp(36f)
            tp.typeface = Typeface.DEFAULT_BOLD
            val bigW = tp.measureText(big)
            text(big, x, y + dp(40f), 36f, if (frosty) COLD else TEXT, true)
            x += bigW + dp(10f)
            val hiLoW = dp(64f)
            val wordsW = right - hiLoW - x
            val name = d.optString("name", "Garden").ifEmpty { "Garden" }
            text(fit(sky.ifEmpty { if (frosty) "Frost" else name }, wordsW, 15f, true), x, y + dp(24f), 15f, TEXT, true)
            val sub = mutableListOf<String>()
            if (sky.isNotEmpty()) sub.add(name)
            num(d, "humidity")?.let { sub.add("${it.roundToInt()}% humid") }
            if (d.has("gust")) sub.add("gusts ${d.optInt("gust")} mph")
            text(fit(sub.joinToString(" · "), wordsW, 11.5f), x, y + dp(42f), 11.5f, MUTED)
            if (high != null) {
                text("▲ ${fmt(high)}", right, y + dp(22f), 13f, HOT, true, Paint.Align.RIGHT)
            }
            if (low != null) {
                text("▼ ${fmt(low)}", right, y + dp(40f), 13f, if (low < 0.5) COLD else RAIN, true, Paint.Align.RIGHT)
            }
            y += dp(headH)

            // ---- 24 hour temperature graph ----
            if (showGraph) {
                drawGraph(c, graph, RectF(left, y, right, y + dp(graphH) - dp(6f)), scale, ::text)
                y += dp(graphH)
            }

            // ---- today's strip: light and dark, sunshine, rain and snow ----
            if (showStrip) {
                val top = y + dp(2f)
                val bar = RectF(left, top, right, top + dp(12f))
                drawStrip(c, bar, runs, wruns, d.optInt("minute", -1), scale, p)
                for ((i, lab) in listOf("00", "06", "12", "18", "24").withIndex()) {
                    val lx = bar.left + bar.width() * i / 4f
                    val al = when (i) { 0 -> Paint.Align.LEFT; 4 -> Paint.Align.RIGHT; else -> Paint.Align.CENTER }
                    text(lab, lx, bar.bottom + dp(11f), 9f, MUTED, false, al)
                }
                y += dp(stripH)
            }

            // ---- sunshine, rain, daylight, sunrise/sunset tiles ----
            if (showChips) {
                val tiles = mutableListOf<Triple<String, String, Int>>()
                val sunMin = d.optInt("sun_min", 0)
                val rainMin = d.optInt("rain_min", 0)
                val snowMin = d.optInt("snow_min", 0)
                if (d.has("sun_min")) tiles.add(Triple(hm(sunMin), "sunshine", SUN))
                if (snowMin > 0) tiles.add(Triple(hm(snowMin), "snow", SNOW))
                else if (d.has("rain_min")) tiles.add(Triple(hm(rainMin), "rain", RAIN))
                if (d.has("daylight_min")) tiles.add(Triple(hm(d.optInt("daylight_min")), "daylight", WARM))
                val rise = d.optString("sunrise", "")
                val set = d.optString("sunset", "")
                if (rise.isNotEmpty() && set.isNotEmpty()) tiles.add(Triple("$rise–$set", "sun up", SUN))
                val ft = d.optJSONObject("frost_tonight")
                if (ft != null && tiles.size < 4) tiles.add(Triple(String.format(Locale.UK, "%.0f°", ft.optDouble("low")), "frost tonight", COLD))
                if (tiles.size < 4 && d.has("week_change")) {
                    val ch = d.optDouble("week_change")
                    tiles.add(Triple(String.format(Locale.UK, "%+.1f°", ch), "vs last week", if (ch >= 0) HOT else COLD))
                }
                val n = tiles.size.coerceAtMost(4)
                if (n > 0) {
                    val gap = dp(6f)
                    val tw = (right - left - gap * (n - 1)) / n
                    for (i in 0 until n) {
                        val (value, label, col) = tiles[i]
                        val tx = left + i * (tw + gap)
                        val r = RectF(tx, y, tx + tw, y + dp(chipsH - 6f))
                        p.color = PANEL
                        c.drawRoundRect(r, dp(10f), dp(10f), p)
                        p.color = col
                        c.drawRoundRect(RectF(r.left, r.top + dp(8f), r.left + dp(3f), r.bottom - dp(8f)), dp(2f), dp(2f), p)
                        text(fit(value, tw - dp(14f), 13f, true), r.left + dp(9f), r.top + dp(17f), 13f, TEXT, true)
                        text(fit(label, tw - dp(14f), 9.5f), r.left + dp(9f), r.top + dp(31f), 9.5f, MUTED)
                    }
                }
                y += dp(chipsH)
            }

            // ---- last 7 days: lows and highs ----
            if (showWeek) {
                drawWeek(c, week, RectF(left, y, right, y + dp(70f)), scale, ::text, p)
                y += dp(76f)
            }

            // ---- footer ----
            val ft = d.optJSONObject("frost_tonight")
            val footLeft = if (ft != null) {
                "Frost tonight: " + String.format(Locale.UK, "%.0f°", ft.optDouble("low")) +
                    (ft.optString("at").takeIf { it.isNotEmpty() }?.let { " at $it" } ?: "")
            } else "Last 24 hours"
            text(fit(footLeft, (right - left) * 0.6f, 9.5f), left, h - pad + dp(2f), 9.5f, if (ft != null) COLD else MUTED)
            d.optString("updated").takeIf { it.isNotEmpty() }?.let {
                text("Updated $it", right - dp(28f), h - pad + dp(2f), 9.5f, MUTED, false, Paint.Align.RIGHT)
            }
            return bmp
        }

        private fun drawGraph(
            c: Canvas, pts: JSONArray, r: RectF, scale: Float,
            text: (String, Float, Float, Float, Int, Boolean, Paint.Align) -> Unit
        ) {
            fun dp(x: Float) = x * scale
            val ts = DoubleArray(pts.length())
            val vs = DoubleArray(pts.length())
            for (i in 0 until pts.length()) {
                val a = pts.getJSONArray(i)
                ts[i] = a.getDouble(0)
                vs[i] = a.getDouble(1)
            }
            var lo = vs.minOrNull() ?: 0.0
            var hi = vs.maxOrNull() ?: 1.0
            if (hi - lo < 2) { val m = (hi + lo) / 2; lo = m - 1; hi = m + 1 }
            val pad = (hi - lo) * 0.15
            lo -= pad; hi += pad
            val end = ts.last()
            val start = end - 24 * 3600
            val plot = RectF(r.left + dp(26f), r.top + dp(4f), r.right, r.bottom - dp(12f))
            fun px(t: Double) = plot.left + ((t - start) / (end - start)).toFloat().coerceIn(0f, 1f) * plot.width()
            fun py(v: Double) = plot.bottom - ((v - lo) / (hi - lo)).toFloat() * plot.height()

            val p = Paint(Paint.ANTI_ALIAS_FLAG)
            p.color = PANEL
            c.drawRoundRect(RectF(r.left, r.top, r.right, r.bottom), dp(10f), dp(10f), p)

            // Grid lines and degree labels.
            p.style = Paint.Style.STROKE
            p.strokeWidth = dp(1f)
            p.color = Color.argb(30, 255, 255, 255)
            val ticks = listOf(lo + pad, (lo + hi) / 2, hi - pad)
            for (v in ticks) {
                val yy = py(v)
                c.drawLine(plot.left, yy, plot.right, yy, p)
                text(String.format(Locale.UK, "%.0f°", v), plot.left - dp(4f), yy + dp(3.5f), 9f, MUTED, false, Paint.Align.RIGHT)
            }
            // Freezing line.
            if (0.0 in lo..hi) {
                p.color = Color.argb(160, 56, 189, 248)
                p.pathEffect = DashPathEffect(floatArrayOf(dp(4f), dp(4f)), 0f)
                c.drawLine(plot.left, py(0.0), plot.right, py(0.0), p)
                p.pathEffect = null
                text("0°", plot.right - dp(2f), py(0.0) - dp(3f), 8.5f, COLD, true, Paint.Align.RIGHT)
            }
            // Hours along the bottom.
            val cal = Calendar.getInstance()
            cal.timeInMillis = (start * 1000).toLong()
            cal.set(Calendar.MINUTE, 0); cal.set(Calendar.SECOND, 0); cal.set(Calendar.MILLISECOND, 0)
            while (cal.get(Calendar.HOUR_OF_DAY) % 6 != 0 || cal.timeInMillis / 1000.0 < start) cal.add(Calendar.HOUR_OF_DAY, 1)
            while (cal.timeInMillis / 1000.0 <= end) {
                val xx = px(cal.timeInMillis / 1000.0)
                p.color = Color.argb(20, 255, 255, 255)
                c.drawLine(xx, plot.top, xx, plot.bottom, p)
                text(String.format(Locale.UK, "%02d:00", cal.get(Calendar.HOUR_OF_DAY)), xx, r.bottom - dp(2f), 8.5f, MUTED, false, Paint.Align.CENTER)
                cal.add(Calendar.HOUR_OF_DAY, 6)
            }

            // The line, warm at the top and cold at the bottom, with a soft fill under it.
            val line = Path()
            val fill = Path()
            for (i in ts.indices) {
                val xx = px(ts[i]); val yy = py(vs[i])
                if (i == 0) { line.moveTo(xx, yy); fill.moveTo(xx, plot.bottom); fill.lineTo(xx, yy) } else { line.lineTo(xx, yy); fill.lineTo(xx, yy) }
            }
            fill.lineTo(px(ts.last()), plot.bottom)
            fill.close()
            val split = if (0.0 in lo..hi) ((py(0.0) - plot.top) / plot.height()).coerceIn(0.01f, 0.99f) else 0.6f
            p.style = Paint.Style.FILL
            p.shader = LinearGradient(0f, plot.top, 0f, plot.bottom,
                intArrayOf(Color.argb(110, 249, 115, 22), Color.argb(60, 245, 158, 11), Color.argb(70, 56, 189, 248)),
                floatArrayOf(0f, split, 1f), Shader.TileMode.CLAMP)
            c.drawPath(fill, p)
            p.style = Paint.Style.STROKE
            p.strokeWidth = dp(2.2f)
            p.strokeJoin = Paint.Join.ROUND
            p.strokeCap = Paint.Cap.ROUND
            p.shader = LinearGradient(0f, plot.top, 0f, plot.bottom,
                intArrayOf(HOT, WARM, COLD), floatArrayOf(0f, split, 1f), Shader.TileMode.CLAMP)
            c.drawPath(line, p)
            p.shader = null

            // Highest, lowest and now.
            var iHi = 0; var iLo = 0
            for (i in vs.indices) { if (vs[i] > vs[iHi]) iHi = i; if (vs[i] < vs[iLo]) iLo = i }
            p.style = Paint.Style.FILL
            for ((i, col) in listOf(iHi to HOT, iLo to COLD)) {
                val xx = px(ts[i]); val yy = py(vs[i])
                p.color = col
                c.drawCircle(xx, yy, dp(3f), p)
                val above = col == HOT
                val al = when { xx < plot.left + dp(20f) -> Paint.Align.LEFT; xx > plot.right - dp(20f) -> Paint.Align.RIGHT; else -> Paint.Align.CENTER }
                text(fmt(vs[i]), xx, if (above) yy - dp(5f) else yy + dp(12f), 9f, col, true, al)
            }
            val nx = px(ts.last()); val ny = py(vs.last())
            p.color = Color.WHITE
            c.drawCircle(nx, ny, dp(4f), p)
            p.color = BG
            c.drawCircle(nx, ny, dp(2f), p)
        }

        internal fun drawStrip(c: Canvas, bar: RectF, runs: JSONArray?, wruns: JSONArray?, minute: Int, scale: Float, p: Paint) {
            fun dp(x: Float) = x * scale
            fun mx(m: Int) = bar.left + bar.width() * (m / 1440f)
            p.style = Paint.Style.FILL
            p.shader = null
            p.color = Color.argb(25, 255, 255, 255)
            c.drawRoundRect(bar, dp(6f), dp(6f), p)
            c.save()
            val clip = Path().apply { addRoundRect(bar, dp(6f), dp(6f), Path.Direction.CW) }
            c.clipPath(clip)
            for (i in 0 until (runs?.length() ?: 0)) {
                val a = runs!!.getJSONArray(i)
                val kind = a.getString(2)
                p.color = when (kind) { "L", "l" -> DAY; "D", "d" -> NIGHT; else -> Color.TRANSPARENT }
                c.drawRect(mx(a.getInt(0)), bar.top, mx(a.getInt(1)), bar.bottom, p)
            }
            for (i in 0 until (wruns?.length() ?: 0)) {
                val a = wruns!!.getJSONArray(i)
                p.color = when (a.getString(2)) { "s" -> SUN; "r" -> RAIN; "w" -> SNOW; else -> Color.TRANSPARENT }
                c.drawRect(mx(a.getInt(0)), bar.top + dp(3f), max(mx(a.getInt(1)), mx(a.getInt(0)) + dp(1.5f)), bar.bottom - dp(3f), p)
            }
            c.restore()
            if (minute in 0..1440) {
                p.color = Color.WHITE
                val xx = mx(minute)
                c.drawRoundRect(RectF(xx - dp(1.2f), bar.top - dp(2f), xx + dp(1.2f), bar.bottom + dp(2f)), dp(1f), dp(1f), p)
            }
        }

        private fun drawWeek(
            c: Canvas, week: JSONArray, r: RectF, scale: Float,
            text: (String, Float, Float, Float, Int, Boolean, Paint.Align) -> Unit, p: Paint
        ) {
            fun dp(x: Float) = x * scale
            val n = min(7, week.length())
            val from = week.length() - n
            var lo = Double.MAX_VALUE; var hi = -Double.MAX_VALUE
            for (i in from until week.length()) {
                val o = week.getJSONObject(i)
                num(o, "low")?.let { lo = min(lo, it) }
                num(o, "high")?.let { hi = max(hi, it) }
            }
            if (lo > hi) return
            if (hi - lo < 2) { lo -= 1; hi += 1 }
            p.style = Paint.Style.FILL
            p.shader = null
            p.color = PANEL
            c.drawRoundRect(r, dp(10f), dp(10f), p)
            val colW = r.width() / n
            val top = r.top + dp(14f)
            val bottom = r.bottom - dp(14f)
            fun yy(v: Double) = bottom - ((v - lo) / (hi - lo)).toFloat() * (bottom - top)
            val days = arrayOf("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
            for (k in 0 until n) {
                val o = week.getJSONObject(from + k)
                val cx = r.left + colW * (k + 0.5f)
                val l = num(o, "low"); val h = num(o, "high")
                val label = try {
                    val parts = o.getString("day").split("-").map { it.toInt() }
                    val cal = Calendar.getInstance().apply { set(parts[0], parts[1] - 1, parts[2]) }
                    if (k == n - 1) "Today" else days[cal.get(Calendar.DAY_OF_WEEK) - 1]
                } catch (_: Exception) { "" }
                text(label, cx, r.bottom - dp(3f), 8.5f, MUTED, k == n - 1, Paint.Align.CENTER)
                if (l == null || h == null) continue
                val bw = min(dp(8f), colW * 0.35f)
                p.shader = LinearGradient(0f, yy(h), 0f, yy(l), HOT, if (l < 0.5) COLD else RAIN, Shader.TileMode.CLAMP)
                c.drawRoundRect(RectF(cx - bw / 2, yy(h), cx + bw / 2, max(yy(l), yy(h) + bw)), bw / 2, bw / 2, p)
                p.shader = null
                text(String.format(Locale.UK, "%.0f°", h), cx, yy(h) - dp(3f), 8.5f, TEXT, true, Paint.Align.CENTER)
                text(String.format(Locale.UK, "%.0f°", l), cx, max(yy(l), yy(h) + bw) + dp(9f), 8.5f, if (l < 0.5) COLD else MUTED, false, Paint.Align.CENTER)
            }
        }

        private fun drawWarnIcon(c: Canvas, cx: Float, cy: Float, r: Float, p: Paint) {
            p.style = Paint.Style.FILL
            p.shader = null
            p.color = AMBER
            val t = Path().apply { moveTo(cx, cy - r); lineTo(cx + r, cy + r * 0.8f); lineTo(cx - r, cy + r * 0.8f); close() }
            c.drawPath(t, p)
        }

        /** A simple picture of the sky: sun, cloud, rain, snow, or a moon when dark. */
        internal fun drawSky(c: Canvas, cx: Float, cy: Float, r: Float, sky: String, frosty: Boolean, p: Paint) {
            p.shader = null
            p.style = Paint.Style.FILL
            val s = sky.lowercase(Locale.UK)
            fun sun(x: Float, y: Float, rr: Float) {
                p.color = SUN
                p.style = Paint.Style.FILL
                c.drawCircle(x, y, rr * 0.5f, p)
                p.style = Paint.Style.STROKE
                p.strokeWidth = rr * 0.12f
                p.strokeCap = Paint.Cap.ROUND
                for (i in 0 until 8) {
                    val a = Math.toRadians(i * 45.0)
                    c.drawLine(x + (rr * 0.68f * Math.cos(a)).toFloat(), y + (rr * 0.68f * Math.sin(a)).toFloat(),
                        x + (rr * 0.92f * Math.cos(a)).toFloat(), y + (rr * 0.92f * Math.sin(a)).toFloat(), p)
                }
                p.style = Paint.Style.FILL
            }
            fun cloud(x: Float, y: Float, rr: Float, col: Int) {
                p.color = col
                c.drawCircle(x - rr * 0.35f, y + rr * 0.1f, rr * 0.38f, p)
                c.drawCircle(x + rr * 0.1f, y - rr * 0.12f, rr * 0.5f, p)
                c.drawCircle(x + rr * 0.5f, y + rr * 0.15f, rr * 0.34f, p)
                c.drawRoundRect(RectF(x - rr * 0.72f, y + rr * 0.05f, x + rr * 0.84f, y + rr * 0.49f), rr * 0.22f, rr * 0.22f, p)
            }
            when {
                s.contains("snow") -> {
                    cloud(cx, cy - r * 0.2f, r, Color.parseColor("#CBD5E1"))
                    p.color = SNOW
                    for (i in -1..1) c.drawCircle(cx + i * r * 0.4f, cy + r * 0.7f + (i and 1) * r * 0.12f, r * 0.09f, p)
                }
                s.contains("rain") -> {
                    cloud(cx, cy - r * 0.2f, r, Color.parseColor("#94A3B8"))
                    p.color = RAIN
                    p.style = Paint.Style.STROKE
                    p.strokeWidth = r * 0.1f
                    p.strokeCap = Paint.Cap.ROUND
                    for (i in -1..1) c.drawLine(cx + i * r * 0.4f, cy + r * 0.48f, cx + i * r * 0.4f - r * 0.12f, cy + r * 0.82f, p)
                    p.style = Paint.Style.FILL
                }
                s.contains("sunny") -> sun(cx, cy, r)
                s.contains("cloud") -> {
                    sun(cx + r * 0.35f, cy - r * 0.35f, r * 0.6f)
                    cloud(cx - r * 0.05f, cy + r * 0.05f, r * 0.85f, Color.parseColor("#CBD5E1"))
                }
                s.contains("dark") -> {
                    p.color = Color.parseColor("#E2E8F0")
                    c.drawCircle(cx, cy, r * 0.55f, p)
                    p.color = BG
                    c.drawCircle(cx + r * 0.25f, cy - r * 0.2f, r * 0.48f, p)
                }
                else -> {
                    // No sky reading: a thermometer, blue when frosty.
                    p.color = if (frosty) COLD else WARM
                    c.drawRoundRect(RectF(cx - r * 0.14f, cy - r * 0.8f, cx + r * 0.14f, cy + r * 0.3f), r * 0.14f, r * 0.14f, p)
                    c.drawCircle(cx, cy + r * 0.45f, r * 0.3f, p)
                }
            }
            if (frosty && (s.contains("sunny") || s.contains("cloud") || s.contains("dark") || s.contains("rain"))) {
                // A small snowflake mark for frost.
                p.color = COLD
                p.style = Paint.Style.STROKE
                p.strokeWidth = r * 0.08f
                val fx = cx + r * 0.75f; val fy = cy + r * 0.7f; val fr = r * 0.28f
                for (i in 0 until 3) {
                    val a = Math.toRadians(i * 60.0)
                    c.drawLine(fx - (fr * Math.cos(a)).toFloat(), fy - (fr * Math.sin(a)).toFloat(),
                        fx + (fr * Math.cos(a)).toFloat(), fy + (fr * Math.sin(a)).toFloat(), p)
                }
                p.style = Paint.Style.FILL
            }
        }
    }
}
