package com.picosa818.app

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.Build
import android.util.Log
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeout
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger

enum class Link { IDLE, SCANNING, CONNECTING, READY }

data class Found(val device: BluetoothDevice, val name: String, val rssi: Int)

class ApiException(val code: Int, msg: String) : Exception(msg)

/**
 * Talks to the Pico's BLE config service.
 * Request:  {"i":1,"m":"GET","p":"/api/status","b":{...},"k":"password"}\n  (written in MTU chunks)
 * Response: {"i":1,"c":200,"d":{...}}\n                                    (notified in MTU chunks)
 */
@SuppressLint("MissingPermission")
class BleClient(context: Context) {
    companion object {
        val CFG_SVC: UUID = UUID.fromString("6e5a8180-4a1c-4d6e-9f2b-1c7d3e8a5b00")
        val CFG_REQ: UUID = UUID.fromString("6e5a8180-4a1c-4d6e-9f2b-1c7d3e8a5b01")
        val CFG_RSP: UUID = UUID.fromString("6e5a8180-4a1c-4d6e-9f2b-1c7d3e8a5b02")
        val CCCD: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")
        private const val TAG = "PicoBle"
    }

    private val ctx = context.applicationContext
    private val adapter: BluetoothAdapter? =
        (ctx.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager).adapter

    private val _link = MutableStateFlow(Link.IDLE)
    val link: StateFlow<Link> = _link
    private val _found = MutableStateFlow<List<Found>>(emptyList())
    val found: StateFlow<List<Found>> = _found
    private val _errors = MutableSharedFlow<String>(extraBufferCapacity = 8)
    val errors: SharedFlow<String> = _errors

    var deviceName = ""
        private set
    var password = ""

    private var gatt: BluetoothGatt? = null
    private var reqChar: BluetoothGattCharacteristic? = null
    @Volatile private var mtu = 23
    private val rxBuf = ByteArrayOutputStream()
    private val pending = ConcurrentHashMap<Int, CompletableDeferred<JSONObject>>()
    private val nextId = AtomicInteger(1)
    private val writeLock = Mutex()
    @Volatile private var writeAck: CompletableDeferred<Boolean>? = null

    val bluetoothOn: Boolean get() = adapter?.isEnabled == true

    // ------------------------------------------------------------------ scan
    private val scanCb = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val rec = result.scanRecord
            val uuids = rec?.serviceUuids ?: emptyList()
            val name = rec?.deviceName ?: result.device.name ?: ""
            if (uuids.none { it.uuid == CFG_SVC } && !name.startsWith("SA818")) return
            val f = Found(result.device, name.ifEmpty { result.device.address }, result.rssi)
            _found.value = (_found.value.filter { it.device.address != f.device.address } + f)
                .sortedByDescending { it.rssi }
        }

        override fun onScanFailed(errorCode: Int) {
            _errors.tryEmit("Bluetooth scan failed (code $errorCode)")
            _link.value = Link.IDLE
        }
    }

    fun startScan() {
        val scanner = adapter?.bluetoothLeScanner
        if (scanner == null || !bluetoothOn) {
            _errors.tryEmit("Turn on Bluetooth first")
            return
        }
        _found.value = emptyList()
        _link.value = Link.SCANNING
        val settings = ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build()
        scanner.startScan(null, settings, scanCb)
    }

    fun stopScan() {
        try {
            adapter?.bluetoothLeScanner?.stopScan(scanCb)
        } catch (_: Exception) {
        }
        if (_link.value == Link.SCANNING) _link.value = Link.IDLE
    }

    // ------------------------------------------------------------------ connect
    fun connect(f: Found) {
        stopScan()
        _link.value = Link.CONNECTING
        deviceName = f.name
        synchronized(rxBuf) { rxBuf.reset() }
        gatt = f.device.connectGatt(ctx, false, gattCb, BluetoothDevice.TRANSPORT_LE)
    }

    fun disconnect() {
        val g = gatt
        gatt = null
        try {
            g?.disconnect()
            g?.close()
        } catch (_: Exception) {
        }
        failAll("Disconnected")
        _link.value = Link.IDLE
    }

    private fun failAll(msg: String) {
        pending.values.forEach { it.completeExceptionally(ApiException(0, msg)) }
        pending.clear()
        writeAck?.complete(false)
    }

    private val gattCb = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                g.requestMtu(247)
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                g.close()
                val wasActive = gatt == g
                if (wasActive) gatt = null
                failAll("Connection lost")
                if (wasActive && _link.value != Link.IDLE) _errors.tryEmit("Disconnected from Pico")
                _link.value = Link.IDLE
            }
        }

        override fun onMtuChanged(g: BluetoothGatt, newMtu: Int, status: Int) {
            mtu = if (status == BluetoothGatt.GATT_SUCCESS) newMtu else 23
            g.discoverServices()
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            val svc = g.getService(CFG_SVC)
            val rq = svc?.getCharacteristic(CFG_REQ)
            val rs = svc?.getCharacteristic(CFG_RSP)
            val cccd = rs?.getDescriptor(CCCD)
            if (rq == null || rs == null || cccd == null) {
                _errors.tryEmit("Config service not found – enable \"BLE config\" on the Pico")
                disconnect()
                return
            }
            reqChar = rq
            g.setCharacteristicNotification(rs, true)
            writeDescriptorCompat(g, cccd, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
        }

        override fun onDescriptorWrite(g: BluetoothGatt, d: BluetoothGattDescriptor, status: Int) {
            if (d.uuid == CCCD) {
                if (status == BluetoothGatt.GATT_SUCCESS) {
                    _link.value = Link.READY
                } else {
                    _errors.tryEmit("Could not enable notifications ($status)")
                    disconnect()
                }
            }
        }

        override fun onCharacteristicWrite(g: BluetoothGatt, c: BluetoothGattCharacteristic, status: Int) {
            writeAck?.complete(status == BluetoothGatt.GATT_SUCCESS)
        }

        // Android 13+
        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic, value: ByteArray) {
            onData(c.uuid, value)
        }

        // Android 12 and older
        @Deprecated("Deprecated in Android 13")
        @Suppress("DEPRECATION")
        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic) {
            if (Build.VERSION.SDK_INT < 33) {
                c.value?.let { onData(c.uuid, it) }
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun writeDescriptorCompat(g: BluetoothGatt, d: BluetoothGattDescriptor, value: ByteArray) {
        if (Build.VERSION.SDK_INT >= 33) {
            g.writeDescriptor(d, value)
        } else {
            d.value = value
            g.writeDescriptor(d)
        }
    }

    @Suppress("DEPRECATION")
    private fun writeCharCompat(g: BluetoothGatt, c: BluetoothGattCharacteristic, value: ByteArray): Boolean {
        return if (Build.VERSION.SDK_INT >= 33) {
            g.writeCharacteristic(c, value, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT) ==
                BluetoothStatusCodes.SUCCESS
        } else {
            c.writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
            c.value = value
            g.writeCharacteristic(c)
        }
    }

    private fun onData(uuid: UUID, value: ByteArray) {
        if (uuid != CFG_RSP) return
        synchronized(rxBuf) {
            rxBuf.write(value)
            var bytes = rxBuf.toByteArray()
            var nl = bytes.indexOf('\n'.code.toByte())
            while (nl >= 0) {
                val line = String(bytes, 0, nl, Charsets.UTF_8)
                bytes = bytes.copyOfRange(nl + 1, bytes.size)
                try {
                    val o = JSONObject(line)
                    pending.remove(o.optInt("i"))?.complete(o)
                } catch (e: Exception) {
                    Log.w(TAG, "bad response line", e)
                }
                nl = bytes.indexOf('\n'.code.toByte())
            }
            rxBuf.reset()
            rxBuf.write(bytes)
        }
    }

    // ------------------------------------------------------------------ API call
    /** Calls a Pico web-API route over BLE and returns the "d" payload (object or array). */
    suspend fun call(method: String, path: String, body: JSONObject? = null): Any {
        val g = gatt
        val c = reqChar
        if (g == null || c == null || _link.value != Link.READY) throw ApiException(0, "Not connected")
        val id = nextId.getAndIncrement()
        val req = JSONObject().put("i", id).put("m", method).put("p", path)
        if (body != null) req.put("b", body)
        if (password.isNotEmpty()) req.put("k", password)
        val bytes = (req.toString() + "\n").toByteArray(Charsets.UTF_8)
        val reply = CompletableDeferred<JSONObject>()
        pending[id] = reply
        try {
            writeLock.withLock {
                val n = (mtu - 3).coerceAtLeast(20)
                var i = 0
                while (i < bytes.size) {
                    val chunk = bytes.copyOfRange(i, minOf(bytes.size, i + n))
                    val ack = CompletableDeferred<Boolean>()
                    writeAck = ack
                    if (!writeCharCompat(g, c, chunk)) throw ApiException(0, "Bluetooth write failed")
                    if (!withTimeout(4000) { ack.await() }) throw ApiException(0, "Bluetooth write rejected")
                    i += n
                }
            }
            val r = withTimeout(12000) { reply.await() }
            val code = r.optInt("c", 500)
            val d = r.opt("d")
            if (code != 200) {
                val msg = (d as? JSONObject)?.optString("error").orEmpty().ifEmpty { "Error $code" }
                throw ApiException(code, msg)
            }
            return d ?: JSONObject()
        } catch (e: TimeoutCancellationException) {
            throw ApiException(0, "Pico did not answer (timeout)")
        } finally {
            pending.remove(id)
        }
    }
}
