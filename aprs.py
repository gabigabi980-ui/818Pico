# aprs.py - APRS formatting and parsing (pure Python, unit-tested on PC)
import math


# ------------------------------------------------------------ formatting
def fmt_lat(lat):
    h = "N" if lat >= 0 else "S"
    lat = abs(lat)
    d = int(lat)
    m = round((lat - d) * 60, 2)
    if m >= 60:
        d, m = d + 1, 0.0
    return "%02d%05.2f%s" % (d, m, h)


def fmt_lon(lon):
    h = "E" if lon >= 0 else "W"
    lon = abs(lon)
    d = int(lon)
    m = round((lon - d) * 60, 2)
    if m >= 60:
        d, m = d + 1, 0.0
    return "%03d%05.2f%s" % (d, m, h)


def b91(v, n):
    s = ""
    for _ in range(n):
        s = chr(33 + v % 91) + s
        v //= 91
    return s


def unb91(s):
    v = 0
    for ch in s:
        v = v * 91 + ord(ch) - 33
    return v


def pad9(call):
    return (call + "         ")[:9]


def source_call(a):
    call = a["callsign"].upper().strip()
    return call + ("-%d" % a["ssid"] if a["ssid"] else "")


def _alt(alt_m):
    return "/A=%06d" % max(0, int(alt_m * 3.28084 + 0.5)) if alt_m is not None else ""


def position_uncompressed(lat, lon, table, sym, comment="", course=None,
                          speed_kn=None, alt_m=None, messaging=False):
    s = ("=" if messaging else "!") + fmt_lat(lat) + (table[:1] or "/") + fmt_lon(lon) + (sym[:1] or "-")
    if course is not None and speed_kn is not None:
        s += "%03d/%03d" % (int(course) % 360 or 360, min(999, int(speed_kn + 0.5)))
    return s + _alt(alt_m) + comment[:36]


def position_compressed(lat, lon, table, sym, comment="", course=None,
                        speed_kn=None, alt_m=None, messaging=False):
    y = int(380926 * (90 - lat))
    x = int(190463 * (180 + lon))
    if course is not None and speed_kn is not None:
        c = (int(course) % 360) // 4
        sp = min(89, max(0, int(math.log(speed_kn + 1) / math.log(1.08) + 0.5)))
        cst = chr(33 + c) + chr(33 + sp) + chr(33 + 0x3A)   # current GPS fix, RMC, software
    else:
        cst = " sT"
    return (("=" if messaging else "!") + (table[:1] or "/") + b91(y, 4) + b91(x, 4)
            + (sym[:1] or "-") + cst + _alt(alt_m) + comment[:40])


def message(to, text, msgid=None):
    return ":%s:%s%s" % (pad9(to), text[:67], ("{" + msgid) if msgid else "")


# ------------------------------------------------------------ parsing
def _lat(s):
    s = s.replace(" ", "0")
    v = int(s[0:2]) + float(s[2:7]) / 60
    return -v if s[7] in "Ss" else v


def _lon(s):
    s = s.replace(" ", "0")
    v = int(s[0:3]) + float(s[3:8]) / 60
    return -v if s[8] in "Ww" else v


def _comment_alt(r, rest):
    i = rest.find("/A=")
    if i >= 0:
        try:
            r["alt"] = int(rest[i + 3:i + 9]) / 3.28084
            rest = rest[:i] + rest[i + 9:]
        except ValueError:
            pass
    return rest


def _pos(body, r):
    if body[0].isdigit() or body[0] == " ":
        r["lat"] = _lat(body[0:8])
        r["table"] = body[8]
        r["lon"] = _lon(body[9:18])
        r["sym"] = body[18]
        rest = body[19:]
        if len(rest) >= 7 and rest[3] == "/" and rest[:3].isdigit() and rest[4:7].isdigit():
            r["course"] = int(rest[:3]) % 360
            r["speed"] = int(rest[4:7])
            rest = rest[7:]
    else:
        r["table"] = body[0]
        r["lat"] = 90 - unb91(body[1:5]) / 380926
        r["lon"] = -180 + unb91(body[5:9]) / 190463
        r["sym"] = body[9]
        cs, t = body[10:12], body[12:13]
        rest = body[13:]
        if cs and cs[0] != " " and t:
            c, s = ord(cs[0]) - 33, ord(cs[1]) - 33
            if ((ord(t) - 33) >> 3) & 3 == 2:
                r["alt"] = 1.002 ** (c * 91 + s) / 3.28084
            elif 0 <= c <= 89:
                r["course"] = c * 4
                r["speed"] = round(1.08 ** s - 1, 1)
    r["comment"] = _comment_alt(r, rest).strip()


def _mice(info, dest, r):
    d = dest.split("-")[0]
    if len(d) < 6 or len(info) < 9:
        return
    dg = []
    for ch in d[:6]:
        if "0" <= ch <= "9":
            dg.append(ord(ch) - 48)
        elif "A" <= ch <= "J":
            dg.append(ord(ch) - 65)
        elif "P" <= ch <= "Y":
            dg.append(ord(ch) - 80)
        else:
            dg.append(0)
    lat = dg[0] * 10 + dg[1] + (dg[2] * 10 + dg[3] + (dg[4] * 10 + dg[5]) / 100) / 60
    r["lat"] = lat if d[3] >= "P" else -lat
    deg = ord(info[1]) - 28 + (100 if d[4] >= "P" else 0)
    if 180 <= deg <= 189:
        deg -= 80
    elif 190 <= deg <= 199:
        deg -= 190
    mins = ord(info[2]) - 28
    if mins >= 60:
        mins -= 60
    lon = deg + (mins + (ord(info[3]) - 28) / 100) / 60
    r["lon"] = -lon if d[5] >= "P" else lon
    sp, dc, se = ord(info[4]) - 28, ord(info[5]) - 28, ord(info[6]) - 28
    speed = sp * 10 + dc // 10
    course = (dc % 10) * 100 + se
    if speed >= 800:
        speed -= 800
    if course >= 400:
        course -= 400
    r["speed"], r["course"] = speed, course
    r["sym"], r["table"] = info[7], info[8]
    rest = info[9:]
    i = rest.find("}")
    if 3 <= i <= 4:
        r["alt"] = unb91(rest[i - 3:i]) - 10000
        rest = rest[i + 1:]
    elif rest[:1] in (">", "]", "`", "'"):
        rest = rest[1:]
    r["comment"] = rest.strip()


def parse(info, dest=""):
    """info: str. Returns dict with 'type' and any decoded fields."""
    r = {"type": "other"}
    if not info:
        return r
    t = info[0]
    try:
        if t in "!=/@":
            body = info[8:] if t in "/@" else info[1:]
            r["type"] = "position"
            _pos(body, r)
        elif t in "`'\x1c\x1d":
            r["type"] = "position"
            _mice(info, dest, r)
        elif t == ";" and len(info) > 18:
            r["type"] = "object"
            r["name"] = info[1:10].strip()
            r["killed"] = info[10] == "_"
            _pos(info[18:], r)
        elif t == ")":
            i = min([j for j in (info.find("!", 1), info.find("_", 1)) if j > 0] or [0])
            if i:
                r["type"] = "object"
                r["name"] = info[1:i].strip()
                _pos(info[i + 1:], r)
        elif t == ":" and len(info) >= 11 and info[10] == ":":
            r["type"] = "message"
            r["to"] = info[1:10].strip().upper()
            text = info[11:]
            i = text.rfind("{")
            if i >= 0 and text[:3] not in ("ack", "rej"):
                r["id"] = text[i + 1:].split("}")[0].strip()
                text = text[:i]
            r["text"] = text.strip()
        elif t == ">":
            r["type"] = "status"
            r["comment"] = info[1:].strip()
        elif info.startswith("T#"):
            r["type"] = "telemetry"
            r["comment"] = info
    except (ValueError, IndexError):
        r["error"] = True
    return r


def distance_bearing(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    km = 6371 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    brg = (math.degrees(math.atan2(y, x)) + 360) % 360
    return km, brg
