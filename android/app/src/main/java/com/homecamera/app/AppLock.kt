package com.homecamera.app

import android.graphics.Color
import android.os.SystemClock
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_WEAK
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import org.json.JSONObject

/**
 * Fingerprint unlock (Settings › Updates and look): when it's on, the app asks for a fingerprint,
 * face or the phone's own PIN when it opens, and again after a minute in the background. A cover
 * hides the cameras until then.
 */
class AppLock(private val activity: AppCompatActivity, private val prefs: Prefs) {
    private var cover: View? = null
    private var stoppedAt = 0L
    private var prompting = false

    val locked: Boolean get() = cover != null

    private fun canUse(): Int = BiometricManager.from(activity).canAuthenticate(AUTH)

    /** For the page: can this phone do it, is it on, and why not if it can't. */
    fun info(): JSONObject {
        val can = canUse()
        return JSONObject()
            .put("available", can == BiometricManager.BIOMETRIC_SUCCESS)
            .put("on", prefs.appLock)
            .put("why", when (can) {
                BiometricManager.BIOMETRIC_SUCCESS -> ""
                BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED ->
                    "Set up a fingerprint, face or screen lock in the phone's own Settings first."
                else -> "This phone can't check a fingerprint, face or PIN for apps."
            })
    }

    fun onStop() {
        stoppedAt = SystemClock.elapsedRealtime()
    }

    /** The app is coming into view: lock it if it's been away long enough (or has just opened). */
    fun onStart(firstTime: Boolean) {
        if (!prefs.appLock || locked) return
        if (canUse() != BiometricManager.BIOMETRIC_SUCCESS) return   // the phone's lock was removed: don't shut them out
        if (firstTime || SystemClock.elapsedRealtime() - stoppedAt > GRACE_MS) lock()
    }

    private fun lock() {
        showCover()
        ask("Unlock A.S.D Home Security") { hideCover() }
    }

    /** Checks it's really them (to turn the lock on or off), then runs [ok]. */
    fun confirm(title: String, ok: () -> Unit) {
        if (canUse() != BiometricManager.BIOMETRIC_SUCCESS) return
        ask(title, ok)
    }

    private fun ask(title: String, ok: () -> Unit) {
        if (prompting) return
        prompting = true
        val prompt = BiometricPrompt(activity, ContextCompat.getMainExecutor(activity),
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    prompting = false
                    ok()
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    prompting = false   // cancelled: the cover stays, with its Unlock button
                }
            })
        val info = BiometricPrompt.PromptInfo.Builder()
            .setTitle(title)
            .setSubtitle("Use your fingerprint, face or the phone's PIN")
            .setAllowedAuthenticators(AUTH)
            .build()
        try {
            prompt.authenticate(info)
        } catch (e: Exception) {
            prompting = false
            hideCover()
        }
    }

    private fun showCover() {
        if (cover != null) return
        val d = activity.resources.displayMetrics.density
        val box = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#0B1020"))
            isClickable = true   // nothing underneath can be touched
            isFocusable = true
        }
        box.addView(ImageView(activity).apply { setImageResource(R.drawable.logo_mark) },
            LinearLayout.LayoutParams((72 * d).toInt(), (72 * d).toInt()))
        box.addView(TextView(activity).apply {
            text = "A.S.D Home Security is locked"
            textSize = 18f
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            setPadding(0, (20 * d).toInt(), 0, (20 * d).toInt())
        })
        box.addView(Button(activity).apply {
            text = "Unlock"
            setOnClickListener { ask("Unlock A.S.D Home Security") { hideCover() } }
        })
        (activity.window.decorView as ViewGroup).addView(box,
            FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        cover = box
    }

    private fun hideCover() {
        val c = cover ?: return
        (c.parent as? ViewGroup)?.removeView(c)
        cover = null
    }

    companion object {
        const val AUTH = BIOMETRIC_WEAK or DEVICE_CREDENTIAL
        const val GRACE_MS = 60_000L
    }
}
