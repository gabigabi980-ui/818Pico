package com.picosa818.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.location.Location
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.List
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Slider
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { AppTheme { App() } }
    }
}

@Composable
fun AppTheme(content: @Composable () -> Unit) {
    val teal = Color(0xFF3FB6A8)
    MaterialTheme(
        colorScheme = if (isSystemInDarkTheme())
            darkColorScheme(primary = teal, secondary = teal)
        else lightColorScheme(primary = Color(0xFF00796B), secondary = Color(0xFF00796B)),
        content = content,
    )
}

private val TABS = listOf("Radio", "Channels", "APRS", "System")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun App(vm: MainViewModel = viewModel()) {
    val link by vm.ble.link.collectAsStateWithLifecycle()
    val snack = remember { SnackbarHostState() }
    var tab by rememberSaveable { mutableIntStateOf(0) }
    LaunchedEffect(Unit) { vm.toast.collect { snack.showSnackbar(it) } }

    Scaffold(
        snackbarHost = { SnackbarHost(snack) },
        topBar = {
            if (link == Link.READY) {
                val radio = vm.meter ?: vm.status?.optJSONObject("radio")
                TopAppBar(
                    title = { Text(vm.ble.deviceName) },
                    actions = {
                        val (label, color) = when {
                            radio == null -> "…" to MaterialTheme.colorScheme.outline
                            radio.optBoolean("tx") -> "TX" to Color(0xFFE5534B)
                            radio.optBoolean("busy") -> "RX" to Color(0xFFE3B341)
                            else -> "IDLE" to MaterialTheme.colorScheme.outline
                        }
                        Text(label, color = color, fontWeight = FontWeight.Bold, modifier = Modifier.padding(end = 16.dp))
                    },
                )
            }
        },
        bottomBar = {
            if (link == Link.READY) {
                NavigationBar {
                    val icons = listOf(Icons.Filled.Home, Icons.Filled.List, Icons.Filled.LocationOn, Icons.Filled.Settings)
                    TABS.forEachIndexed { i, t ->
                        NavigationBarItem(
                            selected = tab == i,
                            onClick = { tab = i },
                            icon = { Icon(icons[i], contentDescription = t) },
                            label = { Text(t) },
                        )
                    }
                }
            }
        },
    ) { pad ->
        Box(Modifier.padding(pad).fillMaxSize()) {
            if (link != Link.READY) {
                ConnectScreen(vm, link)
            } else if (vm.config == null) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
            } else {
                when (tab) {
                    0 -> RadioTab(vm)
                    1 -> ChannelsTab(vm)
                    2 -> AprsTab(vm)
                    else -> SystemTab(vm)
                }
            }
        }
    }
}

// ---------------------------------------------------------------- connect
@Composable
fun ConnectScreen(vm: MainViewModel, link: Link) {
    val found by vm.ble.found.collectAsStateWithLifecycle()
    var password by rememberSaveable { mutableStateOf(vm.ble.password) }
    val perms = if (Build.VERSION.SDK_INT >= 31)
        arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)
    else arrayOf(Manifest.permission.ACCESS_FINE_LOCATION)
    val scope = rememberCoroutineScope()
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { res ->
        if (res.values.all { it }) vm.ble.startScan()
        else scope.launch { vm.toast.emit("Bluetooth permission is needed to find the Pico") }
    }

    Column(Modifier.fillMaxSize().padding(20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Spacer(Modifier.height(24.dp))
        Text("Pico SA818", style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold)
        Text(
            "Connect over Bluetooth to manage channels and settings.",
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        OutlinedTextField(
            value = password,
            onValueChange = { password = it },
            label = { Text("Pico web password (if set)") },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            modifier = Modifier.fillMaxWidth(),
        )
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            if (link == Link.SCANNING) {
                OutlinedButton(onClick = { vm.ble.stopScan() }) { Text("Stop") }
                CircularProgressIndicator(Modifier.padding(start = 8.dp))
            } else {
                Button(onClick = { launcher.launch(perms) }, enabled = link == Link.IDLE) { Text("Scan for Pico") }
            }
            if (link == Link.CONNECTING) Text("Connecting…")
        }
        LazyColumn(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            items(found, key = { it.device.address }) { f ->
                Card(
                    Modifier.fillMaxWidth().clickable(enabled = link != Link.CONNECTING) {
                        vm.ble.password = password
                        vm.ble.connect(f)
                    }
                ) {
                    ListItem(
                        headlineContent = { Text(f.name, fontWeight = FontWeight.SemiBold) },
                        supportingContent = { Text(f.device.address) },
                        trailingContent = { Text("${f.rssi} dBm") },
                    )
                }
            }
        }
        if (link == Link.SCANNING && found.isEmpty()) {
            Text("Searching… make sure the Pico is powered and \"BLE config\" is enabled.",
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

// ---------------------------------------------------------------- radio
@Composable
fun RadioTab(vm: MainViewModel) {
    val cfg = vm.config ?: return
    val radioStatus = vm.status?.optJSONObject("radio")
    val ch = radioStatus?.optJSONObject("ch")
    val r = cfg.getJSONObject("radio")
    val channels = cfg.getJSONArray("channels")

    var volume by remember(cfg) { mutableFloatStateOf(r.optInt("volume", 6).toFloat()) }
    var squelch by remember(cfg) { mutableFloatStateOf(r.optInt("squelch", 4).toFloat()) }
    var high by remember(cfg) { mutableStateOf(r.optString("power") == "high") }
    var wide by remember(cfg) { mutableStateOf(r.optInt("bandwidth", 1) == 1) }
    val sw = remember(cfg) {
        mutableStateMapOf<String, Boolean>().apply {
            for (k in listOf("emphasis", "highpass", "lowpass", "tail")) put(k, r.optBoolean(k))
        }
    }

    Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer)) {
            Column(Modifier.fillMaxWidth().padding(16.dp)) {
                Text("Channel ${(radioStatus?.optInt("channel") ?: 0) + 1}", style = MaterialTheme.typography.labelLarge)
                Text(ch?.optString("name") ?: "—", style = MaterialTheme.typography.displaySmall, fontWeight = FontWeight.Bold)
                if (ch != null) {
                    Text("${fmtFreq(ch.optDouble("rx"))} MHz", style = MaterialTheme.typography.titleLarge)
                    val sub = buildString {
                        append(if (ch.optDouble("tx") != ch.optDouble("rx")) "TX ${fmtFreq(ch.optDouble("tx"))}" else "Simplex")
                        if (ch.optDouble("ctcss_tx") > 0) append(" · tone ${ch.optDouble("ctcss_tx")}")
                        append(" · ${radioStatus?.optString("power").orEmpty()} power")
                    }
                    Text(sub, style = MaterialTheme.typography.bodyMedium)
                    val err = radioStatus?.optString("error").orEmpty()
                    if (err.isNotEmpty()) Text("⚠ $err", color = MaterialTheme.colorScheme.error)
                }
                Spacer(Modifier.height(10.dp))
                SMeter(vm.meter?.optInt("s", 0) ?: radioStatus?.optInt("s", 0) ?: 0)
            }
        }

        Text("Tune", style = MaterialTheme.typography.titleMedium)
        Card(Modifier.fillMaxWidth()) {
            Column {
                for (i in 0 until channels.length()) {
                    val c = channels.getJSONObject(i)
                    ListItem(
                        headlineContent = { Text("${i + 1}. ${c.optString("name")}", fontWeight = FontWeight.SemiBold) },
                        supportingContent = {
                            Text(fmtFreq(c.optDouble("rx")) + if (c.optDouble("tx") != c.optDouble("rx")) "  (TX ${fmtFreq(c.optDouble("tx"))})" else "")
                        },
                        trailingContent = {
                            RadioButton(selected = radioStatus?.optInt("channel") == i, onClick = { vm.selectChannel(i) })
                        },
                        modifier = Modifier.clickable { vm.selectChannel(i) },
                    )
                }
            }
        }

        Text("Radio settings", style = MaterialTheme.typography.titleMedium)
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("Volume ${volume.toInt()}")
                Slider(value = volume, onValueChange = { volume = it }, valueRange = 1f..8f, steps = 6)
                Text("Squelch ${squelch.toInt()}")
                Slider(value = squelch, onValueChange = { squelch = it }, valueRange = 0f..8f, steps = 7)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(selected = high, onClick = { high = true }, label = { Text("1 W") })
                    FilterChip(selected = !high, onClick = { high = false }, label = { Text("0.5 W") })
                    Spacer(Modifier.width(12.dp))
                    FilterChip(selected = wide, onClick = { wide = true }, label = { Text("25 kHz") })
                    FilterChip(selected = !wide, onClick = { wide = false }, label = { Text("12.5") })
                }
                val names = mapOf("emphasis" to "Pre/de-emphasis", "highpass" to "High-pass filter",
                    "lowpass" to "Low-pass filter", "tail" to "Squelch tail elimination")
                for ((k, label) in names) {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text(label, Modifier.weight(1f))
                        Switch(checked = sw[k] == true, onCheckedChange = { sw[k] = it })
                    }
                }
                Button(
                    enabled = !vm.busy,
                    onClick = {
                        val body = JSONObject()
                            .put("volume", volume.toInt()).put("squelch", squelch.toInt())
                            .put("power", if (high) "high" else "low").put("bandwidth", if (wide) 1 else 0)
                        sw.forEach { (k, v) -> body.put(k, v) }
                        vm.saveRadio(body)
                    },
                ) { Text("Apply") }
            }
        }
    }
}

/** 9-step S-meter; completely empty when idle (s = 0). */
@Composable
fun SMeter(s: Int) {
    Row(verticalAlignment = Alignment.Bottom, modifier = Modifier.height(28.dp)) {
        Text("Signal", style = MaterialTheme.typography.labelMedium, modifier = Modifier.width(56.dp))
        for (i in 0 until 9) {
            val color = when {
                i < s && i < 6 -> MaterialTheme.colorScheme.primary
                i < s && i < 8 -> Color(0xFFE3B341)
                i < s -> Color(0xFFE5534B)
                s > 0 -> MaterialTheme.colorScheme.outlineVariant
                else -> Color.Transparent
            }
            Box(
                Modifier.padding(end = 3.dp).width(12.dp).height((8 + i * 2).dp)
                    .background(color, RoundedCornerShape(2.dp))
            )
        }
        if (s > 0) Text("  S$s", fontWeight = FontWeight.Bold)
    }
}

// ---------------------------------------------------------------- channels
class ChEdit(name: String, rx: String, tx: String, toneTx: Double, toneRx: Double) {
    var name by mutableStateOf(name)
    var rx by mutableStateOf(rx)
    var tx by mutableStateOf(tx)
    var toneTx by mutableStateOf(toneTx)
    var toneRx by mutableStateOf(toneRx)
}

@Composable
fun ChannelsTab(vm: MainViewModel) {
    val cfg = vm.config ?: return
    val tones = remember(cfg) {
        val a = cfg.optJSONArray("ctcss_list") ?: JSONArray()
        List(a.length()) { a.getDouble(it) }
    }
    val band = cfg.getJSONObject("radio").optString("band", "VHF")
    val limits = cfg.optJSONObject("bands")?.optJSONArray(band)
    val list = remember(cfg) {
        mutableStateListOf<ChEdit>().apply {
            val a = cfg.getJSONArray("channels")
            for (i in 0 until a.length()) {
                val c = a.getJSONObject(i)
                add(ChEdit(c.optString("name"), fmtFreq(c.optDouble("rx")), fmtFreq(c.optDouble("tx")),
                    c.optDouble("ctcss_tx", 0.0), c.optDouble("ctcss_rx", 0.0)))
            }
        }
    }
    val scope = rememberCoroutineScope()

    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item {
            Text(
                "Band $band" + (limits?.let { " (${it.optDouble(0)}–${it.optDouble(1)} MHz)" } ?: "") +
                    " · names up to 8 characters show full size on the OLED",
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.padding(top = 12.dp),
            )
        }
        itemsIndexed(list) { i, c ->
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        OutlinedTextField(
                            value = c.name, onValueChange = { c.name = it.take(12) },
                            label = { Text("Name ${i + 1}") }, singleLine = true, modifier = Modifier.weight(1f),
                        )
                        IconButton(onClick = { list.removeAt(i) }, enabled = list.size > 1) {
                            Icon(Icons.Filled.Delete, contentDescription = "Delete")
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(
                            value = c.rx, onValueChange = { c.rx = it }, label = { Text("RX MHz") }, singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.weight(1f),
                        )
                        OutlinedTextField(
                            value = c.tx, onValueChange = { c.tx = it }, label = { Text("TX MHz") }, singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.weight(1f),
                        )
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        ToneMenu("TX tone", c.toneTx, tones) { c.toneTx = it }
                        ToneMenu("RX tone", c.toneRx, tones) { c.toneRx = it }
                        TextButton(onClick = { c.tx = c.rx }) { Text("Simplex") }
                    }
                }
            }
        }
        item {
            Row(Modifier.padding(bottom = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = {
                    val last = list.lastOrNull()
                    list.add(ChEdit("NEW", last?.rx ?: "146.52", last?.rx ?: "146.52", 0.0, 0.0))
                }) { Text("+ Add channel") }
                Button(enabled = !vm.busy, onClick = {
                    val out = ArrayList<JSONObject>()
                    for (c in list) {
                        val rx = c.rx.trim().toDoubleOrNull()
                        val tx = c.tx.trim().toDoubleOrNull()
                        if (rx == null || tx == null || c.name.isBlank()) {
                            scope.launch { vm.toast.emit("Check name/frequencies of \"${c.name}\"") }
                            return@Button
                        }
                        out.add(JSONObject().put("name", c.name.trim()).put("rx", rx).put("tx", tx)
                            .put("ctcss_tx", c.toneTx).put("ctcss_rx", c.toneRx))
                    }
                    vm.saveChannels(out)
                }) { Text("Save to Pico") }
            }
        }
    }
}

@Composable
fun ToneMenu(label: String, value: Double, tones: List<Double>, onPick: (Double) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        AssistChip(onClick = { open = true }, label = { Text("$label: " + if (value > 0) "$value" else "none") })
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            DropdownMenuItem(text = { Text("none") }, onClick = { onPick(0.0); open = false })
            for (t in tones) DropdownMenuItem(text = { Text("$t Hz") }, onClick = { onPick(t); open = false })
        }
    }
}

// ---------------------------------------------------------------- APRS
private val APRS_BEACON = listOf(
    FieldSpec("enabled", "Beacon enabled", FT.BOOL),
    FieldSpec("callsign", "Callsign", FT.TEXT),
    FieldSpec("ssid", "SSID (0-15)", FT.INT),
    FieldSpec("freq", "APRS frequency MHz", FT.DEC),
    FieldSpec("interval", "Interval (s, ≥60)", FT.INT),
    FieldSpec("path", "Path", FT.TEXT),
    FieldSpec("symbol_table", "Symbol table (/ or \\)", FT.TEXT),
    FieldSpec("symbol", "Symbol ([ person, > car, - house)", FT.TEXT),
    FieldSpec("comment", "Comment", FT.TEXT),
    FieldSpec("compressed", "Compressed position", FT.BOOL),
    FieldSpec("status_text", "Periodic status text", FT.TEXT),
    FieldSpec("status_interval", "Status interval (s, 0 = off)", FT.INT),
)
private val APRS_POS = listOf(
    FieldSpec("lat", "Latitude", FT.DEC),
    FieldSpec("lon", "Longitude", FT.DEC),
    FieldSpec("use_gps", "Use GPS module position", FT.BOOL),
)
private val APRS_SMART = listOf(
    FieldSpec("smart", "SmartBeaconing", FT.BOOL),
    FieldSpec("sb_fast_speed", "Fast speed km/h", FT.INT),
    FieldSpec("sb_fast_rate", "Fast rate s", FT.INT),
    FieldSpec("sb_slow_speed", "Slow speed km/h", FT.INT),
    FieldSpec("sb_slow_rate", "Slow rate s", FT.INT),
    FieldSpec("sb_turn_angle", "Min turn angle °", FT.INT),
    FieldSpec("sb_turn_time", "Min turn time s", FT.INT),
)
private val APRS_RX = listOf(
    FieldSpec("rx", "APRS receive (reboot to apply)", FT.BOOL),
    FieldSpec("digi", "Fill-in digipeater (WIDE1-1)", FT.BOOL),
    FieldSpec("digi_wide", "Also WIDE2-N", FT.BOOL),
    FieldSpec("telem", "Telemetry", FT.BOOL),
    FieldSpec("telem_interval", "Telemetry interval s", FT.INT),
    FieldSpec("batt_divider", "Battery divider ratio", FT.DEC),
    FieldSpec("txdelay", "TX delay ms", FT.INT),
    FieldSpec("level", "TX audio level %", FT.INT),
)
private val APRS_ALL = APRS_BEACON + APRS_POS + APRS_SMART + APRS_RX

@SuppressLint("MissingPermission")
private fun lastLocation(ctx: Context): Location? {
    val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager
    return listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.PASSIVE_PROVIDER)
        .mapNotNull { p -> runCatching { lm.getLastKnownLocation(p) }.getOrNull() }
        .maxByOrNull { it.time }
}

@Composable
fun AprsTab(vm: MainViewModel) {
    val cfg = vm.config ?: return
    val values = remember(cfg) { mutableStateMapOf<String, String>().also { loadFields(APRS_ALL, cfg.optJSONObject("aprs"), it) } }
    val a = vm.status?.optJSONObject("aprs")
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var statusText by remember { mutableStateOf("") }
    val locPerm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        val loc = if (ok) lastLocation(ctx) else null
        if (loc != null) {
            values["lat"] = trimNum(loc.latitude)
            values["lon"] = trimNum(loc.longitude)
        } else scope.launch { vm.toast.emit("No phone location available") }
    }

    Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (a != null) {
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp)) {
                    Text("Sent ${a.optInt("tx_count")} · heard ${a.optInt("rx_count")} · digi ${a.optInt("digi_count")}",
                        fontWeight = FontWeight.SemiBold)
                    if (!a.isNull("last_age")) Text("Last beacon ${a.optInt("last_age")} s ago")
                    if (!a.isNull("next_in")) Text("Next in ${a.optInt("next_in")} s")
                    val echo = a.optString("digi_echo")
                    if (echo.isNotEmpty()) Text("Digipeated by $echo")
                    val err = a.optString("error")
                    if (err.isNotEmpty()) Text("⚠ $err", color = MaterialTheme.colorScheme.error)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 8.dp)) {
                        Button(onClick = { vm.sendBeacon() }) { Text("Beacon now") }
                    }
                }
            }
        }
        SettingsCard("Beacon", APRS_BEACON, values)
        SettingsCard("Position", APRS_POS, values) {
            OutlinedButton(onClick = { locPerm.launch(Manifest.permission.ACCESS_FINE_LOCATION) }) {
                Text("Use phone location")
            }
        }
        SettingsCard("SmartBeaconing (needs GPS)", APRS_SMART, values)
        SettingsCard("Receive · digipeater · telemetry · modem", APRS_RX, values)
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(value = statusText, onValueChange = { statusText = it.take(62) },
                    label = { Text("One-off status text") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                OutlinedButton(onClick = { if (statusText.isNotBlank()) vm.sendStatus(statusText) }) { Text("Send status") }
            }
        }
        Button(enabled = !vm.busy, modifier = Modifier.fillMaxWidth(), onClick = {
            val (body, bad) = buildFields(APRS_ALL, values)
            if (bad != null) scope.launch { vm.toast.emit("Invalid number: $bad") } else vm.saveAprs(body)
        }) { Text("Save APRS settings") }
        Spacer(Modifier.height(8.dp))
    }
}

// ---------------------------------------------------------------- system
private val KISS = listOf(
    FieldSpec("ble", "Bluetooth LE KISS TNC", FT.BOOL),
    FieldSpec("ble_config", "BLE config (this app)", FT.BOOL),
    FieldSpec("ble_name", "Bluetooth name", FT.TEXT),
    FieldSpec("tcp", "KISS over TCP (Wi-Fi)", FT.BOOL),
    FieldSpec("tcp_port", "TCP port", FT.INT),
    FieldSpec("on_channel", "App packets on current channel", FT.BOOL),
    FieldSpec("pause_beacon", "Pause own beacons while app connected", FT.BOOL),
)

@Composable
fun SystemTab(vm: MainViewModel) {
    val cfg = vm.config ?: return
    val kiss = remember(cfg) { mutableStateMapOf<String, String>().also { loadFields(KISS, cfg.optJSONObject("kiss"), it) } }
    var ssid by remember(cfg) { mutableStateOf(cfg.optJSONObject("wifi")?.optString("ssid").orEmpty()) }
    var wpw by remember { mutableStateOf("") }
    var confirmReboot by remember { mutableStateOf(false) }
    val s = vm.status
    val scope = rememberCoroutineScope()

    Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("Device", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
                val r = s?.optJSONObject("radio")
                val net = s?.optJSONObject("net")
                val aprs = s?.optJSONObject("aprs")
                Text("SA818: " + (r?.optString("version")?.ifEmpty { null } ?: "?") + if (r?.optBoolean("ok") == true) " (OK)" else "")
                Text("Wi-Fi: ${net?.optString("mode") ?: "-"} ${net?.optString("ssid") ?: ""}  ${net?.optString("ip") ?: ""}")
                Text("Uptime: ${(s?.optInt("uptime") ?: 0) / 60} min")
                if (aprs != null && !aprs.isNull("battery")) Text("Battery: %.2f V".format(aprs.optDouble("battery")))
                val tnc = s?.optJSONObject("tnc")
                if (tnc != null) Text("KISS: BLE ${if (tnc.optBoolean("ble_connected")) "linked" else "idle"} · TCP clients ${tnc.optInt("tcp_clients")}")
            }
        }
        SettingsCard("KISS TNC / Bluetooth (reboot to apply)", KISS, kiss) {
            Button(enabled = !vm.busy, onClick = {
                val (body, bad) = buildFields(KISS, kiss)
                if (bad != null) scope.launch { vm.toast.emit("Invalid number: $bad") } else vm.saveKiss(body)
            }) { Text("Save TNC settings") }
        }
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Wi-Fi", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
                OutlinedTextField(value = ssid, onValueChange = { ssid = it }, label = { Text("SSID") },
                    singleLine = true, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(value = wpw, onValueChange = { wpw = it }, label = { Text("Password (blank = unchanged)") },
                    singleLine = true, visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), modifier = Modifier.fillMaxWidth())
                Button(enabled = !vm.busy, onClick = { vm.saveWifi(ssid, wpw) }) { Text("Save Wi-Fi") }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { vm.ble.disconnect() }) { Text("Disconnect") }
            Button(onClick = { confirmReboot = true }) { Text("Reboot Pico") }
        }
        Spacer(Modifier.height(8.dp))
    }
    if (confirmReboot) {
        AlertDialog(
            onDismissRequest = { confirmReboot = false },
            title = { Text("Reboot the Pico?") },
            text = { Text("The Bluetooth link will drop; reconnect after ~10 seconds.") },
            confirmButton = { TextButton(onClick = { confirmReboot = false; vm.reboot() }) { Text("Reboot") } },
            dismissButton = { TextButton(onClick = { confirmReboot = false }) { Text("Cancel") } },
        )
    }
}
