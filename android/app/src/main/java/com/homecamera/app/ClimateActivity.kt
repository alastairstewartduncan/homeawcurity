package com.homecamera.app

/**
 * The Room Climate app: its own icon on the home screen and its own place in the recent apps,
 * opening the recorder's /climate page (temperature and humidity in every room, graphs and
 * sensors). Everything else (signing in, away access, alerts) is the main app's.
 */
class ClimateActivity : MainActivity() {
    override val homePath = "/climate/"
}
