package com.picosa818.app

import android.app.Application
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

class MainViewModel(app: Application) : AndroidViewModel(app) {
    val ble = BleClient(app)

    var status by mutableStateOf<JSONObject?>(null)
        private set
    var config by mutableStateOf<JSONObject?>(null)
        private set
    var busy by mutableStateOf(false)
        private set
    /** Live meter {"s","busy","tx","rssi","ch"}, refreshed ~3x per second. */
    var meter by mutableStateOf<JSONObject?>(null)
        private set

    val toast = MutableSharedFlow<String>(extraBufferCapacity = 8)
    private var pollJob: Job? = null
    private var meterJob: Job? = null

    init {
        viewModelScope.launch {
            ble.link.collect { l ->
                if (l == Link.READY) startPolling() else {
                    pollJob?.cancel()
                    meterJob?.cancel()
                    meter = null
                    if (l == Link.IDLE) {
                        status = null
                        config = null
                    }
                }
            }
        }
        viewModelScope.launch { ble.errors.collect { toast.emit(it) } }
    }

    private fun startPolling() {
        meterJob?.cancel()
        meterJob = viewModelScope.launch {
            while (isActive) {
                try {
                    meter = ble.call("GET", "/api/meter") as JSONObject
                } catch (e: ApiException) {
                    if (e.code == 401) break
                }
                delay(300)
            }
        }
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            try {
                config = ble.call("GET", "/api/config") as JSONObject
            } catch (e: ApiException) {
                toast.emit(if (e.code == 401) "Wrong password" else (e.message ?: "Error"))
                if (e.code == 401) {
                    ble.disconnect()
                    return@launch
                }
            }
            while (isActive) {
                try {
                    status = ble.call("GET", "/api/status") as JSONObject
                } catch (e: ApiException) {
                    if (e.code == 401) {
                        toast.emit("Wrong password")
                        ble.disconnect()
                        break
                    }
                }
                delay(3000)
            }
        }
    }

    fun refreshConfig() = viewModelScope.launch {
        try {
            config = ble.call("GET", "/api/config") as JSONObject
        } catch (e: Exception) {
            toast.emit(e.message ?: "Error")
        }
    }

    private fun post(path: String, body: JSONObject, okMsg: String, reload: Boolean = true) =
        viewModelScope.launch {
            busy = true
            try {
                val d = ble.call("POST", path, body) as? JSONObject
                val note = d?.optString("error").orEmpty().ifEmpty { d?.optString("note").orEmpty() }
                toast.emit(note.ifEmpty { okMsg })
                if (reload) config = ble.call("GET", "/api/config") as JSONObject
                status = ble.call("GET", "/api/status") as JSONObject
            } catch (e: Exception) {
                toast.emit(e.message ?: "Failed")
            } finally {
                busy = false
            }
        }

    fun selectChannel(index: Int) = post("/api/channel", JSONObject().put("index", index), "Tuned")

    fun saveChannels(list: List<JSONObject>) =
        post("/api/channels", JSONObject().put("channels", JSONArray(list)), "Channels saved")

    fun saveRadio(body: JSONObject) = post("/api/radio", body, "Radio settings applied")
    fun saveAprs(body: JSONObject) = post("/api/aprs", body, "APRS settings saved")
    fun saveKiss(body: JSONObject) = post("/api/kiss", body, "TNC settings saved")
    fun saveWifi(ssid: String, pw: String) =
        post("/api/wifi", JSONObject().put("ssid", ssid).put("password", pw), "Wi-Fi saved – reboot to apply")

    fun sendBeacon() = post("/api/beacon", JSONObject(), "Beacon queued", reload = false)
    fun sendStatus(text: String) = post("/api/beacon", JSONObject().put("status", text), "Status queued", reload = false)
    fun reboot() = viewModelScope.launch {
        toast.emit("Rebooting Pico… reconnect in ~10 s")
        try {
            ble.call("POST", "/api/reboot", JSONObject())
        } catch (_: Exception) {
            // the Pico resets before it can answer
        }
        ble.disconnect()
    }
}
