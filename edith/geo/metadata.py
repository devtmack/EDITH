"""Photo metadata: EXIF, GPS, XMP (including DJI drone fields), IPTC location, PNG text.

Everything here is read locally from the file. Nothing is sent anywhere.
"""

from __future__ import annotations

import hashlib
import io
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from PIL import Image, ImageOps

from .geomath import valid_coords

try:  # HEIC/HEIF (iPhone) support, if pillow-heif is installed
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:  # pragma: no cover - optional
    pass

# EXIF tag ids (main IFD, Exif sub-IFD, GPS sub-IFD)
_MAIN = {0x010E: "description", 0x010F: "make", 0x0110: "model", 0x0131: "software",
         0x0132: "modified", 0x013B: "artist", 0x8298: "copyright"}
_EXIF = {0x9003: "taken", 0x9004: "digitized", 0x9010: "offset", 0x9011: "offset_taken",
         0xA431: "body_serial", 0xA432: "lens_spec", 0xA433: "lens_make", 0xA434: "lens_model",
         0xA420: "image_unique_id", 0x920A: "focal_length", 0xA405: "focal_length_35mm",
         0xA430: "owner_name", 0x9286: "user_comment"}
_GPS_IFD, _EXIF_IFD = 0x8825, 0x8769

# Software that usually means the file was edited or re-exported, not straight off the camera.
_EDITORS = re.compile(r"photoshop|lightroom|gimp|snapseed|picsart|vsco|facetune|canva|affinity|"
                      r"pixelmator|luminar|capture one|darktable|paint\.net|instagram|meitu", re.I)

# File names that hint where a picture passed through.
_NAME_HINTS = [
    (re.compile(r"^IMG-\d{8}-WA\d+", re.I), "File name follows WhatsApp's pattern (received or saved from WhatsApp)."),
    (re.compile(r"^PXL_\d{8}_\d{6}", re.I), "File name follows Google Pixel camera's pattern."),
    (re.compile(r"^(IMG|DSC)_\d{8}_\d{6}", re.I), "File name looks like an Android camera name with date and time."),
    (re.compile(r"^IMG_\d{4}\b", re.I), "File name looks like an iPhone or camera default (IMG_1234)."),
    (re.compile(r"^DJI_\d{4}", re.I), "File name follows DJI drone pattern."),
    (re.compile(r"^Screenshot|^Screen Shot", re.I), "File is a screenshot, so camera metadata is not expected."),
    (re.compile(r"^\d{8,}_\d+_\d+_n\.", re.I), "File name looks like a Facebook/Instagram CDN download."),
    (re.compile(r"^photo_\d{4}-\d{2}-\d{2}_", re.I), "File name follows Telegram's export pattern."),
    (re.compile(r"^signal-\d{4}-\d{2}-\d{2}", re.I), "File name follows Signal's pattern."),
]


@dataclass
class GpsFix:
    lat: float
    lon: float
    altitude_m: float | None = None
    direction_deg: float | None = None  # which way the camera pointed
    direction_ref: str | None = None  # T = true north, M = magnetic
    accuracy_m: float | None = None
    utc: str | None = None  # GPS clock, UTC
    datum: str | None = None
    source: str = "exif"


@dataclass
class PhotoMetadata:
    sha256: str
    filename: str = ""
    format: str = ""
    width: int = 0
    height: int = 0
    camera: str = ""
    lens: str = ""
    software: str = ""
    taken_local: str | None = None
    utc_offset: str | None = None  # "+02:00"
    taken_utc: str | None = None
    gps: GpsFix | None = None
    place_text: dict[str, str] = field(default_factory=dict)  # IPTC/XMP city, country...
    drone: dict[str, Any] = field(default_factory=dict)
    tags: dict[str, str] = field(default_factory=dict)  # everything readable, for display
    clues: list[str] = field(default_factory=list)  # plain-language observations
    warnings: list[str] = field(default_factory=list)
    has_exif: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _num(v) -> float | None:
    try:
        if isinstance(v, tuple) and len(v) == 2:
            out = float(v[0]) / float(v[1]) if v[1] else None
        else:
            out = float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return None if out is None or math.isnan(out) or math.isinf(out) else out


def _dms(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (tuple, list)) and len(v) == 3:
        parts = [_num(x) for x in v]
        if any(p is None for p in parts):
            return None
        return parts[0] + parts[1] / 60 + parts[2] / 3600
    return _num(v)


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bytes):
        v = v.split(b"\x00", 1)[0] if v[:8] not in (b"ASCII\x00\x00\x00", b"UNICODE\x00") else v[8:]
        for enc in ("utf-8", "utf-16", "latin-1"):
            try:
                v = v.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    return str(v).replace("\x00", "").strip()


def _parse_exif_time(s: str | None) -> datetime | None:
    if not s:
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M:%S.%f"):
        try:
            return datetime.strptime(s.strip()[:26], fmt)
        except ValueError:
            continue
    return None


def _parse_offset(s: str | None) -> timedelta | None:
    m = re.fullmatch(r"\s*([+-])(\d{1,2}):?(\d{2})\s*", s or "")
    if not m:
        return None
    td = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
    return -td if m.group(1) == "-" else td


def _fmt_offset(td: timedelta) -> str:
    mins = int(round(td.total_seconds() / 60))
    sign = "-" if mins < 0 else "+"
    mins = abs(mins)
    return f"{sign}{mins // 60:02d}:{mins % 60:02d}"


# XMP: read as text with regexes, so a hostile file can't exploit an XML parser.
_XMP_RE = re.compile(rb"<x:xmpmeta.*?</x:xmpmeta>", re.S)
_XMP_KEYS = {
    "photoshop:City": "city", "photoshop:State": "state", "photoshop:Country": "country",
    "Iptc4xmpCore:Location": "sublocation", "Iptc4xmpCore:CountryCode": "country_code",
    "Iptc4xmpExt:Sublocation": "sublocation", "Iptc4xmpExt:City": "city",
    "Iptc4xmpExt:CountryName": "country", "Iptc4xmpExt:ProvinceState": "state",
    "dc:description": "description", "exif:GPSLatitude": "xmp_lat", "exif:GPSLongitude": "xmp_lon",
    "drone-dji:GpsLatitude": "dji_lat", "drone-dji:GpsLongitude": "dji_lon",
    "drone-dji:GpsLongtitude": "dji_lon",  # DJI's own typo, seen in real files
    "drone-dji:AbsoluteAltitude": "dji_abs_alt", "drone-dji:RelativeAltitude": "dji_rel_alt",
    "drone-dji:FlightYawDegree": "dji_flight_yaw", "drone-dji:GimbalYawDegree": "dji_gimbal_yaw",
    "drone-dji:GimbalPitchDegree": "dji_gimbal_pitch",
    "xmp:CreatorTool": "creator_tool", "photoshop:DateCreated": "date_created",
}


def read_xmp(raw: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    m = _XMP_RE.search(raw)
    if not m:
        return out
    xmp = m.group(0).decode("utf-8", "replace")
    for key, name in _XMP_KEYS.items():
        k = re.escape(key)
        hit = re.search(k + r'\s*=\s*"([^"]*)"', xmp) or re.search(
            r"<" + k + r">\s*(?:<rdf:(?:Alt|Seq|Bag)>\s*<rdf:li[^>]*>)?([^<]*)<", xmp
        )
        if hit and hit.group(1).strip():
            out.setdefault(name, hit.group(1).strip()[:300])
    return out


def _xmp_coord(s: str) -> float | None:
    """XMP GPS is either decimal or "41,51.18N" (degrees, decimal minutes, hemisphere)."""
    s = s.strip()
    m = re.fullmatch(r"(\d+),(\d+(?:\.\d+)?)(?:,(\d+(?:\.\d+)?))?([NSEW])", s)
    if m:
        v = float(m.group(1)) + float(m.group(2)) / 60 + (float(m.group(3) or 0) / 3600)
        return -v if m.group(4) in "SW" else v
    try:
        return float(s)
    except ValueError:
        return None


def _iptc(img: Image.Image) -> dict[str, str]:
    try:
        from PIL import IptcImagePlugin

        info = IptcImagePlugin.getiptcinfo(img) or {}
    except Exception:
        return {}
    names = {(2, 90): "city", (2, 92): "sublocation", (2, 95): "state", (2, 100): "country_code",
             (2, 101): "country", (2, 120): "caption", (2, 80): "byline", (2, 25): "keywords"}
    out = {}
    for key, name in names.items():
        v = info.get(key)
        if v is None:
            continue
        if isinstance(v, list):
            v = ", ".join(_text(x) for x in v)
        v = _text(v)
        if v:
            out[name] = v[:300]
    return out


def open_oriented(data: bytes) -> Image.Image:
    """Open an image and turn it upright according to its EXIF orientation."""
    img = Image.open(io.BytesIO(data))
    img.load()
    return ImageOps.exif_transpose(img)


def extract(data: bytes, filename: str = "") -> PhotoMetadata:
    md = PhotoMetadata(sha256=hashlib.sha256(data).hexdigest(), filename=filename)
    img = Image.open(io.BytesIO(data))
    md.format, (md.width, md.height) = (img.format or ""), img.size

    exif = img.getexif()
    main = {name: _text(exif.get(tag)) for tag, name in _MAIN.items() if exif.get(tag) not in (None, b"", "")}
    sub = exif.get_ifd(_EXIF_IFD) if exif else {}
    ex = {name: _text(sub.get(tag)) for tag, name in _EXIF.items() if sub.get(tag) not in (None, b"", "")}
    gps = exif.get_ifd(_GPS_IFD) if exif else {}
    md.has_exif = bool(main or ex or gps)

    md.camera = " ".join(x for x in (main.get("make", ""), main.get("model", "")) if x).strip()
    if md.camera and main.get("make") and main.get("model", "").lower().startswith(main["make"].lower()):
        md.camera = main["model"]
    md.lens = ex.get("lens_model", "")
    md.software = main.get("software", "")
    for k, v in {**main, **ex}.items():
        if k not in ("user_comment",) or len(v) < 200:
            md.tags[k] = v[:200]

    # Time: local clock, its UTC offset, and the GPS clock (UTC).
    taken = _parse_exif_time(ex.get("taken") or ex.get("digitized") or main.get("modified"))
    offset = _parse_offset(ex.get("offset_taken") or ex.get("offset"))
    if taken:
        md.taken_local = taken.strftime("%Y-%m-%d %H:%M:%S")

    # GPS
    lat, lon = _dms(gps.get(2)), _dms(gps.get(4))
    if lat is not None and lon is not None:
        if str(_text(gps.get(1))).upper().startswith("S"):
            lat = -lat
        if str(_text(gps.get(3))).upper().startswith("W"):
            lon = -lon
        gps_utc = None
        if gps.get(29) and gps.get(7):
            try:
                hms = [_num(x) for x in gps.get(7)]
                d = datetime.strptime(_text(gps.get(29)), "%Y:%m:%d")
                gps_utc = d.replace(tzinfo=timezone.utc) + timedelta(hours=hms[0], minutes=hms[1], seconds=hms[2])
            except Exception:
                gps_utc = None
        alt = _num(gps.get(6))
        if alt is not None and gps.get(5) in (1, b"\x01"):
            alt = -alt
        fix = GpsFix(
            lat=round(lat, 7), lon=round(lon, 7), altitude_m=round(alt, 1) if alt is not None else None,
            direction_deg=_num(gps.get(17)), direction_ref=_text(gps.get(16)) or None,
            accuracy_m=_num(gps.get(31)), utc=gps_utc.strftime("%Y-%m-%d %H:%M:%S") if gps_utc else None,
            datum=_text(gps.get(18)) or None,
        )
        if valid_coords(fix.lat, fix.lon):
            md.gps = fix
        else:
            md.warnings.append("GPS tags are present but hold 0,0 or an impossible value (no real fix).")
        if gps_utc and taken and offset is None:
            # The camera's local clock minus the GPS UTC clock gives the time zone it was set to.
            diff = taken.replace(tzinfo=timezone.utc) - gps_utc
            q = timedelta(minutes=15 * round(diff.total_seconds() / 900))
            if abs(diff - q) < timedelta(minutes=10) and abs(q) <= timedelta(hours=14):
                offset = q
                md.clues.append(f"Camera clock vs GPS clock: the camera was set to UTC{_fmt_offset(q)}. "
                                "Travellers often leave it on home time, so this can hint where the owner lives.")

    if offset is not None:
        md.utc_offset = _fmt_offset(offset)
        if taken:
            md.taken_utc = (taken - offset).strftime("%Y-%m-%d %H:%M:%S")
    elif md.gps and md.gps.utc:
        md.taken_utc = md.gps.utc

    # XMP / IPTC / drone
    xmp = read_xmp(data)
    md.place_text.update({k: v for k, v in _iptc(img).items() if k in ("city", "sublocation", "state", "country", "country_code")})
    for k in ("city", "sublocation", "state", "country", "country_code"):
        if xmp.get(k):
            md.place_text.setdefault(k, xmp[k])
    if xmp.get("creator_tool") and not md.software:
        md.software = xmp["creator_tool"]
    if not md.gps:
        for la_k, lo_k, src in (("dji_lat", "dji_lon", "xmp-dji"), ("xmp_lat", "xmp_lon", "xmp")):
            if xmp.get(la_k) and xmp.get(lo_k):
                la, lo = _xmp_coord(xmp[la_k]), _xmp_coord(xmp[lo_k])
                if la is not None and lo is not None and valid_coords(la, lo):
                    md.gps = GpsFix(lat=round(la, 7), lon=round(lo, 7), source=src)
                    break
    for k in ("dji_abs_alt", "dji_rel_alt", "dji_flight_yaw", "dji_gimbal_yaw", "dji_gimbal_pitch"):
        if xmp.get(k):
            md.drone[k[4:]] = xmp[k]
    if md.drone:
        if md.gps and md.gps.direction_deg is None and md.drone.get("gimbal_yaw"):
            md.gps.direction_deg = _num(md.drone["gimbal_yaw"])
        md.clues.append("Drone photo: flight altitude and camera heading are in the XMP data.")

    # PNG text chunks and similar
    for k, v in (img.info or {}).items():
        if isinstance(v, str) and k.lower() not in ("icc_profile", "exif", "xml:com.adobe.xmp") and v.strip():
            md.tags[f"info:{k}"] = v.strip()[:200]

    # Plain-language clues and warnings
    if md.gps:
        how = "GPS in EXIF" if md.gps.source == "exif" else f"GPS in {md.gps.source.upper()} data"
        acc = f", stated accuracy {md.gps.accuracy_m:.0f} m" if md.gps.accuracy_m else ""
        md.clues.insert(0, f"{how}: {md.gps.lat:.6f}, {md.gps.lon:.6f}{acc}.")
        if md.gps.direction_deg is not None:
            md.gps.direction_deg = round(md.gps.direction_deg % 360, 1)
            md.clues.append(f"Camera was pointing {md.gps.direction_deg:.0f} degrees "
                            f"({'true' if md.gps.direction_ref != 'M' else 'magnetic'} north reference).")
    if md.place_text:
        md.clues.append("Location text written into the file: " + ", ".join(
            f"{k}={v}" for k, v in md.place_text.items()) + " (typed by a person or app; verify).")
    if md.utc_offset and not any("GPS clock" in c for c in md.clues):
        md.clues.append(f"Camera recorded UTC offset {md.utc_offset}, which narrows the time zone.")
    if not md.has_exif and not xmp:
        md.warnings.append("No EXIF or XMP at all. Common after upload to social media or messaging apps, "
                           "screenshots, or deliberate stripping.")
    elif md.has_exif and not md.gps:
        md.clues.append("Camera metadata is present but there is no GPS fix (location off, or GPS removed).")
    if md.software and _EDITORS.search(md.software):
        md.warnings.append(f"Edited or re-exported with {md.software}; metadata may have been changed.")
    if main.get("modified") and ex.get("taken") and main["modified"] != ex["taken"]:
        md.clues.append(f"File modified time ({main['modified']}) differs from capture time ({ex['taken']}).")
    if ex.get("body_serial"):
        md.clues.append("Camera serial number present: it can link this photo to others from the same camera.")
    for pattern, hint in _NAME_HINTS:
        if filename and pattern.search(filename):
            md.clues.append(hint)
            break
    return md
