package com.picosa818.app

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.snapshots.SnapshotStateMap
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import org.json.JSONObject
import java.util.Locale

enum class FT { BOOL, TEXT, INT, DEC, PASSWORD }

data class FieldSpec(val key: String, val label: String, val type: FT)

/** Copies the fields of [src] named in [specs] into a string map for editing. */
fun loadFields(specs: List<FieldSpec>, src: JSONObject?, into: SnapshotStateMap<String, String>) {
    into.clear()
    if (src == null) return
    for (f in specs) {
        val v = src.opt(f.key) ?: continue
        into[f.key] = if (v is Double && f.type == FT.DEC) trimNum(v) else v.toString()
    }
}

/** Builds the JSON body from edited values; returns the label of the first invalid number, if any. */
fun buildFields(specs: List<FieldSpec>, values: Map<String, String>): Pair<JSONObject, String?> {
    val o = JSONObject()
    for (f in specs) {
        val v = values[f.key] ?: continue
        when (f.type) {
            FT.BOOL -> o.put(f.key, v == "true")
            FT.TEXT, FT.PASSWORD -> o.put(f.key, v.trim())
            FT.INT -> o.put(f.key, v.trim().toIntOrNull() ?: return o to f.label)
            FT.DEC -> o.put(f.key, v.trim().toDoubleOrNull() ?: return o to f.label)
        }
    }
    return o to null
}

fun trimNum(d: Double): String {
    val s = String.format(Locale.US, "%.5f", d).trimEnd('0')
    return if (s.endsWith(".")) s + "0" else s
}

fun fmtFreq(d: Double): String {
    val s = String.format(Locale.US, "%.4f", d)
    return if (s.endsWith("0")) s.dropLast(1) else s
}

@Composable
fun SettingsCard(
    title: String,
    specs: List<FieldSpec>,
    values: SnapshotStateMap<String, String>,
    footer: @Composable () -> Unit = {},
) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
            for (f in specs) Field(f, values)
            footer()
        }
    }
}

@Composable
fun Field(f: FieldSpec, values: SnapshotStateMap<String, String>) {
    if (f.type == FT.BOOL) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(f.label, Modifier.weight(1f))
            Switch(checked = values[f.key] == "true", onCheckedChange = { values[f.key] = it.toString() })
        }
    } else {
        OutlinedTextField(
            value = values[f.key] ?: "",
            onValueChange = { values[f.key] = it },
            label = { Text(f.label) },
            singleLine = true,
            visualTransformation = if (f.type == FT.PASSWORD) PasswordVisualTransformation() else VisualTransformation.None,
            keyboardOptions = KeyboardOptions(
                keyboardType = when (f.type) {
                    FT.INT -> KeyboardType.Number
                    FT.PASSWORD -> KeyboardType.Password
                    else -> KeyboardType.Text      // DEC uses text so "-" is always available
                }
            ),
            modifier = Modifier.fillMaxWidth(),
        )
    }
}
