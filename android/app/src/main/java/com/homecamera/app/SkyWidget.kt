package com.homecamera.app

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.RectF
import org.json.JSONObject
import java.util.Locale
import kotlin.math.cos
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * The weather, noise and daylight widget: the garden temperature and sky, the sun's path from
 * sunrise to sunset with where it is now and how long the day is, the garden noise now with each
 * hour of today as a bar, today's light, sunshine and rain strip, and tiles for the rest.
 * Same PC address as the weather widget (GET /api/weather/widget).
 */
class SkyWidget : DrawnWidget() {
    override val path = "/api/weather/widget"
    override val file = "sky_widget.json"
    override val target = "tab=weather"
    override val waiting = "Getting the weather, noise and daylight…"

    override fun describe(d: JSONObject): String {
        val bits = mutableListOf<String>()
        num(d, "temperature")?.let { bits.add("${d.optString("name", "Garden")} ${deg(it)} C") }
        d.optString("sky").takeIf { it.isNotEmpty() }?.let { bits.add(it) }
        d.optJSONObject("noise")?.let { n -> num(n, "db")?.let { bits.add("Noise ${it.roundToInt()} decibels, ${n.optString("word").lowercase(Locale.UK)}") } }
        if (d.has("daylight_min")) bits.add("${hm(d.optInt("daylight_min"))} of daylight")
        val rise = d.optString("sunrise"); val set = d.optString("sunset")
        if (rise.isNotEmpty() && set.isNotEmpty()) bits.add("Sunrise $rise, sunset $set")
        return bits.joinToString(". ") + "."
    }

    private fun minutes(hhmm: String): Int? = try {
        val (a, b) = hhmm.split(":").map { it.toInt() }
        a * 60 + b
    } catch (_: Exception) {
        null
    }

    private fun noiseColour(db: Double): Int = when {
        db < 45 -> Pen.mix(Pen.GREEN, Pen.AMBER, ((db - 30) / 15).toFloat())
        db < 65 -> Pen.mix(Pen.AMBER, Pen.HOT, ((db - 45) / 20).toFloat())
        else -> Pen.mix(Pen.HOT, Pen.RED, ((db - 65) / 15).toFloat())
    }

    override fun paint(d: JSONObject, wDp: Int, hDp: Int, scale: Float): Bitmap {
        val w = (wDp * scale).roundToInt().coerceAtLeast(10)
        val h = (hDp * scale).roundToInt().coerceAtLeast(10)
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val c = Canvas(bmp)
        val pen = Pen(c, scale)
        fun dp(x: Float) = pen.dp(x)
        val p = pen.p
        pen.panel(RectF(0f, 0f, w.toFloat(), h.toFloat()), Pen.BG, 22f)

        val pad = dp(14f)
        val left = pad
        val right = w - pad
        var y = pad
        val noise = d.optJSONObject("noise")
        val light = d.optJSONObject("light")
        val rise = minutes(d.optString("sunrise", ""))
        val set = minutes(d.optString("sunset", ""))
        val runs = d.optJSONArray("runs")
        val wruns = d.optJSONArray("wruns")
        val warning = d.optString("warning", "")

        var rest = hDp - 28f - 54f - 14f
        val warnH = if (warning.isNotEmpty()) 24f else 0f
        rest -= warnH
        val showNoise = noise != null && rest >= 74f
        if (showNoise) rest -= 74f
        val showSun = (rise != null && set != null || d.has("daylight_min")) && rest >= 78f
        if (showSun) rest -= 78f
        val showStrip = (runs != null || wruns != null) && rest >= 30f
        if (showStrip) rest -= 30f
        val showTiles = rest >= 44f

        // ---- warning ----
        if (warning.isNotEmpty()) {
            pen.panel(RectF(left, y, right, y + dp(19f)), Color.argb(46, 251, 191, 36))
            pen.text(pen.fit("⚠ $warning", right - left - dp(16f), 10.5f, true), left + dp(8f), y + dp(13.5f), 10.5f, Pen.AMBER, true)
            y += dp(warnH)
        }

        // ---- header: sky, temperature, words ----
        val r0 = dp(18f)
        WeatherWidget.drawSky(c, left + r0, y + dp(22f), r0, d.optString("sky", ""), d.optBoolean("frosty"), p)
        val temp = num(d, "temperature")
        var x = left + r0 * 2 + dp(10f)
        val big = if (temp != null) deg(temp) else "–"
        pen.text(big, x, y + dp(34f), 30f, if (d.optBoolean("frosty")) Pen.COLD else Color.WHITE, true)
        x += pen.width(big, 30f, true) + dp(10f)
        val sky = d.optString("sky", "").ifEmpty { d.optString("name", "Garden") }
        pen.text(pen.fit(sky, right - x, 14f, true), x, y + dp(20f), 14f, Color.WHITE, true)
        val sub = mutableListOf<String>()
        val lo = num(d, "low"); val hi = num(d, "high")
        if (lo != null && hi != null) sub.add("${deg(lo)} to ${deg(hi)}")
        num(d, "humidity")?.let { sub.add("${it.roundToInt()}%") }
        if (d.has("gust")) sub.add("gusts ${d.optInt("gust")} mph")
        pen.text(pen.fit(sub.joinToString(" · "), right - x, 10.5f), x, y + dp(36f), 10.5f, Pen.MUTED)
        y += dp(54f)

        // ---- the sun's path and the day's length ----
        if (showSun) {
            val r = RectF(left, y, right, y + dp(72f))
            pen.panel(r)
            val arcW = minOf(r.width() * 0.46f, dp(150f))
            val cx = r.left + dp(10f) + arcW / 2
            val base = r.bottom - dp(16f)
            val rad = minOf(arcW / 2, r.height() - dp(24f))
            // The path: dashed, then solid up to now.
            p.style = Paint.Style.STROKE
            p.strokeWidth = dp(1.5f)
            p.color = Color.argb(80, 251, 191, 36)
            p.pathEffect = DashPathEffect(floatArrayOf(dp(3f), dp(3f)), 0f)
            c.drawArc(RectF(cx - rad, base - rad, cx + rad, base + rad), 180f, 180f, false, p)
            p.pathEffect = null
            p.color = Color.argb(60, 255, 255, 255)
            c.drawLine(cx - rad - dp(6f), base, cx + rad + dp(6f), base, p)
            val minute = d.optInt("minute", -1)
            if (rise != null && set != null && set > rise) {
                val f = ((minute - rise).toFloat() / (set - rise)).coerceIn(0f, 1f)
                p.color = Pen.AMBER
                p.strokeWidth = dp(2.5f)
                c.drawArc(RectF(cx - rad, base - rad, cx + rad, base + rad), 180f, 180f * f, false, p)
                p.style = Paint.Style.FILL
                val a = Math.PI * (1 - f)
                val sx = cx + (rad * cos(a)).toFloat()
                val sy = base - (rad * sin(a)).toFloat()
                if (minute in rise..set) {
                    p.color = Color.argb(70, 251, 191, 36)
                    c.drawCircle(sx, sy, dp(8f), p)
                    p.color = Pen.AMBER
                    c.drawCircle(sx, sy, dp(5f), p)
                } else {
                    p.color = Color.parseColor("#E2E8F0")
                    c.drawCircle(cx, base - rad * 0.55f, dp(4.5f), p)
                    p.color = Pen.PANEL
                    c.drawCircle(cx + dp(2.2f), base - rad * 0.55f - dp(1.5f), dp(3.8f), p)
                }
                pen.text(d.optString("sunrise"), cx - rad, base + dp(12f), 9f, Pen.MUTED, false, Paint.Align.CENTER)
                pen.text(d.optString("sunset"), cx + rad, base + dp(12f), 9f, Pen.MUTED, false, Paint.Align.CENTER)
            }
            p.style = Paint.Style.FILL
            // The words beside it.
            val tx = r.left + dp(20f) + arcW
            val tw = r.right - tx - dp(8f)
            val len = if (rise != null && set != null && set > rise) set - rise else d.optInt("daylight_min", 0)
            pen.text("DAYLIGHT", tx, r.top + dp(15f), 8.5f, Pen.AMBER, true)
            pen.text(pen.fit(hm(len), tw, 16f, true), tx, r.top + dp(34f), 16f, Color.WHITE, true)
            val more = mutableListOf<String>()
            val yest = light?.let { num(it, "yesterday") }
            val today = d.optInt("daylight_min", -1)
            if (yest != null && today >= 0 && minute >= (set ?: 1440)) {
                val diff = today - yest.roundToInt()
                more.add(if (diff >= 0) "+${diff}m on yesterday" else "${diff}m on yesterday")
            }
            light?.optString("light_from")?.takeIf { it.isNotEmpty() && it != "null" }?.let { more.add("light from $it") }
            light?.optString("dark_from")?.takeIf { it.isNotEmpty() && it != "null" }?.let { more.add("dark from $it") }
            if (more.isEmpty() && light != null && !light.isNull("now")) more.add(if (light.optBoolean("now")) "Light now" else "Dark now")
            pen.text(pen.fit(more.take(2).joinToString(" · "), tw, 9.5f), tx, r.top + dp(50f), 9.5f, Pen.MUTED)
            d.optInt("sun_min", 0).takeIf { it > 0 }?.let {
                pen.text(pen.fit("${hm(it)} of sunshine", tw, 9.5f), tx, r.top + dp(63f), 9.5f, Pen.AMBER)
            }
            y += dp(78f)
        }

        // ---- garden noise ----
        if (showNoise && noise != null) {
            val r = RectF(left, y, right, y + dp(68f))
            pen.panel(r)
            val db = num(noise, "db")
            val listening = noise.optBoolean("listening", true)
            pen.text("GARDEN NOISE", r.left + dp(10f), r.top + dp(15f), 8.5f, Pen.GREEN, true)
            val now = if (db != null && listening) "${db.roundToInt()} dB" else "–"
            pen.text(now, r.left + dp(10f), r.top + dp(38f), 20f, if (db != null) noiseColour(db) else Pen.MUTED, true)
            val word = if (listening) noise.optString("word", "") else "Not listening"
            val leftW = dp(92f)
            pen.text(pen.fit(word, leftW - dp(10f), 10f), r.left + dp(10f), r.top + dp(53f), 10f, Pen.MUTED)
            // Each hour of today.
            val hrs = noise.optJSONArray("hours")
            val vals = ArrayList<Double?>()
            for (i in 0 until (hrs?.length() ?: 0)) vals.add(if (hrs!!.isNull(i)) null else hrs.getDouble(i))
            val br = RectF(r.left + leftW, r.top + dp(8f), r.right - dp(8f), r.bottom - dp(16f))
            if (vals.size == 24) {
                pen.bars(br, vals, 25.0, 80.0, { noiseColour(it) }, List(24) { if (it % 6 == 0) String.format(Locale.UK, "%02d", it) else "" })
            }
            val sub2 = mutableListOf<String>()
            num(noise, "avg")?.let { sub2.add("avg ${it.roundToInt()}") }
            num(noise, "peak")?.let { sub2.add("peak ${it.roundToInt()}" + (noise.optString("peak_at").takeIf { s -> s.isNotEmpty() && s != "null" }?.let { t -> " at $t" } ?: "")) }
            if (noise.optInt("loud", 0) > 0) sub2.add("${noise.optInt("loud")} loud min")
            pen.text(pen.fit(sub2.joinToString(" · "), br.width(), 9f), br.left, r.bottom - dp(4f), 9f, Pen.MUTED)
            y += dp(74f)
        }

        // ---- today's light, sunshine and rain ----
        if (showStrip) {
            val bar = RectF(left, y + dp(2f), right, y + dp(14f))
            WeatherWidget.drawStrip(c, bar, runs, wruns, d.optInt("minute", -1), scale, p)
            for ((i, lab) in listOf("00", "06", "12", "18", "24").withIndex()) {
                val lx = bar.left + bar.width() * i / 4f
                val al = when (i) { 0 -> Paint.Align.LEFT; 4 -> Paint.Align.RIGHT; else -> Paint.Align.CENTER }
                pen.text(lab, lx, bar.bottom + dp(11f), 9f, Pen.MUTED, false, al)
            }
            y += dp(30f)
        }

        // ---- tiles ----
        if (showTiles) {
            val tiles = mutableListOf<Triple<String, String, Int>>()
            if (d.has("rain_min")) tiles.add(Triple(hm(d.optInt("rain_min")), "rain today", Color.parseColor("#60A5FA")))
            if (d.optInt("snow_min", 0) > 0) tiles.add(Triple(hm(d.optInt("snow_min")), "snow today", Color.parseColor("#E2E8F0")))
            num(d, "humidity")?.let { tiles.add(Triple("${it.roundToInt()}%", "humidity", Pen.COLD)) }
            if (d.has("gust")) tiles.add(Triple("${d.optInt("gust")} mph", "gusts", Pen.PURPLE))
            d.optJSONObject("frost_tonight")?.let { tiles.add(Triple(String.format(Locale.UK, "%.0f°", it.optDouble("low")), "frost tonight", Pen.COLD)) }
            if (d.has("week_change") && tiles.size < 4) {
                val ch = d.optDouble("week_change")
                tiles.add(Triple(String.format(Locale.UK, "%+.1f°", ch), "vs last week", if (ch >= 0) Pen.HOT else Pen.COLD))
            }
            val n = minOf(4, tiles.size)
            if (n > 0) {
                val gap = dp(6f)
                val tw = (right - left - gap * (n - 1)) / n
                for (i in 0 until n) {
                    val tx = left + i * (tw + gap)
                    pen.tile(RectF(tx, y, tx + tw, y + dp(38f)), tiles[i].first, tiles[i].second, tiles[i].third)
                }
            }
        }

        d.optString("updated").takeIf { it.isNotEmpty() }?.let {
            pen.text("Updated $it", right - dp(28f), h - pad + dp(2f), 9.5f, Pen.MUTED, false, Paint.Align.RIGHT)
        }
        pen.text("Weather · noise · daylight", left, h - pad + dp(2f), 9.5f, Pen.MUTED)
        return bmp
    }
}
