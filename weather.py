import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from astral import LocationInfo
from astral.sun import sun

NJ_TZ = ZoneInfo("America/New_York")


def score_site(avg_temp, avg_soil, peak_rate, win_total, past_24h):
    # Sourland thresholds: thawed soil (>35F), >=45F air, steady rain (>=0.08 in/hr and >=0.10 in total)
    if avg_soil <= 35:
        return "Unlikely", "Topsoil still frozen (<= 35°F)"

    if avg_temp < 40:
        return "Unlikely", "Too cold for migration (< 40°F)"

    if avg_temp >= 45 and peak_rate >= 0.08:
        if win_total < 0.10:
            return "Possible", "Brief rain burst only — may dry out fast"
        if past_24h < 0.05:
            return "Likely", "Warm (>= 45°F) with steady rain (ground starting dry)"
        return "Likely", "Warm (>= 45°F), damp ground, steady rain"

    if peak_rate >= 0.03:
        if avg_temp < 45:
            return "Possible", "Rain forecast, but below 45°F ideal"
        return "Possible", "Warm enough, but rain looks light"

    return "Unlikely", "Too dry during evening window"


def check_site(site):
    today = datetime.now(NJ_TZ).date()
    loc = LocationInfo(
        site["name"], "NJ", "America/New_York",
        site["latitude"], site["longitude"]
    )
    sunset = sun(loc.observer, date=today, tzinfo=NJ_TZ)["sunset"]
    start = (sunset + timedelta(minutes=30)).replace(tzinfo=None)
    end = start + timedelta(hours=4)

    url = "https://api.open-meteo.com/v1/gfs"
    params = {
        "latitude": site["latitude"],
        "longitude": site["longitude"],
        "minutely_15": "temperature_2m,precipitation",
        "hourly": "precipitation,soil_temperature_0_to_10cm",
        "temperature_unit": "fahrenheit",
        "precipitation_unit": "inch",
        "timezone": "America/New_York",
        "past_days": 1,
        "forecast_days": 2,
    }
    data = requests.get(url, params=params, timeout=15).json()

    m15 = data["minutely_15"]
    win_times, win_temps, win_rates = [], [], []
    win_total = 0.0
    for t_str, temp, precip in zip(m15["time"], m15["temperature_2m"], m15["precipitation"]):
        dt = datetime.fromisoformat(t_str)
        if start <= dt < end and temp is not None:
            p = precip or 0.0
            win_times.append(t_str)
            win_temps.append(temp)
            win_rates.append(round(p * 4, 3))  # x4 converts 15-min rain to in/hr
            win_total += p

    hourly = data["hourly"]
    soil_vals = []
    past_rain = 0.0
    hour_start = start.replace(minute=0, second=0, microsecond=0)
    day_before = hour_start - timedelta(hours=24)

    for t_str, precip, soil in zip(
        hourly["time"], hourly["precipitation"], hourly["soil_temperature_0_to_10cm"]
    ):
        dt = datetime.fromisoformat(t_str)
        if day_before <= dt < hour_start:
            past_rain += precip or 0.0
        elif hour_start <= dt < end and soil is not None:
            soil_vals.append(soil)

    avg_temp = round(sum(win_temps) / len(win_temps), 1)
    avg_soil = round(sum(soil_vals) / len(soil_vals), 1)
    peak_rate = max(win_rates, default=0.0)
    win_total = round(win_total, 2)
    past_24h = round(past_rain, 2)
    status, reason = score_site(avg_temp, avg_soil, peak_rate, win_total, past_24h)

    return {
        "name": site["name"],
        "type": site["type"],
        "latitude": site["latitude"],
        "longitude": site["longitude"],
        "notes": site["notes"],
        "sunset": sunset.strftime("%I:%M %p"),
        "window_start": start.strftime("%I:%M %p"),
        "avg_temp": avg_temp,
        "avg_soil": avg_soil,
        "peak_rain": peak_rate,
        "window_total": win_total,
        "past_24h": past_24h,
        "status": status,
        "reason": reason,
        "window_times": win_times,
        "window_rates": win_rates,
        "window_temps": win_temps,
    }


def check_all_sites():
    with open("sites.json", "r") as f:
        sites = json.load(f)
    return [check_site(s) for s in sites]


if __name__ == "__main__":
    for r in check_all_sites():
        print(
            f"{r['name']:28} | {r['status']:8} | "
            f"Air: {r['avg_temp']}°F | Soil: {r['avg_soil']}°F | "
            f"Peak: {r['peak_rain']} in/hr | Window: {r['window_total']} in | 24h: {r['past_24h']} in"
        )