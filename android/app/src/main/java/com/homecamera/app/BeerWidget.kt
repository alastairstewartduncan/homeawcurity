package com.homecamera.app

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Shader
import org.json.JSONArray
import org.json.JSONObject
import java.util.Calendar
import java.util.Locale
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * The beer fridge widget, for fun: a pint glass that empties as the stock goes down, the fridge
 * temperature with how it's doing (just right, too warm, door open...), what it's cold enough
 * for, the garage, the pint of the day, the last 24 hours with the right range shaded, door
 * openings this week and what's in stock. From GET /api/fridge/widget.
 */
class BeerWidget : DrawnWidget() {
    override val path = "/api/fridge/widget"
    override val file = "beer_widget.json"
    override val target = "fridge"
    override val waiting = "Getting the beer fridge…"

    override fun describe(d: JSONObject): String {
        val bits = mutableListOf<String>()
        val f = d.optJSONObject("fridge")
        num(f, "now")?.let { bits.add("Beer fridge ${deg(it)} C, ${state(f).first}") }
        num(d.optJSONObject("garage"), "now")?.let { bits.add("Garage ${deg(it)} C") }
        d.optJSONObject("pint")?.let { p -> if (!p.optBoolean("empty")) bits.add("Pint of the day: ${p.optString("name")}") }
        bits.add("${d.optInt("bottles")} bottles in stock")
        return bits.joinToString(". ") + "."
    }

    /** Words and colour for how the fridge is doing. */
    private fun state(f: JSONObject?): Pair<String, Int> {
        val st = f?.optJSONObject("state")
        val now = num(f, "now")
        return when {
            f == null || now == null -> "No reading" to Pen.MUTED
            st?.optBoolean("door") == true -> "Door open!" to Pen.RED
            f.optBoolean("opening_now") -> "Door opened" to Pen.AMBER
            st?.optBoolean("warm") == true -> "Too warm" to Pen.HOT
            st?.optBoolean("cold") == true -> "Freezing" to Pen.COLD
            now > 8 -> "Not cold yet" to Pen.HOT
            now < 1 -> "Very cold" to Pen.COLD
            else -> "Just right" to Pen.GREEN
        }
    }

    override fun paint(d: JSONObject, wDp: Int, hDp: Int, scale: Float): Bitmap {
        val w = (wDp * scale).roundToInt().coerceAtLeast(10)
        val h = (hDp * scale).roundToInt().coerceAtLeast(10)
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val c = Canvas(bmp)
        val pen = Pen(c, scale)
        fun dp(x: Float) = pen.dp(x)
        val p = pen.p

        // A warm pub-at-night background.
        p.shader = LinearGradient(0f, 0f, 0f, h.toFloat(), Color.parseColor("#1A1208"), Color.parseColor("#0B1020"), Shader.TileMode.CLAMP)
        c.drawRoundRect(RectF(0f, 0f, w.toFloat(), h.toFloat()), dp(22f), dp(22f), p)
        p.shader = null

        val pad = dp(14f)
        val left = pad
        val right = w - pad
        var y = pad
        val fridge = d.optJSONObject("fridge")
        val garage = d.optJSONObject("garage")
        val pint = d.optJSONObject("pint")
        val bottles = d.optInt("bottles", 0)
        val stock = d.optJSONArray("stock") ?: JSONArray()
        val op = d.optJSONObject("openings")

        // What fits, most important first.
        var rest = hDp - 28f - 58f - 14f
        val showPint = pint != null && rest >= 56f + 40f
        if (showPint) rest -= 56f
        val showTiles = rest >= 44f + 40f
        if (showTiles) rest -= 44f
        val showStock = stock.length() > 0 && rest >= 70f + 60f
        if (showStock) rest -= min(3, stock.length()) * 18f + 8f
        val showWeek = op != null && rest >= 56f + 60f
        if (showWeek) rest -= 56f
        val showChart = fridge != null && rest >= 40f
        val chartH = if (showChart) rest else 0f

        // ---- header: pint glass, name, state, big temperature ----
        val full = (bottles / 12f).coerceIn(0f, 1f)
        drawPint(c, RectF(left, y + dp(2f), left + dp(34f), y + dp(48f)), full, pen)
        val x = left + dp(44f)
        val (word, col) = state(fridge)
        val now = num(fridge, "now")
        val bigS = if (now != null) deg(now) else "–"
        val bigW = pen.width(bigS, 30f, true)
        pen.text(pen.fit(fridge?.optString("name")?.ifEmpty { null } ?: "Beer fridge", right - bigW - x - dp(8f), 15f, true),
            x, y + dp(17f), 15f, Color.WHITE, true)
        pen.pill(x, y + dp(23f), word, Color.argb(50, Color.red(col), Color.green(col), Color.blue(col)), col)
        pen.text(bigS, right, y + dp(34f), 30f, if (now != null && (now > 8 || now < 1)) col else Color.WHITE, true, Paint.Align.RIGHT)
        val sub = mutableListOf<String>()
        fridge?.optJSONObject("serves")?.optString("style")?.takeIf { it.isNotEmpty() }?.let { sub.add("Cold enough for $it") }
        d.optJSONObject("drinkability")?.let { sub.add(0, "Drinkability ${it.optInt("score")}/100") }
        num(garage, "now")?.let { sub.add("Garage ${deg(it)}") }
        d.optJSONObject("garden")?.let { g -> num(g, "now")?.let { sub.add("Garden ${deg(it)}") } }
        val lo = num(fridge, "low"); val hi = num(fridge, "high")
        if (lo != null && hi != null) sub.add("today ${deg(lo)} to ${deg(hi)}")
        pen.text(pen.fit(sub.joinToString(" · "), right - left, 10.5f), left, y + dp(58f) - dp(4f), 10.5f, Pen.MUTED)
        y += dp(58f)

        // ---- pint of the day ----
        if (showPint && pint != null) {
            val r = RectF(left, y, right, y + dp(50f))
            pen.panel(r, Color.parseColor("#2A1E0C"))
            pen.text("PINT OF THE DAY", r.left + dp(10f), r.top + dp(13f), 8.5f, Pen.AMBER, true)
            val empty = pint.optBoolean("empty")
            val name = if (empty) "Fridge is empty: time for a shop" else pint.optString("name") +
                (num(pint, "abv")?.let { String.format(Locale.UK, "  %.1f%%", it) } ?: "")
            pen.text(pen.fit(name, r.width() - dp(20f), 13.5f, true), r.left + dp(10f), r.top + dp(29f), 13.5f, Color.WHITE, true)
            val more = listOfNotNull(
                pint.optString("serve").takeIf { it.isNotEmpty() },
                pint.optString("glass").takeIf { it.isNotEmpty() }?.let { "in a $it" },
                pint.optString("food").takeIf { it.isNotEmpty() }?.let { "with $it" },
            ).joinToString(" · ").ifEmpty { pint.optString("why") }
            pen.text(pen.fit(more, r.width() - dp(20f), 9.5f), r.left + dp(10f), r.top + dp(43f), 9.5f, Color.parseColor("#D6C7A8"))
            y += dp(56f)
        }

        // ---- the last 24 hours, the right range shaded green ----
        if (showChart && fridge != null) {
            val r = RectF(left, y, right, y + dp(chartH) - dp(6f))
            pen.lineChart(r, fridge.optJSONArray("h24") ?: JSONArray(), Pen.COLD, Color.argb(90, 56, 189, 248),
                1.0 to 8.0, Color.argb(28, 52, 211, 153))
            pen.text("last 24 hours", r.right - dp(8f), r.top + dp(12f), 8.5f, Pen.MUTED, false, Paint.Align.RIGHT)
            y += dp(chartH)
        }

        // ---- tiles ----
        if (showTiles) {
            val tiles = mutableListOf(
                Triple("$bottles", if (bottles == 1) "bottle in stock" else "bottles in stock", Pen.AMBER),
                Triple("${op?.optInt("today") ?: 0}", "door opens today", Pen.PURPLE),
            )
            val drunk = d.optInt("drunk_week", 0)
            tiles.add(Triple("$drunk", "drunk this week", Pen.HOT))
            num(fridge, "in_range_pct")?.let { tiles.add(Triple("${it.roundToInt()}%", "time just right", Pen.GREEN)) }
            val n = tiles.size
            val gap = dp(6f)
            val tw = (right - left - gap * (n - 1)) / n
            for ((i, t) in tiles.withIndex()) {
                val tx = left + i * (tw + gap)
                pen.tile(RectF(tx, y, tx + tw, y + dp(38f)), t.first, t.second, t.third)
            }
            y += dp(44f)
        }

        // ---- what's in stock ----
        if (showStock) {
            val n = min(3, stock.length())
            for (i in 0 until n) {
                val b = stock.getJSONObject(i)
                val cnt = b.optInt("count")
                val rowY = y + i * dp(18f)
                pen.text(pen.fit(b.optString("name"), (right - left) * 0.45f, 11f, true), left, rowY + dp(12f), 11f, Color.WHITE, true)
                pen.text(pen.fit(b.optString("style"), (right - left) * 0.2f, 9.5f), left + (right - left) * 0.47f, rowY + dp(12f), 9.5f, Pen.MUTED)
                // A little bottle for each (up to 10), then the number.
                val bx0 = left + (right - left) * 0.68f
                val shown = min(cnt, 10)
                for (k in 0 until shown) drawBottle(c, bx0 + k * dp(7f), rowY + dp(2f), dp(5f), dp(13f), pen)
                pen.text("×$cnt", right, rowY + dp(12f), 10.5f, Pen.AMBER, true, Paint.Align.RIGHT)
            }
            y += n * dp(18f) + dp(8f)
        }

        // ---- door openings this week ----
        if (showWeek && op != null) {
            val days = op.optJSONArray("by_day") ?: JSONArray()
            val vals = ArrayList<Double?>()
            val labels = ArrayList<String>()
            val names = arrayOf("S", "M", "T", "W", "T", "F", "S")
            for (i in 0 until days.length()) {
                val a = days.getJSONArray(i)
                vals.add(a.optDouble(1, 0.0))
                labels.add(try {
                    val pt = a.getString(0).split("-").map { it.toInt() }
                    val cal = Calendar.getInstance().apply { set(pt[0], pt[1] - 1, pt[2]) }
                    names[cal.get(Calendar.DAY_OF_WEEK) - 1]
                } catch (_: Exception) { "" })
            }
            val top = max(1.0, vals.filterNotNull().maxOrNull() ?: 1.0)
            val r = RectF(left, y, right, y + dp(50f))
            pen.panel(r)
            pen.text("Door openings this week: ${op.optInt("week")}", r.left + dp(10f), r.top + dp(13f), 9.5f, Pen.MUTED, true)
            pen.bars(RectF(r.left + dp(8f), r.top + dp(18f), r.right - dp(8f), r.bottom - dp(3f)), vals, 0.0, top,
                { Pen.PURPLE }, labels)
            y += dp(56f)
        }

        // ---- footer ----
        d.optString("updated").takeIf { it.isNotEmpty() }?.let {
            pen.text("Updated $it", right - dp(28f), h - pad + dp(2f), 9.5f, Pen.MUTED, false, Paint.Align.RIGHT)
        }
        val cheers = when {
            bottles == 0 -> "Stock's run dry!"
            bottles <= 2 -> "Running low"
            else -> "Cheers!"
        }
        pen.text(cheers, left, h - pad + dp(2f), 9.5f, if (bottles <= 2) Pen.HOT else Pen.AMBER, true)
        return bmp
    }

    /** A pint glass, filled to `full` (0 to 1) with beer and a head of foam. */
    private fun drawPint(c: Canvas, r: RectF, full: Float, pen: Pen) {
        val p = pen.p
        val inset = r.width() * 0.12f
        val glass = Path().apply {
            moveTo(r.left, r.top); lineTo(r.right, r.top)
            lineTo(r.right - inset, r.bottom); lineTo(r.left + inset, r.bottom); close()
        }
        c.save()
        c.clipPath(glass)
        p.shader = null
        p.style = Paint.Style.FILL
        p.color = Color.argb(30, 255, 255, 255)
        c.drawRect(r, p)
        if (full > 0f) {
            val beerTop = r.bottom - (r.height() - pen.dp(4f)) * full
            p.shader = LinearGradient(0f, beerTop, 0f, r.bottom, Color.parseColor("#FBBF24"), Color.parseColor("#B45309"), Shader.TileMode.CLAMP)
            c.drawRect(r.left, beerTop, r.right, r.bottom, p)
            p.shader = null
            p.color = Color.parseColor("#FFF7E6")
            c.drawRect(r.left, beerTop - pen.dp(5f), r.right, beerTop + pen.dp(1f), p)
            p.color = Color.argb(150, 255, 255, 255)
            for (k in 0 until 4) c.drawCircle(r.left + r.width() * (0.3f + 0.13f * k), r.bottom - pen.dp(6f + 7f * k) * full, pen.dp(1.2f), p)
        }
        c.restore()
        p.style = Paint.Style.STROKE
        p.strokeWidth = pen.dp(1.5f)
        p.color = Color.argb(170, 255, 255, 255)
        c.drawPath(glass, p)
        p.style = Paint.Style.FILL
    }

    private fun drawBottle(c: Canvas, x: Float, y: Float, w: Float, h: Float, pen: Pen) {
        val p = pen.p
        p.shader = null
        p.style = Paint.Style.FILL
        p.color = Color.parseColor("#B45309")
        c.drawRoundRect(RectF(x, y + h * 0.35f, x + w, y + h), w * 0.3f, w * 0.3f, p)
        c.drawRect(x + w * 0.32f, y, x + w * 0.68f, y + h * 0.4f, p)
        p.color = Color.parseColor("#FDE68A")
        c.drawRect(x + w * 0.1f, y + h * 0.55f, x + w * 0.9f, y + h * 0.75f, p)
    }
}
