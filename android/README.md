# Pico SA818 – Android app

Manage the Pico SA818 radio over Bluetooth LE: tune channels, edit the memory list, change radio settings, configure APRS, the KISS TNC and Wi-Fi.

## Build

**Android Studio (easiest):** File → Open → select this `android` folder → wait for Gradle sync → Run ▶ with your phone connected (USB debugging on). Or use Build → Build App Bundle(s)/APK(s) → Build APK(s) and copy `app/build/outputs/apk/debug/app-debug.apk` to the phone.

**Command line:** with JDK 17 and the Android SDK installed (`ANDROID_HOME` set):
```
./gradlew assembleDebug
```

**GitHub (no local setup):** push the whole project to a GitHub repo. The included workflow `.github/workflows/android.yml` builds the APK. Download it from the run's **Artifacts** (`pico-sa818-android`).

Requires Android 8.0+ with Bluetooth LE. Toolchain: AGP 8.7, Kotlin 2.0, Jetpack Compose (Material 3), compile/target SDK 35.

## Use

1. On the Pico, make sure **BLE config (Android app)** is enabled (web page → System → KISS TNC, on by default).
2. Open the app → **Scan for Pico** → allow Bluetooth permission → tap **SA818 TNC**.
3. If you set a web password on the Pico, type it before connecting. The same password protects Bluetooth access.

| Tab | What you can do |
|---|---|
| **Radio** | Live channel name/frequency, TX/RX state, signal. Tap a channel to tune. Volume, squelch, power, bandwidth and audio filters. |
| **Channels** | Add, delete and edit name, RX/TX frequency and CTCSS tones (with band check), then **Save to Pico** |
| **APRS** | Beacon on/off, callsign/SSID, frequency, interval, symbol, comment, path, compressed, position (or **Use phone location**), SmartBeaconing, receive/digipeater/telemetry, TX level. **Beacon now**, one-off status. |
| **System** | Device info (SA818 version, Wi-Fi/IP, uptime, battery, KISS links), KISS/Bluetooth options, Wi-Fi, disconnect, reboot |

The app and a KISS app such as aprs.fi can be connected at the same time (the Pico allows 2 BLE connections).

## Protocol (for your own tools)

GATT service `6e5a8180-4a1c-4d6e-9f2b-1c7d3e8a5b00`

* write `…5b01`: newline-terminated JSON, split to MTU-3 chunks: `{"i":7,"m":"POST","p":"/api/channel","b":{"index":2},"k":"<password>"}`
* notify `…5b02`: newline-terminated JSON: `{"i":7,"c":200,"d":{"ok":true}}`

`p` is any route of the Pico web API (see the main README), so everything the web page can do is available over Bluetooth.
