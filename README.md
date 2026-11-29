# Pico SA818: FM voice + APRS transceiver with OLED and web control

A Raspberry Pi Pico W (or Pico 2 W) running MicroPython controls a NiceRF **SA818** 1 W FM module.

* **FM voice:** you talk through a mic wired to the SA818. The push-to-talk button goes through the Pico, which adds a time-out timer. Memory channels support repeater offsets and CTCSS.
* **APRS transmit:** the Pico generates 1200-baud AFSK itself and sends compressed or plain positions with course, speed and altitude. Beacons run on a fixed interval or use **SmartBeaconing™** with a GPS. Periodic status text is supported too.
* **APRS receive:** the Pico decodes packets from the SA818 audio in real time. It uses an ADC + DMA ring buffer and a viper demodulator with 4 parallel slicers.
  * **Heard list** with distance, bearing, speed and altitude
  * **Two-way messaging** with automatic ACKs and retries. New messages pop up on the OLED.
  * **Fill-in digipeater** (WIDE1-1 and direct-to-my-call, with optional WIDE2-N) with duplicate suppression
  * **"Digipeated by"** confirmation when your own beacon is heard repeated
* **KISS TNC:** use the Pico as a modem for phone and PC apps.
  * **Bluetooth LE** with the standard BLE-KISS profile: aprs.fi (iOS), RadioMail/RadioMessenger, APRSdroid BLE builds, and other Mobilinkd-compatible apps
  * **KISS over TCP** on Wi-Fi, port 8001: APRSdroid, Xastir, YAAC, PinPoint and others
* **Android app** (`android/`): manage channels, radio, APRS, TNC and Wi-Fi settings over Bluetooth. See [android/README.md](android/README.md).
* **Telemetry:** battery voltage, packets heard, packets digipeated, RX audio level and uptime, with PARM/UNIT/EQNS definitions.
* **0.96" SSD1306 OLED:** five screens (Radio / APRS / Heard / Messages / Network). The channel name is shown large and bold, and names longer than 8 characters scroll.
* **Talk from the browser:** push-to-talk button using your phone or computer microphone (Radio tab).
* **Listen in the browser:** live receiver audio streamed to the web page (Radio tab → Listen).
* **Web page:** Radio, Channels, Heard, Messages, APRS and System tabs, plus a JSON API.

> ⚠️ **Licence and RF:** you need an amateur radio licence to transmit. Bare SA818 modules put out strong harmonics, so **use a board with a proper low-pass filter**. Never key up without an antenna or dummy load. Enable the digipeater only where a fill-in digi is actually needed.

---

## Parts

| Qty | Part |
|---|---|
| 1 | Raspberry Pi Pico W or Pico 2 W |
| 1 | SA818-V (134–174 MHz) or SA818-U (400–480 MHz), ideally on a breakout with LPF + SMA |
| 1 | 0.96" SSD1306 128×64 I²C OLED |
| 2 | Momentary push buttons (PTT, MODE) |
| 1 | Electret mic + 2.2 kΩ bias resistor (or a speaker-mic) |
| 1 | Small audio amp (PAM8302 / LM386) + 8 Ω speaker |
| – | 3× 1 kΩ, 2× 10 nF, 3× 1 µF, 4× 10 kΩ, 10 kΩ trimpot, 10 µF, 470 µF low-ESR |
| opt | GPS module with NMEA output (needed for SmartBeaconing) |
| opt | 2 resistors for a battery divider (telemetry) |

## Wiring

| Pico pin | Connects to | Notes |
|---|---|---|
| GP4 (UART1 TX) | SA818 **RXD** (pin 16) | 9600 8N1, 3.3 V logic |
| GP5 (UART1 RX) | SA818 **TXD** (pin 17) | |
| GP6 | SA818 **PTT** (pin 5) | low = transmit |
| GP7 | SA818 **PD** (pin 6) | high = on |
| GP8 | SA818 **H/L** (pin 7) | floating = 1 W, low = 0.5 W |
| GP9 | SA818 **Audio ON** (pin 1), labeled SQ on some boards | low = signal received |
| GP15 | AFSK filter → SA818 **MIC_IN** (pin 18) | APRS transmit audio |
| **GP26 (ADC0)** | bias network ← SA818 **AF_OUT** (pin 3) | APRS receive audio |
| **GP27 (ADC1)** | battery divider | telemetry. Tie to GND through 10 kΩ if unused. |
| GP2 / GP3 (I2C1) | OLED SDA / SCL | OLED VCC to 3V3(OUT) |
| GP10 | PTT button → GND | |
| GP11 | MODE button → GND | short press = next screen, hold = next channel |
| GP0 / GP1 (UART0) | GPS RX / TX | optional |
| VSYS or VBUS | SA818 **VBAT** (pin 8); GND = pins 9 and 10; antenna = pin 12 | **not** 3V3. ~0.7 A on TX. 470 µF at the module. |
| GND | all grounds | star ground near the SA818 |

### Audio circuits

```
 APRS TX (Pico → radio)
 GP15 ──1k──┬──1k──┬──||──┬────────────10k──┐
          10nF   10nF  1µF  [10k trimpot]     │
            │      │       wiper→─────┘       ├──── SA818 MIC
           GND    GND                         │
 VOICE MIC                                    │
 3V3 ──2.2k──┬── electret (+)                 │
             └──||──10k────────────────────────┘
               1µF        electret (–) → GND

 APRS RX (radio → Pico)                 3V3
                                         │
                                        10k
 SA818 AF_OUT ──┬──||───────────────────┤
                │  1µF                  ├──1k── GP26 (ADC0)
                │                       10k
                └── 10µF ── amp IN       │
                                        GND

 BATTERY (telemetry)
 Battery + ──R1──┬── GP27 (ADC1)      e.g. 1 S Li-ion: R1 = R2 = 100k → divider 2.0
                 R2                         3 S / 12 V: R1 = 47k, R2 = 10k → divider 5.7
                 │                    Keep GP27 below 3.3 V. Set "Battery divider ratio".
                GND
```

**Setting RX audio:** tune to the APRS channel. Open the **Heard** tab and adjust the SA818 volume (Radio tab) until the RX audio level reads about **20–60 %** on busy packets. Low squelch (1–3) helps weak stations through.

## Install

1. Flash MicroPython for **Pico W** (`RPI_PICO_W`) or **Pico 2 W**, v1.22 or newer (the receiver needs `rp2.DMA`).
2. Copy the files:
   ```
   mpremote cp config.py sa818.py ax25.py afsk.py aprs.py station.py demod_core.py modem.py kiss.py tnc.py ble_link.py ws.py voice.py gps.py ssd1306.py display.py net.py web.py main.py :
   mpremote mkdir www
   mpremote cp www/index.html :www/
   mpremote reset
   ```
3. On first boot the Pico starts the access point **`SA818-Pico`** (password `sa818pico`). Open **http://192.168.4.1**, enter your Wi-Fi under **System**, then reboot.
4. **APRS tab:** set your callsign, SSID, position (or GPS) and the APRS frequency: 144.390 MHz in North America / Puerto Rico, 144.800 MHz in Europe. Beacons are blocked until the callsign is changed from `N0CALL`.

## Using the APRS features

**One radio, one frequency.** The SA818 only listens on the selected channel. Receive, the heard list, incoming messages and the digipeater all work **while you're on the APRS channel** (channel 2 by default). Beacons, outgoing messages and ACKs are still sent from any channel: the Pico briefly retunes to the APRS frequency and then returns. While on a voice channel, the OLED APRS screen shows `RX: tune APRS ch`.

| Feature | Where | Notes |
|---|---|---|
| Heard list | Heard tab, OLED "HEARD" screen | Last 40 stations: age, km + bearing, via (direct or digi), speed, altitude, comment. Click a call to open it on aprs.fi. |
| Messaging | Messages tab, OLED "MESSAGES" screen | Outgoing messages retry at 30 s / 1 / 2 / 4 min until ACKed (5 tries). Incoming messages to your call are ACKed automatically, deduplicated, and shown as a popup + "NEW MSG" bar. Bulletins (BLN…) are listed too. |
| SmartBeaconing | APRS tab | Needs GPS + "Use GPS position". Beacons faster at speed, slower when stopped, and immediately on turns (corner pegging). Defaults are 120 s at ≥ 90 km/h and 20 min when slow. |
| Compressed positions | APRS tab | Shorter packets (better decode odds), with course/speed and `/A=` altitude |
| Digipeater | APRS tab | WIDE1-1 → `MYCALL*,WIDE1*` (traced), plus packets addressed via your call. WIDE2-N is optional. Duplicates within 30 s are dropped, and transmit uses a random persistence slot. |
| Telemetry | APRS tab | `T#` packets every 20 min. Definitions are sent every 10th packet. Channels: Battery V, Heard, Digi, RX level %, Uptime h. |

## Signal meter (S1–S9)

The Radio screen, web page and Android app show a 9-step S-meter. It only lights while the squelch is open: when idle or transmitting it stays blank. It reacts within about 0.1 s. The Pico watches the squelch line every 40 ms, reads RSSI the moment it opens, then every 250 ms while it stays open. The web page gets meter updates pushed over Server-Sent Events (`/api/live`), and the Android app polls the small `/api/meter` route about 3 times a second. The SA818 reports a raw RSSI number, not dBm, so the scale uses two calibration points in **Radio settings**: *S1 at raw RSSI* (default 40) and *S9 at raw RSSI* (default 110), linear in between.

To calibrate: hover over the S-reading on the web page to see the raw value. Note the raw value of a very weak signal that just opens the squelch and use it for S1. Then note a strong local station (or one a friend reports as S9 on a calibrated rig) and use it for S9.

## Push-to-talk from the browser

The **Radio** tab has a large **HOLD TO TALK** button. You can also hold the space bar, or tick *Tap to latch* to toggle. Your browser microphone is filtered to the voice band (300–3300 Hz), converted to 8 kHz, and sent over a WebSocket (`/ws/ptt`). The Pico keys the SA818 on the current channel, with its CTCSS tone, and plays the audio into **MIC_IN** through the same GP15 → RC filter path that APRS uses, so no extra wiring is needed. Playback runs on DMA paced by a hardware timer, so the web page, OLED and Wi-Fi keep working while you talk.

**Enable the microphone (one time).** Browsers only allow the mic on secure pages, and the Pico serves plain `http://`. The page shows these steps if the mic is blocked:

* **Chrome / Edge (PC and Android):** open `chrome://flags/#unsafely-treat-insecure-origin-as-secure`, add `http://<pico-ip>`, set it to **Enabled**, and relaunch.
* **Firefox:** in `about:config` set `media.devices.insecure.enabled` and `media.getusermedia.insecure.enabled` to `true`.
* **iPhone/iPad Safari:** not possible over plain http. Use the hardware PTT button.

**Levels.** Set the trimpot for APRS first (deviation test). Then adjust the **Mic gain** slider so your voice peaks around 60–80 % on the bar, never red. Ask someone for a signal report, or listen on a second radio. Echo cancellation, noise suppression and auto-gain are enabled in the browser.

**Safety.** The radio unkeys when you release, when the page loses focus or is hidden, when the WebSocket drops, if audio stops arriving for 1 s (network problem), and at the PTT time-out timer (Radio settings). Only one browser can hold PTT at a time. The hardware PTT button and the web button can't override each other, and APRS beacons wait until you've finished. If a web password is set, the PTT connection uses a one-time token from the logged-in page.

**Latency** is about 0.2–0.3 s from mic to air: 120 ms of buffering on the Pico absorbs Wi-Fi jitter and gives the transmitter time to settle. On release, the last buffered audio is played out before the radio unkeys, so the end of your sentence isn't clipped.

## Listening in the browser

On the **Radio** tab, press **Listen** to hear what the radio receives, live in the browser. It works on desktop and phone (Chrome, Firefox, Safari).

* **Source:** the APRS receive input (SA818 AF_OUT → bias network → GP26). It needs that wiring and **APRS receive** enabled. Without them, Listen shows a message explaining what's missing.
* **Format:** 8-bit mono at 13.2 kHz (about 13 KB/s over Wi-Fi), so expect two-way-radio quality, about like a phone call. There's roughly 0.4 s of delay, due to buffering for smooth playback.
* **Levels:** the SA818 squelch still applies, so you hear silence until a signal opens it. If it sounds distorted or too quiet, adjust the SA818 volume (Radio settings) or the slider next to Listen. The bar shows the incoming level.
* **Noise:** the player is one continuous stream with smooth resampling, a 300 Hz high-pass filter (removes 60 Hz hum and CTCSS tones) and a 3.2 kHz low-pass. The Pico keeps Wi-Fi power-save off and the regulator in low-ripple mode, and samples only GP26 unless telemetry is on. If you still hear buzz, it's in the wiring:
  * Add a **47 nF capacitor from GP26 to GND**. With the 1 kΩ series resistor this makes a ~3.4 kHz anti-alias filter.
  * Use the **AGND pin (33)** for the bias network's ground, and keep the audio wire short and away from the SA818 antenna and power leads.
  * With telemetry on, don't leave **GP27** floating: wire the battery divider, or tie it to GND through 10 kΩ.
  * Power the SA818 from its own supply line with its 470 µF capacitor. A sagging shared 5 V line couples into the audio.
* **Limits:** up to 2 listeners at once. Audio pauses while the Pico is transmitting. The stream is raw unsigned 8-bit samples at `GET /audio`, so other tools can use it too, e.g. `curl -s http://PICO_IP/audio | sox -t u8 -r 13200 -c 1 - -d`.

## Android app

The `android/` folder is a complete Android Studio project. It connects to the Pico over Bluetooth LE through a separate **config service**, independent of the KISS service, so it can be used at the same time as aprs.fi. The app can edit channels, radio settings, APRS settings (including "use phone location"), KISS/Bluetooth options and Wi-Fi, and can send a beacon or reboot the Pico. Requests go through the same handlers as the web API, so the band check and validation behave identically. If a web password is set, the app must send it.

Build with Android Studio, or push to GitHub and let the included workflow build the APK. See [android/README.md](android/README.md).

## KISS TNC (Bluetooth LE and Wi-Fi)

The Pico acts as a KISS modem. Every packet it decodes is passed to the connected app, and every packet the app sends is transmitted. Transmit uses carrier sense and retunes to the APRS frequency, the same as the Pico's own packets.

| Connection | How to connect | Works with |
|---|---|---|
| **Bluetooth LE** | No pairing needed. In the app, choose a BLE / "KISS over BLE" TNC and pick **SA818 TNC**. | aprs.fi (iOS), RadioMail, RadioMessenger, APRSdroid BLE-capable builds, LoRa-tracker companion apps |
| **TCP (Wi-Fi)** | Host = Pico IP (shown on the OLED Network screen), port **8001** | APRSdroid (Connection type TCP/IP, protocol KISS), Xastir, YAAC, PinPoint APRS, Dire Wolf-style clients |

The BLE profile is the published AX.25 KISS-over-BLE spec: service `00000001-ba2a-46c9-ae49-01b0961f68bb`, phone→TNC writes on `…0002`, TNC→phone notifications on `…0003`. MTU negotiation (up to 247) and fragmentation of long frames are handled.

* **Bluetooth Classic (SPP) is not available.** MicroPython on the Pico W only exposes Bluetooth LE. Apps that only support "Bluetooth SPP" (standard APRSdroid, Windows virtual COM ports) can use the TCP connection over Wi-Fi instead. On Android, an Android-made hotspot works fine: put the hotspot in the Pico's Wi-Fi settings.
* **Beacon pause:** while an app is connected, the Pico's own beacons pause so you don't double-beacon (`pause_beacon`). Messaging ACKs, the digipeater and telemetry keep running.
* **Frequency for app packets:** packets from the app go out on the APRS frequency by default. Enable "Send host packets on current channel" for packet use on another frequency.
* **Settings from the app:** the KISS `TXDELAY` command is honored. Persistence and slot time are replaced by the Pico's own carrier sense with a random slot.
* **Indicators:** the OLED Radio screen shows a **BT** (Bluetooth) or **KS** (TCP) badge while an app is connected. The Network screen and the web header show the link status.

## Files

| File | Role |
|---|---|
| `main.py` | App wiring, PTT/MODE buttons, TOT, retune → key → AFSK → unkey |
| `sa818.py` | SA818 AT commands and control pins |
| `afsk.py` | AFSK transmit: viper loop paced by the µs hardware timer writing the PWM compare register |
| `modem.py` | AFSK receive: ADC round-robin (audio + battery) at 2×13.2 kS/s → DMA into an aligned 8 KB ring |
| `demod_core.py` | Viper demodulator: sliding I/Q correlators, 4 slicers with different 2200 Hz weights, PLL clock recovery, NRZI, HDLC, CRC |
| `ax25.py` | AX.25 build/decode, FCS, bit stuffing, NRZI tone stream |
| `aprs.py` | APRS encode (plain/compressed) and decode (plain, compressed, Mic-E, objects, items, messages, status, telemetry) |
| `tnc.py`, `kiss.py` | KISS TNC hub (BLE + TCP), KISS framing |
| `ws.py`, `voice.py` | WebSocket server helpers; browser-mic voice playback (DMA + pacing timer → PWM → MIC_IN) |
| `ble_link.py` | Bluetooth LE peripheral: KISS service + JSON config service for the Android app (2 connections) |
| `android/` | Android app (Kotlin + Jetpack Compose) |
| `station.py` | TX queue with carrier sense, beacons/SmartBeaconing, messaging, heard list, digipeater, telemetry |
| `display.py`, `ssd1306.py` | OLED screens and driver |
| `gps.py` | NMEA RMC/GGA: position, speed, course, altitude, satellites |
| `net.py`, `web.py`, `www/index.html` | Wi-Fi STA/AP, async HTTP server, web UI |
| `tests/` | PC tests: AX.25 round trip, demodulator on simulated noisy audio, APRS parsers |

### Web API

| Method / path | Body | Action |
|---|---|---|
| `GET /api/status` | – | Live state: radio, APRS counters, RX level, battery, GPS, network |
| `GET /api/config` | – | Settings (passwords hidden) |
| `GET /api/heard` | – | Heard stations |
| `GET /api/meter` | – | Live meter `{s, busy, tx, rssi, ch}` |
| `GET /api/live` | – | Same, pushed as Server-Sent Events on change |
| `GET /api/token` | – | One-time token for the PTT WebSocket (needed when a web password is set) |
| `WS /ws/ptt` | text `ptt:1` / `ptt:0`, binary u8 8 kHz audio | Browser push-to-talk |
| `GET /audio` | – | Live receiver audio stream (u8 mono, 13.2 kHz) |
| `GET /api/messages` | – | Inbox + outbox with states (marks inbox read) |
| `POST /api/message` | `{"to":"KP4ABC-9","text":"hi"}` | Send a message |
| `POST /api/messages/clear` | `{}` | Clear inbox and finished outbox items |
| `POST /api/channel` | `{"index":0}` | Tune to a memory channel |
| `POST /api/channels` | `{"channels":[…]}` | Replace the channel list |
| `POST /api/radio` | radio fields | Volume, squelch, bandwidth, power, filters, TOT |
| `POST /api/aprs` | any APRS field | APRS settings |
| `POST /api/beacon` | `{}` or `{"status":"text"}` | Send a position or status now |
| `POST /api/testtone` | `{"tone":"mark","seconds":5}` | Deviation test |
| `POST /api/kiss` | `{ble,ble_name,tcp,tcp_port,on_channel,pause_beacon}` | KISS TNC settings (reboot to apply) |
| `POST /api/wifi`, `/api/web`, `/api/reboot` | | System |

## Testing on a PC

```
pip install numpy
python3 tests/test_ax25.py     # encoder → audio → decode round trip
python3 tests/test_demod.py    # real demod_core on simulated radio audio
python3 tests/test_aprs.py     # position / compressed / Mic-E / message parsing
python3 tests/test_ptt.py      # web PTT: WebSocket, audio relay, safety unkeys, tokens, DMA player buffering
python3 tests/test_meter.py    # meter latency: squelch -> OLED / web
python3 tests/test_audio.py    # live audio: ring extraction, HTTP stream, listener limit
python3 tests/test_kiss.py     # KISS codec, BLE GATT (mock stack), BLE config protocol, TCP KISS, TX queue
```

The demodulator test feeds noise, ±0.5 % clock error, de-emphasis/pre-emphasis tilt and low levels through the same `demod_core.demod()` code that runs on the Pico.

## Notes and limitations

* If a BLE app drops the link during long transmissions, set "Pause IRQs during TX" off (APRS tab → Modem).
* Transmitting an APRS packet pauses interrupts for ~0.5–1 s, so the web page and OLED freeze briefly. Received audio during your own transmission is skipped.
* Carrier sense uses the SA818 squelch line on the channel you're tuned to. If you sit on a voice channel, the Pico can't hear whether the APRS frequency is busy before a beacon.
* Message receive and the digipeater need the radio on the APRS frequency. A second SA818 would allow a dedicated APRS receiver.
* Mic-E and other decoders handle the common fields: position, course/speed, altitude, comment. Telemetry from other stations is shown raw.
* Turn **pre/de-emphasis** off if received packets decode poorly or your beacons sound harsh on other radios. The 4 slicers handle most tone imbalance either way.
* For 1.3" (SH1106) OLEDs, swap in an SH1106 driver.
