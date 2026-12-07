from datetime import datetime
from zoneinfo import ZoneInfo

import requests

NJ_TZ = ZoneInfo("America/New_York")
USGS_STATION = "USGS-402758074431301"  # Sourland Mountain USGS rain gage


def get_usgs_rain(hours=6):
    url = "https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items"
    params = {
        "f": "json",
        "monitoring_location_id": USGS_STATION,
        "parameter_code": "00045",  # precipitation total in inches
        "time": f"PT{hours}H",
        "properties": "time,value",
        "skipGeometry": "true",
        "limit": 500,
    }

    resp = requests.get(url, params=params, timeout=15)
    resp.raise_for_status()
    features = resp.json().get("features", [])

    readings = []
    for feat in features:
        props = feat.get("properties", {})
        val = props.get("value")
        t_str = props.get("time")
        if val is None or not t_str:
            continue
        amount = float(val)
        if amount >= 0:
            readings.append((t_str, amount))

    if not readings:
        return None

    readings.sort(key=lambda item: item[0])
    latest_utc = datetime.fromisoformat(readings[-1][0].replace("Z", "+00:00"))
    latest_nj = latest_utc.astimezone(NJ_TZ)

    return {
        "total_in": round(sum(val for _, val in readings), 2),
        "latest_in": round(readings[-1][1], 2),
        "updated": latest_nj.strftime("%b %d, %I:%M %p"),
        "hours": hours,
    }


if __name__ == "__main__":
    print(get_usgs_rain(hours=24))