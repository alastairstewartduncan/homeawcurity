package com.homecamera.app

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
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
import java.util.Locale
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * A home screen widget that is one picture drawn on the phone from a PC address (the beer fridge
 * and the weather, noise and daylight widgets). It keeps the last answer in a file so it still
 * draws after a restart, redraws at its own size, refreshes every 30 minutes or on its refresh
 * button, and opens the app on [target] when tapped.
 */
abstract class DrawnWidget : AppWidgetProvider() {

    /** The PC address to ask, e.g. /api/fridge/widget. */
    abstract val path: String
    /** Where to keep the last answer, in the app's files. */
    abstract val file: String
    /** What the app opens on when the widget is tapped. */
    abstract val target: String
    abstract val waiting: String

    /** Draws the widget, wDp by hDp, at `scale` pixels per dp. */
    abstract fun paint(d: JSONObject, wDp: Int, hDp: Int, scale: Float): Bitmap
    abstract fun describe(d: JSONObject): String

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

    private val key get() = javaClass.name

    private fun refresh(context: Context) {
        val app = context.applicationContext
        busy[key] = true
        draw(app)
        val pending = goAsync()
        Thread({
            try {
                fetch(app)
            } finally {
                busy[key] = false
                draw(app)
                pending.finish()
            }
        }, "drawn-widget").start()
    }

    private fun fetch(context: Context) {
        val prefs = Prefs(context)
        if (prefs.serverUrl.isEmpty() || prefs.token.isEmpty()) {
            errors[key] = "Open the app and sign in first"
            return
        }
        try {
            if (prefs.paired) Remote.ensure(prefs)
            val body = CameraWidget.request(prefs, path, "GET", null)
            JSONObject(body)
            val tmp = File(context.filesDir, "$file.tmp")
            tmp.writeText(body)
            tmp.renameTo(File(context.filesDir, file))
            errors.remove(key)
        } catch (e: Exception) {
            Log.w("DrawnWidget", "$path: ${e.message}")
            Remote.forget()
            errors[key] = if (e.message?.contains("404") == true) "Update the PC to use this widget" else "Can't reach the PC just now"
        }
    }

    private fun load(context: Context): JSONObject? = try {
        val f = File(context.filesDir, file)
        if (f.exists()) JSONObject(f.readText()) else null
    } catch (_: Exception) {
        null
    }

    fun draw(context: Context) {
        val manager = AppWidgetManager.getInstance(context)
        val ids = manager.getAppWidgetIds(ComponentName(context, javaClass))
        if (ids.isEmpty()) return
        val data = load(context)
        val density = context.resources.displayMetrics.density
        val isBusy = busy[key] == true
        val error = errors[key]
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
                v.setTextViewText(R.id.ww_empty, error ?: waiting)
            } else {
                val scale = min(density, MAX_PX.toFloat() / max(wDp, hDp))
                val bmp = try {
                    paint(data, wDp, hDp, scale)
                } catch (e: Exception) {
                    Log.w("DrawnWidget", "Couldn't draw $path: ${e.message}")
                    null
                }
                if (bmp != null) {
                    v.setImageViewBitmap(R.id.ww_picture, bmp)
                    v.setViewVisibility(R.id.ww_picture, View.VISIBLE)
                    v.setViewVisibility(R.id.ww_empty, View.GONE)
                    v.setContentDescription(R.id.ww_picture, describe(data) + " Tap to open the app.")
                }
            }
            v.setTextViewText(R.id.ww_status, if (isBusy) "Updating…" else error ?: "")
            v.setViewVisibility(R.id.ww_status, if (isBusy || error != null && data != null) View.VISIBLE else View.GONE)
            v.setOnClickPendingIntent(R.id.ww_picture, MonitorService.openApp(context, target))
            v.setOnClickPendingIntent(R.id.ww_empty, MonitorService.openApp(context, target))
            v.setOnClickPendingIntent(R.id.ww_refresh, PendingIntent.getBroadcast(
                context, key.hashCode(), Intent(context, javaClass).setAction(ACTION_REFRESH),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            manager.updateAppWidget(id, v)
        }
    }

    companion object {
        const val ACTION_REFRESH = "com.homecamera.app.drawnwidget.REFRESH"
        private const val MAX_PX = 1080
        private val busy = java.util.concurrent.ConcurrentHashMap<String, Boolean>()
        private val errors = java.util.concurrent.ConcurrentHashMap<String, String>()

        fun num(o: JSONObject?, k: String): Double? =
            if (o != null && o.has(k) && !o.isNull(k)) o.optDouble(k).takeIf { !it.isNaN() } else null

        fun deg(v: Double) = String.format(Locale.UK, "%.1f°", v)

        fun hm(minutes: Int): String {
            val h = minutes / 60
            val m = minutes % 60
            return if (h > 0) String.format(Locale.UK, "%dh %02dm", h, m) else "${m}m"
        }
    }
}

/** Drawing helpers shared by the drawn widgets: sizes in dp, text that fits, panels and charts. */
class Pen(val c: Canvas, val scale: Float) {
    val p = Paint(Paint.ANTI_ALIAS_FLAG)
    private val tp = Paint(Paint.ANTI_ALIAS_FLAG)

    fun dp(x: Float) = x * scale

    fun text(s: String, x: Float, y: Float, size: Float, col: Int, bold: Boolean = false, align: Paint.Align = Paint.Align.LEFT) {
        tp.textSize = dp(size)
        tp.color = col
        tp.typeface = if (bold) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
        tp.textAlign = align
        c.drawText(s, x, y, tp)
    }

    fun width(s: String, size: Float, bold: Boolean = false): Float {
        tp.textSize = dp(size)
        tp.typeface = if (bold) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
        return tp.measureText(s)
    }

    fun fit(s: String, maxW: Float, size: Float, bold: Boolean = false): String {
        if (width(s, size, bold) <= maxW) return s
        var t = s
        while (t.length > 1 && width("$t…", size, bold) > maxW) t = t.dropLast(1)
        return "$t…"
    }

    fun panel(r: RectF, col: Int = PANEL, radius: Float = 10f) {
        p.shader = null
        p.style = Paint.Style.FILL
        p.color = col
        c.drawRoundRect(r, dp(radius), dp(radius), p)
    }

    /** A small tile: a coloured edge, a bold value and a label under it. */
    fun tile(r: RectF, value: String, label: String, col: Int) {
        panel(r)
        p.color = col
        c.drawRoundRect(RectF(r.left, r.top + dp(8f), r.left + dp(3f), r.bottom - dp(8f)), dp(2f), dp(2f), p)
        val w = r.width() - dp(14f)
        text(fit(value, w, 13f, true), r.left + dp(9f), r.top + r.height() / 2 - dp(1f), 13f, Color.WHITE, true)
        text(fit(label, w, 9.5f), r.left + dp(9f), r.top + r.height() / 2 + dp(12f), 9.5f, MUTED)
    }

    /**
     * A line over time: pts as [[t, v], ...]. A shaded band (lo..hi) shows the right range, if given.
     * Marks the highest and lowest, and the last point.
     */
    fun lineChart(r: RectF, pts: JSONArray, line: Int, fill: Int, band: Pair<Double, Double>? = null, bandCol: Int = 0) {
        val ts = ArrayList<Double>()
        val vs = ArrayList<Double>()
        for (i in 0 until pts.length()) {
            val a = pts.optJSONArray(i) ?: continue
            if (a.isNull(1)) continue
            ts.add(a.getDouble(0)); vs.add(a.getDouble(1))
        }
        panel(r)
        if (ts.size < 2) {
            text("Not enough readings yet", r.centerX(), r.centerY() + dp(4f), 10f, MUTED, false, Paint.Align.CENTER)
            return
        }
        var lo = vs.minOrNull()!!
        var hi = vs.maxOrNull()!!
        band?.let { lo = min(lo, it.first); hi = max(hi, it.second) }
        if (hi - lo < 2) { val m = (hi + lo) / 2; lo = m - 1; hi = m + 1 }
        val pad = (hi - lo) * 0.12
        lo -= pad; hi += pad
        val plot = RectF(r.left + dp(24f), r.top + dp(8f), r.right - dp(8f), r.bottom - dp(8f))
        val t0 = ts.first(); val t1 = max(ts.last(), t0 + 1)
        fun px(t: Double) = plot.left + ((t - t0) / (t1 - t0)).toFloat() * plot.width()
        fun py(v: Double) = plot.bottom - ((v - lo) / (hi - lo)).toFloat() * plot.height()
        if (band != null) {
            p.color = bandCol
            c.drawRect(plot.left, py(band.second), plot.right, py(band.first), p)
        }
        for (v in listOf(lo + pad, hi - pad)) {
            text(String.format(Locale.UK, "%.0f°", v), plot.left - dp(4f), py(v) + dp(3.5f), 8.5f, MUTED, false, Paint.Align.RIGHT)
        }
        val path = Path(); val area = Path()
        for (i in ts.indices) {
            val x = px(ts[i]); val y = py(vs[i])
            if (i == 0) { path.moveTo(x, y); area.moveTo(x, plot.bottom); area.lineTo(x, y) } else { path.lineTo(x, y); area.lineTo(x, y) }
        }
        area.lineTo(px(ts.last()), plot.bottom); area.close()
        p.style = Paint.Style.FILL
        p.shader = LinearGradient(0f, plot.top, 0f, plot.bottom, fill, Color.TRANSPARENT, Shader.TileMode.CLAMP)
        c.drawPath(area, p)
        p.shader = null
        p.style = Paint.Style.STROKE
        p.strokeWidth = dp(2f)
        p.strokeJoin = Paint.Join.ROUND
        p.color = line
        c.drawPath(path, p)
        p.style = Paint.Style.FILL
        val x = px(ts.last()); val y = py(vs.last())
        p.color = Color.WHITE
        c.drawCircle(x, y, dp(3.5f), p)
        p.color = line
        c.drawCircle(x, y, dp(2f), p)
    }

    /** Bars, one per value, coloured by colourOf; null values are skipped. */
    fun bars(r: RectF, values: List<Double?>, lo: Double, hi: Double, colourOf: (Double) -> Int, labels: List<String> = emptyList()) {
        if (values.isEmpty()) return
        val labelH = if (labels.isEmpty()) 0f else dp(11f)
        val plot = RectF(r.left, r.top, r.right, r.bottom - labelH)
        val bw = plot.width() / values.size
        p.shader = null
        p.style = Paint.Style.FILL
        for ((i, v) in values.withIndex()) {
            val x = plot.left + i * bw
            p.color = Color.argb(22, 255, 255, 255)
            c.drawRoundRect(RectF(x + bw * 0.15f, plot.top, x + bw * 0.85f, plot.bottom), bw * 0.3f, bw * 0.3f, p)
            if (v == null) continue
            val f = ((v - lo) / (hi - lo)).toFloat().coerceIn(0.04f, 1f)
            p.color = colourOf(v)
            c.drawRoundRect(RectF(x + bw * 0.15f, plot.bottom - plot.height() * f, x + bw * 0.85f, plot.bottom), bw * 0.3f, bw * 0.3f, p)
        }
        for ((i, l) in labels.withIndex()) {
            if (l.isEmpty()) continue
            text(l, plot.left + (i + 0.5f) * bw * values.size / labels.size, r.bottom - dp(1f), 8.5f, MUTED, false, Paint.Align.CENTER)
        }
    }

    fun pill(x: Float, y: Float, s: String, bg: Int, fg: Int, size: Float = 10.5f, align: Paint.Align = Paint.Align.LEFT): Float {
        val w = width(s, size, true) + dp(14f)
        val left = if (align == Paint.Align.RIGHT) x - w else x
        panel(RectF(left, y, left + w, y + dp(size + 9f)), bg, 99f)
        text(s, left + dp(7f), y + dp(size + 3f), size, fg, true)
        return w
    }

    companion object {
        val BG = Color.parseColor("#0B1020")
        val PANEL = Color.parseColor("#151C33")
        val MUTED = Color.parseColor("#8E9BB3")
        val AMBER = Color.parseColor("#FBBF24")
        val HOT = Color.parseColor("#F97316")
        val COLD = Color.parseColor("#38BDF8")
        val GREEN = Color.parseColor("#34D399")
        val RED = Color.parseColor("#F87171")
        val PURPLE = Color.parseColor("#C084FC")

        fun mix(a: Int, b: Int, f: Float): Int {
            val g = f.coerceIn(0f, 1f)
            return Color.rgb(
                (Color.red(a) + (Color.red(b) - Color.red(a)) * g).roundToInt(),
                (Color.green(a) + (Color.green(b) - Color.green(a)) * g).roundToInt(),
                (Color.blue(a) + (Color.blue(b) - Color.blue(a)) * g).roundToInt())
        }
    }
}
