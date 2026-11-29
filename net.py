# net.py - Wi-Fi: join your network, fall back to an access point
import network
import time


def quiet_power():
    """Reduce ADC noise on the Pico W: put the on-board SMPS in PWM mode
    (less ripple) - on the W this pin is WL_GPIO1 of the Wi-Fi chip."""
    try:
        from machine import Pin
        Pin("WL_GPIO1", Pin.OUT, value=1)
    except Exception:
        pass


def _no_powersave(wlan):
    """Wi-Fi power-save wakes the radio in current bursts that show up as
    buzz on the ADC; keep it awake instead."""
    try:
        wlan.config(pm=0xA11140)
    except Exception:
        pass
    quiet_power()           # Wi-Fi chip is up now, so WL_GPIO1 is reachable


def start(wcfg, status_cb=None):
    try:
        network.hostname(wcfg.get("hostname", "sa818"))
    except Exception:
        pass
    if wcfg.get("ssid"):
        sta = network.WLAN(network.STA_IF)
        sta.active(True)
        _no_powersave(sta)
        sta.connect(wcfg["ssid"], wcfg["password"])
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < 15000:
            if sta.isconnected():
                ip = sta.ifconfig()[0]
                return {"mode": "STA", "ssid": wcfg["ssid"], "ip": ip}
            if status_cb:
                status_cb("Wi-Fi...\n" + wcfg["ssid"][:15])
            time.sleep_ms(500)
        sta.active(False)
    ap = network.WLAN(network.AP_IF)
    ap.config(essid=wcfg["ap_ssid"], password=wcfg["ap_password"])
    ap.active(True)
    while not ap.active():
        time.sleep_ms(100)
    _no_powersave(ap)
    return {"mode": "AP", "ssid": wcfg["ap_ssid"], "ip": ap.ifconfig()[0]}
