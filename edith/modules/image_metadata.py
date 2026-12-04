"""Photo metadata: EXIF, GPS, XMP, IPTC. Always on; nothing leaves the server."""

from __future__ import annotations

from ..geo import storage
from ..geo.metadata import extract
from ..geo.pipeline import edited
from ..geo.scoring import from_exif
from . import Finding, Module, ModuleResult


def osm_url(lat: float, lon: float, zoom: int = 17) -> str:
    return f"https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map={zoom}/{lat:.6f}/{lon:.6f}"


class ImageMetadataModule(Module):
    name = "image_metadata"
    label = "Photo metadata (EXIF/GPS)"
    kinds = ("image",)
    description = "Reads camera, time and GPS data written into the file. Runs locally."

    def run(self, query, settings) -> ModuleResult:
        data, side = storage.load(settings.db_path, query)
        md = extract(data, side.get("filename", ""))
        findings = []
        if md.gps:
            c = from_exif(md.gps.lat, md.gps.lon, md.gps.accuracy_m, edited(md), md.gps.source)
            findings.append(Finding(
                site=f"GPS in file ({md.gps.source.upper()})", url=osm_url(md.gps.lat, md.gps.lon),
                confidence=c.label, summary=f"{md.gps.lat:.6f}, {md.gps.lon:.6f}",
                data={"kind": "geo_candidate", **c.to_dict(),
                      "locations": [f"{md.gps.lat:.5f}, {md.gps.lon:.5f}"]}))
        if md.place_text:
            findings.append(Finding(
                site="Location text in file", confidence="medium",
                summary=", ".join(f"{k}: {v}" for k, v in md.place_text.items()),
                data={"kind": "geo_text", "locations": [", ".join(md.place_text.values())]}))
        findings.append(Finding(
            site="File details", confidence="high" if md.has_exif else "low",
            summary=" · ".join(x for x in (md.camera, md.taken_local and f"taken {md.taken_local}"
                                            + (f" (UTC{md.utc_offset})" if md.utc_offset else ""),
                                            f"{md.width}x{md.height} {md.format}") if x),
            data={"kind": "geo_metadata", "metadata": md.to_dict()}))
        msg = (f"GPS {md.gps.lat:.5f}, {md.gps.lon:.5f}" if md.gps
               else "No GPS in the file" if md.has_exif else "No metadata in the file")
        return ModuleResult(findings=findings, stats={"has_gps": bool(md.gps), "has_exif": md.has_exif},
                            message=msg)
