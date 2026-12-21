package com.homecamera.app

/**
 * The Beer Fridge app: its own icon on the home screen and its own place in the recent apps,
 * opening the recorder's /fridge page (drinkability, door and compressor stats, history, the
 * stock and Ask the fridge). Everything else (signing in, away access, alerts) is the main app's.
 */
class FridgeActivity : MainActivity() {
    override val homePath = "/fridge/"
}
