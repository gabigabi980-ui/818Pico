# config.py - persistent settings + pin map
import json

CONFIG_FILE = "config.json"

# ---------------------------------------------------------------- pin map
# Raspberry Pi Pico W / Pico 2 W GPIO numbers
PINS = {
    "sa818_uart": 1,     # UART1
    "sa818_tx": 4,       # GP4  -> SA818 RXD
    "sa818_rx": 5,       # GP5  <- SA818 TXD
    "sa818_ptt": 6,      # GP6  -> SA818 PTT  (low = transmit)
    "sa818_pd": 7,       # GP7  -> SA818 PD   (high = on, low = sleep)
    "sa818_hl": 8,       # GP8  -> SA818 H/L  (float = high power, low = low power)
    "sa818_sq": 9,       # GP9  <- SA818 SQ   (low = carrier present)
    "btn_ptt": 10,       # GP10 push-to-talk button to GND
    "btn_mode": 11,      # GP11 mode button to GND (short=page, long=next channel)
    "afsk_out": 15,      # GP15 PWM audio -> RC filter -> SA818 MIC
    "rx_adc": 26,        # GP26/ADC0 <- SA818 AF_OUT (biased to 1.65 V) for APRS RX
    "batt_adc": 27,      # GP27/ADC1 <- battery voltage divider (telemetry)
    "i2c_id": 1,         # I2C1
    "i2c_sda": 2,        # GP2 -> OLED SDA
    "i2c_scl": 3,        # GP3 -> OLED SCL
    "gps_uart": 0,       # UART0 (optional GPS)
    "gps_tx": 0,         # GP0 -> GPS RX
    "gps_rx": 1,         # GP1 <- GPS TX
}

CTCSS = (67.0, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8,
         97.4, 100.0, 103.5, 107.2, 110.9, 114.8, 118.8, 123.0, 127.3, 131.8,
         136.5, 141.3, 146.2, 151.4, 156.7, 162.2, 167.9, 173.8, 179.9, 186.2,
         192.8, 203.5, 210.7, 218.1, 225.7, 233.6, 241.8, 250.3)

BANDS = {"VHF": (134.0, 174.0), "UHF": (400.0, 480.0)}

DEFAULTS = {
    "wifi": {
        "ssid": "",              # your home Wi-Fi; empty = start access point
        "password": "",
        "ap_ssid": "SA818-Pico",
        "ap_password": "sa818pico",
        "hostname": "sa818",
    },
    "web": {"user": "admin", "password": ""},   # empty password = no login
    "radio": {
        "band": "VHF",           # SA818-V = VHF, SA818-U = UHF
        "channel": 0,
        "bandwidth": 1,          # 0 = 12.5 kHz, 1 = 25 kHz
        "squelch": 4,            # 0..8
        "volume": 6,             # 1..8
        "power": "high",         # high / low
        "emphasis": True,        # pre/de-emphasis filter on
        "highpass": True,
        "lowpass": True,
        "tail": False,           # squelch tail elimination
        "tot": 180,              # PTT time-out timer, seconds
        "smeter_s1": 40,         # raw SA818 RSSI reading shown as S1 (calibrate)
        "smeter_s9": 110,        # raw SA818 RSSI reading shown as S9
    },
    "channels": [
        {"name": "2M CALL", "rx": 146.52, "tx": 146.52, "ctcss_tx": 0, "ctcss_rx": 0},
        {"name": "APRS", "rx": 144.39, "tx": 144.39, "ctcss_tx": 0, "ctcss_rx": 0},
    ],
    "aprs": {
        "enabled": False,
        "callsign": "N0CALL",    # beacons are blocked until you set your call
        "ssid": 7,
        "dest": "APZPIC",
        "path": "WIDE1-1,WIDE2-1",
        "freq": 144.39,          # 144.390 N. America / 144.800 Europe
        "lat": 0.0,
        "lon": 0.0,
        "symbol_table": "/",
        "symbol": "[",           # [ person, > car, - house, k truck
        "comment": "Pico+SA818",
        "interval": 600,         # seconds
        "use_gps": False,
        "txdelay": 300,          # ms of flags before the frame
        "level": 60,             # AFSK amplitude % (fine tune with trimpot)
        "busy_wait": 10,         # s to wait for a clear channel
        "disable_irq": True,     # cleanest AFSK timing
        "compressed": True,      # compressed (base-91) positions
        "status_text": "",       # periodic status beacon text
        "status_interval": 0,    # s, 0 = off
        # receive / messaging / digipeater (needs AF_OUT -> GP26 wiring)
        "rx": True,
        "digi": False,           # WIDE1-1 fill-in + direct-to-my-call
        "digi_wide": False,      # also WIDE2-N (use only where needed!)
        # SmartBeaconing (needs GPS + use_gps)
        "smart": False,
        "sb_fast_speed": 90,     # km/h
        "sb_fast_rate": 120,     # s
        "sb_slow_speed": 8,      # km/h
        "sb_slow_rate": 1200,    # s
        "sb_turn_angle": 28,     # deg
        "sb_turn_slope": 255,    # deg*mph
        "sb_turn_time": 20,      # s
        # telemetry
        "telem": False,
        "telem_interval": 1200,  # s
        "batt_divider": 2.0,     # battery V = ADC V x this (100k/100k = 2.0)
    },
    "gps": {"enabled": False, "baud": 9600},
    "kiss": {
        "ble": True,             # KISS over Bluetooth LE (aprs.fi iOS, Mobilinkd-compatible apps)
        "ble_name": "SA818 TNC",
        "ble_config": True,      # BLE config service for the Android app
        "tcp": True,             # KISS over TCP on Wi-Fi (APRSdroid TCP, Xastir, YAAC, PinPoint...)
        "tcp_port": 8001,
        "on_channel": False,     # False: host frames go out on the APRS freq; True: current channel
        "pause_beacon": True,    # pause the Pico's own beacons while a host app is connected
    },
}


def _merge(dst, src):
    for k, v in src.items():
        if k in dst and isinstance(dst[k], dict) and isinstance(v, dict):
            _merge(dst[k], v)
        else:
            dst[k] = v
    return dst


def _copy(o):
    return json.loads(json.dumps(o))


def load():
    cfg = _copy(DEFAULTS)
    try:
        with open(CONFIG_FILE) as f:
            _merge(cfg, json.load(f))
    except (OSError, ValueError):
        save(cfg)
    if not cfg["channels"]:
        cfg["channels"] = _copy(DEFAULTS["channels"])
    if cfg["radio"]["channel"] >= len(cfg["channels"]):
        cfg["radio"]["channel"] = 0
    return cfg


def save(cfg):
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f)


def ctcss_code(hz):
    """Tone in Hz -> SA818 code string ('0000' = none)."""
    if not hz:
        return "0000"
    best = min(range(len(CTCSS)), key=lambda i: abs(CTCSS[i] - hz))
    return "%04d" % (best + 1)
