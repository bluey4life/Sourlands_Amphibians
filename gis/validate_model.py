import csv
import json
import math
from collections import Counter
from pathlib import Path

# File paths
PROJECT_DIR = Path(__file__).resolve().parent.parent
ROADS_FILE = PROJECT_DIR / "data" / "sourlands_risk_roads.geojson"
SITES_FILE = PROJECT_DIR / "sites.json"
OUT_CSV = PROJECT_DIR / "gis" / "unmonitored_hotspots.csv"

# Near Sourland Mountain (40.4° N):
# 1 degree of latitude ≈ 111,000 m, 1 degree of longitude ≈ 84,500 m
METERS_PER_LAT = 111_000
METERS_PER_LON = 84_500


def get_outer_rings(geometry):
    """Return a list of outer coordinate rings for a Polygon or MultiPolygon."""
    coords = geometry["coordinates"]
    if geometry["type"] == "Polygon":
        return [coords[0]]
    return [poly[0] for poly in coords]  # MultiPolygon


def distance_to_road_meters(site_lat, site_lon, geometry):
    """Find the shortest distance (in meters) from a GPS point to a road polygon."""
    best = float("inf")

    for ring in get_outer_rings(geometry):
        for i in range(len(ring) - 1):
            lon1, lat1 = ring[i]
            lon2, lat2 = ring[i + 1]

            # Convert the two road edge endpoints into local meters from the site
            x1 = (lon1 - site_lon) * METERS_PER_LON
            y1 = (lat1 - site_lat) * METERS_PER_LAT
            x2 = (lon2 - site_lon) * METERS_PER_LON
            y2 = (lat2 - site_lat) * METERS_PER_LAT

            # Find the closest point along this edge to the site (at 0, 0)
            dx, dy = x2 - x1, y2 - y1
            length_sq = dx * dx + dy * dy
            if length_sq == 0:
                dist = math.hypot(x1, y1)
            else:
                t = max(0.0, min(1.0, -(x1 * dx + y1 * dy) / length_sq))
                dist = math.hypot(x1 + t * dx, y1 + t * dy)

            if dist < best:
                best = dist

    return best


def get_road_pin(geometry):
    """Pick a GPS point right on the road for a Google Maps link."""
    first_ring = get_outer_rings(geometry)[0]
    lon, lat = first_ring[len(first_ring) // 2]
    return lat, lon


# Load the scored roads and known monitoring sites
with open(ROADS_FILE, encoding="utf-8") as f:
    roads = json.load(f)["features"]

with open(SITES_FILE, encoding="utf-8") as f:
    sites = json.load(f)


# 1. Summarize risk tiers and scores across all road segments
tier_counts = Counter(r["properties"]["risk_tier"] for r in roads)
score_counts = Counter(r["properties"]["risk_score"] for r in roads)

print(f"\n=== 1. RISK MODEL SUMMARY ({len(roads)} Road Segments) ===")
for tier in ["Critical", "High", "Moderate", "Low"]:
    count = tier_counts[tier]
    pct = 100 * count / len(roads)
    print(f"  {tier:<10}: {count:>4} ({pct:.1f}%)")

print("\nBy exact score:")
for score in sorted(score_counts, reverse=True):
    print(f"  Score {score:>2}  : {score_counts[score]:>4}")


# 2. Validate the model against the known Conservancy sites
print("\n=== 2. VALIDATION AGAINST KNOWN SITES ===")
crossing_hits = 0
crossing_total = 0

for site in sites:
    lat, lon = site["latitude"], site["longitude"]

    # Measure distance from this site to every road segment
    distances = [
        (distance_to_road_meters(lat, lon, road["geometry"]), road["properties"])
        for road in roads
    ]
    nearest_dist, nearest_road = min(distances, key=lambda item: item[0])

    # Also check the highest-risk segment within 150 m
    nearby = [props for dist, props in distances if dist <= 150]
    top_nearby = max(nearby, key=lambda p: p["risk_score"]) if nearby else nearest_road

    if site.get("type") == "crossing":
        crossing_total += 1
        if top_nearby["risk_tier"] in ("Critical", "High"):
            crossing_hits += 1

    print(f"\n  {site['name']} ({site.get('type', 'site')})")
    print(
        f"    Nearest road    : ID {nearest_road['ROAD_ID']} ({nearest_dist:.0f} m away) "
        f"-> Score {nearest_road['risk_score']} ({nearest_road['risk_tier']}, {nearest_road['ROAD_THREAT']})"
    )
    if top_nearby["ROAD_ID"] != nearest_road["ROAD_ID"]:
        print(
            f"    Highest w/in 150m: ID {top_nearby['ROAD_ID']} "
            f"-> Score {top_nearby['risk_score']} ({top_nearby['risk_tier']}, {top_nearby['ROAD_THREAT']})"
        )

print(f"\n  Validation result: {crossing_hits}/{crossing_total} crossing sites are within 150 m of a High/Critical road.")


# 3. Find unmonitored Critical & High hotspots (>400 m from any known crossing)
crossing_sites = [s for s in sites if s.get("type") == "crossing"]
hotspots = []

for road in roads:
    props = road["properties"]
    if props["risk_tier"] not in ("Critical", "High"):
        continue

    min_dist = min(
        distance_to_road_meters(s["latitude"], s["longitude"], road["geometry"])
        for s in crossing_sites
    )
    if min_dist >= 400:
        pin_lat, pin_lon = get_road_pin(road["geometry"])
        hotspots.append({
            "road_id": props["ROAD_ID"],
            "score": props["risk_score"],
            "tier": props["risk_tier"],
            "threat": props["ROAD_THREAT"],
            "length": props["ROAD_LENGTH"] or 0,
            "dist_m": round(min_dist),
            "lat": round(pin_lat, 5),
            "lon": round(pin_lon, 5),
            "maps_url": f"https://maps.google.com/?q={pin_lat:.5f},{pin_lon:.5f}",
        })

hotspots.sort(key=lambda h: (-h["score"], -h["length"]))

print(f"\n=== 3. TOP UNMONITORED HOTSPOTS ({len(hotspots)} total >400 m from a crossing site) ===")
for i, h in enumerate(hotspots[:15], 1):
    print(f"  {i:>2}. ROAD_ID {h['road_id']} | Score {h['score']} ({h['tier']}, {h['threat']}) | {h['dist_m']} m from nearest site")
    print(f"      {h['maps_url']}")

# Save all unmonitored hotspots to CSV
with open(OUT_CSV, "w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=["road_id", "score", "tier", "threat", "length", "dist_m", "lat", "lon", "maps_url"])
    writer.writeheader()
    writer.writerows(hotspots)

print(f"\nSaved {len(hotspots)} hotspots to {OUT_CSV.name}")