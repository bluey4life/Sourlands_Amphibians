from pathlib import Path
import urllib.request
import urllib.parse
import json

out_dir = Path(__file__).resolve().parent
base = "https://mapsdep.nj.gov/arcgis/rest/services/Applications/DEP_CHANJ_RCC/MapServer"

params = urllib.parse.urlencode({
    "where": "1=1",
    "geometry": "-74.93,40.35,-74.66,40.49",
    "geometryType": "esriGeometryEnvelope",
    "inSR": "4326",
    "spatialRel": "esriSpatialRelIntersects",
    "outFields": "*",
    "outSR": "4326",
    "f": "geojson",
})

layers = [
    (1, "chanj_roads.geojson"),
    (0, "chanj_cores.geojson"),
    (4, "chanj_corridors.geojson"),
]

for lid, name in layers:
    url = f"{base}/{lid}/query?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    out_path = out_dir / name
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    print(f"Saved {out_path.name}: {len(data.get('features', []))} features")