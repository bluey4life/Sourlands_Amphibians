import copy
import json
import os

import altair as alt
import folium
import pandas as pd
import requests
import streamlit as st
from streamlit_folium import st_folium

from gauges import get_usgs_rain
from weather import check_all_sites

DATA_DIR = "data"
USGS_COORDS = [40.4703, -74.7261]  # Sourland Mountain USGS rain gage

STATUS_COLORS = {
    "Likely": "#2e7d32",
    "Possible": "#f4c430",
    "Unlikely": "#7f8c8d",
}
ORACLE_COLOR = "#af83ff"
USGS_COLOR = "#1565c0"

RISK_COLORS = {
    "Critical": "#991B1B",
    "High": "#EA580C",
    "Moderate": "#F59E0B",
    "Low": "#94A3B8",
}
RISK_WEIGHTS = {
    "Critical": 3.5,
    "High": 2.5,
    "Moderate": 1.5,
    "Low": 1.0,
}
ROAD_TRAFFIC_LABELS = {
    "Severe_hv": "Severe (high-volume road)",
    "Severe": "Severe (major road barrier)",
    "Moderate": "Moderate (2-lane / rural road)",
}

st.set_page_config(page_title="Sourland Amphibian Forecast", layout="wide")

st.markdown(
    """
    <style>
    /* Keep expander header bars sage green, make expanded info box white */
    [data-testid="stExpanderDetails"] {
        background-color: #ffffff;
        border-radius: 0 0 0.5rem 0.5rem;
    }

    /* Make opened dropdown option menus white while keeping closed box green */
    [data-baseweb="popover"] [role="listbox"] {
        background-color: #ffffff;
    }

    /* Give the white graphs a clean rounded border matching the table */
    [data-testid="stVegaLiteChart"] {
        background-color: #ffffff;
        border: 1px solid rgba(49, 51, 63, 0.15);
        border-radius: 0.5rem;
        overflow: hidden;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(ttl=600)
def load_sites():
    return check_all_sites()


@st.cache_data(ttl=600)
def load_usgs():
    try:
        rain_6h = get_usgs_rain(hours=6)
        rain_24h = get_usgs_rain(hours=24)
        return rain_6h, rain_24h
    except requests.RequestException:
        return None, None


@st.cache_data
def load_risk_roads():
    path = os.path.join(DATA_DIR, "sourlands_risk_roads.geojson")
    if not os.path.exists(path):
        return None

    with open(path, encoding="utf-8") as f:
        raw = json.load(f)

    # Keep only the fields needed for styling and pop-ups so the map loads faster
    cleaned = []
    for feature in raw["features"]:
        props = feature["properties"]
        score = int(props.get("risk_score") or 0)
        tier = props.get("risk_tier") or "Low"
        raw_threat = props.get("ROAD_THREAT") or "Unknown"
        traffic_label = ROAD_TRAFFIC_LABELS.get(raw_threat, raw_threat)

        cleaned.append({
            "type": "Feature",
            "geometry": feature["geometry"],
            "properties": {
                "road_id": props.get("ROAD_ID"),
                "risk_score": score,
                "risk_tier": tier,
                "score_text": f"{score} / 10",
                "traffic_class": traffic_label,
                "tooltip": f"{tier} Crossing Risk ({score}/10) - click for details",
            },
        })

    # Sort low-to-high so Critical crimson segments always draw on top
    cleaned.sort(key=lambda item: item["properties"]["risk_score"])
    return {"type": "FeatureCollection", "features": cleaned}


@st.cache_data
def load_polygon_layer(filename):
    path = os.path.join(DATA_DIR, filename)
    if not os.path.exists(path):
        return None

    with open(path, encoding="utf-8") as f:
        raw = json.load(f)

    # Drop unused NJDEP metadata columns to keep the browser payload smaller
    slim_features = []
    for feature in raw["features"]:
        slim_features.append({
            "type": "Feature",
            "geometry": feature["geometry"],
            "properties": {},
        })

    return {"type": "FeatureCollection", "features": slim_features}


@st.cache_data
def load_vernal_pool_points():
    path = os.path.join(DATA_DIR, "vernal_pools.geojson")
    if not os.path.exists(path):
        return []

    with open(path, encoding="utf-8") as f:
        raw = json.load(f)

    points = []
    for feature in raw["features"]:
        geom = feature["geometry"]
        if geom["type"] == "Point":
            lon, lat = geom["coordinates"][:2]
            points.append((lat, lon))
        elif geom["type"] == "MultiPoint":
            for coord in geom["coordinates"]:
                lon, lat = coord[:2]
                points.append((lat, lon))
    return points


def style_risk_road(feature):
    tier = feature["properties"]["risk_tier"]
    color = RISK_COLORS.get(tier, "#94A3B8")
    weight = RISK_WEIGHTS.get(tier, 1.0)
    return {
        "color": color,
        "fillColor": color,
        "weight": weight,
        "opacity": 0.9,
        "fillOpacity": 0.8,
    }


def apply_demo_mode(sites, usgs_6h, usgs_24h, mode):
    """Simulate a spring migration night when ?demo=likely|override|possible is in the URL."""
    demo_sites = copy.deepcopy(sites)

    if mode == "likely":
        sample_rates = [0.04, 0.08, 0.12, 0.14, 0.11, 0.09, 0.10, 0.08, 0.06, 0.05, 0.04, 0.03, 0.02, 0.02, 0.01, 0.01]
        for i, s in enumerate(demo_sites):
            steps = len(s["window_times"])
            is_likely = i < 4 or s["type"] == "oracle"
            s["status"] = "Likely" if is_likely else "Possible"
            s["avg_temp"] = 48.2 if is_likely else 45.4
            s["avg_soil"] = 42.1
            s["peak_rain"] = 0.14 if is_likely else 0.06
            s["window_total"] = 0.34 if is_likely else 0.09
            s["past_24h"] = 0.22
            s["reason"] = "Warm, steady rain with thawed topsoil" if is_likely else "Lighter rain on east slope"
            s["window_rates"] = [sample_rates[j % len(sample_rates)] * (1.0 if is_likely else 0.45) for j in range(steps)]
            s["window_temps"] = [round(s["avg_temp"] - 0.1 * j, 1) for j in range(steps)]
        return demo_sites, {"total_in": 0.24, "updated": "Demo mode"}, {"total_in": 0.41, "updated": "Demo mode"}

    if mode == "override":
        sample_rates = [0.02, 0.04, 0.05, 0.03, 0.02, 0.01, 0.01, 0.02]
        for s in demo_sites:
            steps = len(s["window_times"])
            s["status"] = "Possible"
            s["avg_temp"] = 46.5
            s["avg_soil"] = 41.0
            s["peak_rain"] = 0.05
            s["window_total"] = 0.08
            s["past_24h"] = 0.15
            s["reason"] = "Model predicts light rain, but ridge radar/gauge shows heavier showers"
            s["window_rates"] = [sample_rates[j % len(sample_rates)] for j in range(steps)]
            s["window_temps"] = [round(46.8 - 0.1 * j, 1) for j in range(steps)]
        return demo_sites, {"total_in": 0.18, "updated": "Demo mode"}, {"total_in": 0.29, "updated": "Demo mode"}

    if mode == "possible":
        sample_rates = [0.01, 0.03, 0.05, 0.04, 0.02, 0.01, 0.0, 0.0]
        for s in demo_sites:
            steps = len(s["window_times"])
            s["status"] = "Possible"
            s["avg_temp"] = 42.6
            s["avg_soil"] = 38.8
            s["peak_rain"] = 0.05
            s["window_total"] = 0.07
            s["past_24h"] = 0.04
            s["reason"] = "Cool evening with light showers"
            s["window_rates"] = [sample_rates[j % len(sample_rates)] for j in range(steps)]
            s["window_temps"] = [round(43.0 - 0.1 * j, 1) for j in range(steps)]
        return demo_sites, {"total_in": 0.02, "updated": "Demo mode"}, {"total_in": 0.05, "updated": "Demo mode"}

    return sites, usgs_6h, usgs_24h


def build_map(sites, usgs_6h, usgs_24h):
    m = folium.Map(location=[40.420, -74.795], zoom_start=13, tiles=None)

    # Basemaps
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        attr="Esri, HERE, Garmin, OpenStreetMap contributors",
        name="Light Gray Canvas (Esri)",
        max_zoom=16,
        show=True,
    ).add_to(m)

    folium.TileLayer("OpenStreetMap", name="Street Map (OSM)", show=False).add_to(m)

    folium.TileLayer(
        tiles="https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}",
        attr="USGS National Map",
        name="Topographic (USGS)",
        show=False,
    ).add_to(m)

    # Reference labels for Esri Light Gray Canvas
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
        attr="Esri",
        name="Road & Town Labels",
        overlay=True,
        control=True,
        show=True,
    ).add_to(m)

    # Ecological context layers (from QGIS / NJDEP)
    forest_cores = load_polygon_layer("chanj_cores.geojson")
    if forest_cores:
        folium.GeoJson(
            forest_cores,
            name="Upland Forest Cores (CHANJ)",
            show=True,
            style_function=lambda _: {
                "fillColor": "#7A9E7E",
                "color": "none",
                "weight": 0,
                "fillOpacity": 0.28,
            },
        ).add_to(m)

    vernal_habitat = load_polygon_layer("vernal_habitat.geojson")
    if vernal_habitat:
        folium.GeoJson(
            vernal_habitat,
            name="Vernal Breeding Habitat (~300 m)",
            show=True,
            style_function=lambda _: {
                "fillColor": "#2B6CB0",
                "color": "#1E4E8C",
                "weight": 1,
                "fillOpacity": 0.18,
            },
        ).add_to(m)

    pool_points = load_vernal_pool_points()
    if pool_points:
        pool_group = folium.FeatureGroup(name="Certified Vernal Pools", show=True)
        for lat, lon in pool_points:
            folium.CircleMarker(
                location=[lat, lon],
                radius=3,
                color="#1E4E8C",
                weight=1,
                fill=True,
                fill_color="#2B6CB0",
                fill_opacity=0.85,
                tooltip="NJDEP Certified Vernal Pool",
            ).add_to(pool_group)
        pool_group.add_to(m)

    # Scored amphibian crossing risk roads
    risk_roads = load_risk_roads()
    if risk_roads:
        folium.GeoJson(
            risk_roads,
            name="Amphibian Crossing Risk Roads",
            show=True,
            style_function=style_risk_road,
            highlight_function=lambda _: {"weight": 4.5, "fillOpacity": 0.95},
            tooltip=folium.GeoJsonTooltip(
                fields=["tooltip"],
                labels=False,
            ),
            popup=folium.GeoJsonPopup(
                fields=["risk_tier", "score_text", "traffic_class", "road_id"],
                aliases=[
                    "Crossing Risk Tier",
                    "Risk Score",
                    "NJDEP Road Traffic Class",
                    "NJDEP Road ID",
                ],
                localize=True,
            ),
        ).add_to(m)

    # Live weather radar overlays
    folium.WmsTileLayer(
        url="https://mesonet.agron.iastate.edu/cgi-bin/wms/nexrad/n0q.cgi",
        name="Live NEXRAD Radar (~1 km)",
        layers="nexrad-n0q-900913",
        fmt="image/png",
        transparent=True,
        opacity=0.35,
        overlay=True,
        control=True,
        show=False,
    ).add_to(m)

    folium.WmsTileLayer(
        url="https://mesonet.agron.iastate.edu/cgi-bin/wms/us/mrms_nn.cgi",
        name="Past 1-Hr Radar Rainfall",
        layers="mrms_p1h",
        fmt="image/png",
        transparent=True,
        opacity=0.35,
        overlay=True,
        control=True,
        show=False,
    ).add_to(m)

    # Monitored crossing sites & Oracle Pool (drawn last so they stay on top)
    for s in sites:
        if s["type"] == "oracle":
            fill = ORACLE_COLOR
            dot_size = 10
            extra = (
                '<br><a href="https://www.wunderground.com/dashboard/pws/INJHOPEW2" '
                'target="_blank">Nearby station INJHOPEW2</a>'
            )
        else:
            fill = STATUS_COLORS[s["status"]]
            dot_size = 9
            extra = ""

        popup_html = (
            f"<b>{s['name']}</b><br>"
            f"Rating: <b>{s['status']}</b><br>"
            f"{s['reason']}<br>"
            f"Air: {s['avg_temp']}°F | Soil: {s['avg_soil']}°F<br>"
            f"Peak: {s['peak_rain']} in/hr | Window: {s['window_total']} in<br>"
            f"Past 24h: {s['past_24h']} in<br>"
            f"<i>{s['notes']}</i>{extra}"
        )

        folium.CircleMarker(
            location=[s["latitude"], s["longitude"]],
            radius=dot_size,
            color="#ffffff",
            weight=2,
            fill=True,
            fill_color=fill,
            fill_opacity=0.95,
            popup=folium.Popup(popup_html, max_width=270),
            tooltip=f"{s['name']} - {s['status']}",
        ).add_to(m)

    if usgs_6h and usgs_24h:
        usgs_popup = (
            "<b>USGS Sourland Rain Gauge</b><br>"
            "Station 402758074431301<br>"
            f"Past 6h: {usgs_6h['total_in']} in<br>"
            f"Past 24h: {usgs_24h['total_in']} in<br>"
            f"Updated: {usgs_6h['updated']}"
        )
    else:
        usgs_popup = "<b>USGS Sourland Rain Gauge</b><br>Live feed currently unavailable."

    folium.CircleMarker(
        location=USGS_COORDS,
        radius=8,
        color="#ffffff",
        weight=2,
        fill=True,
        fill_color=USGS_COLOR,
        fill_opacity=0.95,
        popup=folium.Popup(usgs_popup, max_width=240),
        tooltip="USGS Sourland Mountain Rain Gauge",
    ).add_to(m)

    folium.LayerControl(collapsed=True).add_to(m)
    return m


sites = load_sites()
usgs_6h, usgs_24h = load_usgs()

demo_mode = str(st.query_params.get("demo", "")).lower()
if demo_mode in ("likely", "override", "possible"):
    sites, usgs_6h, usgs_24h = apply_demo_mode(sites, usgs_6h, usgs_24h, demo_mode)
    st.info(
        f"Demo mode active ({demo_mode}): showing simulated spring storm conditions. "
        "Remove ?demo=... from the URL to return to live data."
    )

# Count road crossings only so the Oracle Pool isn't included in the crossing total
crossings = []
likely_count = 0
possible_count = 0
temps_viable = False

for s in sites:
    if s["type"] == "crossing":
        crossings.append(s)
        if s["status"] == "Likely":
            likely_count += 1
        elif s["status"] == "Possible":
            possible_count += 1
        if s["avg_temp"] >= 40 and s["avg_soil"] > 35:
            temps_viable = True

usgs_rain_6h = float(usgs_6h["total_in"]) if usgs_6h else 0.0
usgs_override = likely_count == 0 and temps_viable and usgs_rain_6h >= 0.10

site_names = [s["name"] for s in sites]

header_left, header_right = st.columns([3, 1], vertical_alignment="center")

with header_left:
    st.title("Sourland Mountain Amphibian Crossing Forecast")
    st.caption(
        f"Sunset: {sites[0]['sunset']}  |  "
        f"Migration window starts: {sites[0]['window_start']} (30 min after sunset)"
    )

    if likely_count > 0:
        st.success(
            f"Big Night potential tonight: {likely_count} of {len(crossings)} crossing sites rated Likely."
        )
    elif usgs_override:
        st.warning(
            f"Ground-Truth Override: USGS Sourland gauge measured {usgs_rain_6h:.2f} in over the "
            "past 6 hours with thawed soil and mild evening temps, even though forecast models "
            "did not rate sites Likely. Check live radar and road conditions."
        )
    elif possible_count > 0:
        st.warning(
            f"Borderline conditions tonight: {possible_count} of {len(crossings)} crossing sites rated Possible."
        )
    else:
        st.write(
            f"Quiet night expected: all {len(crossings)} crossing sites are currently rated Unlikely."
        )

with header_right:
    st.image(
        "images/spotted_salamander.jpg",
        caption="Spotted salamander (Riley Stanton, CC BY-SA 4.0)",
        width="stretch",
    )

col1, col2, col3 = st.columns(3)
with col1:
    st.metric("Migration Window", f"{sites[0]['window_start']} (+4 hrs)")
with col2:
    if usgs_6h and usgs_24h:
        st.metric(
            "USGS Mountain Gauge (6h / 24h)",
            f"{usgs_6h['total_in']} in / {usgs_24h['total_in']} in",
            delta=f"Updated {usgs_6h['updated']}",
            delta_color="off",
        )
    else:
        st.metric("USGS Mountain Gauge", "Unavailable")
with col3:
    st.write("**Ground-Truth Stations**")
    st.write("[Weather Underground INJHOPEW2](https://www.wunderground.com/dashboard/pws/INJHOPEW2)")
    st.write("[USGS Station 402758074431301](https://waterdata.usgs.gov/monitoring-location/USGS-402758074431301)")

tab_map, tab_sites, tab_info = st.tabs(
    ["Map & Radar", "Site Breakdown", "How It Works"]
)

with tab_map:
    st_folium(
        build_map(sites, usgs_6h, usgs_24h),
        use_container_width=True,
        height=540,
        returned_objects=[],
    )
    st.caption(
        "**Site dots:** Green = Likely | Yellow = Possible | Gray = Unlikely | "
        "Purple = Oracle Pool | Blue = USGS Rain Gauge"
    )
    st.caption(
        "**Road crossing risk (0-10):** Crimson = Critical (8-10) | Orange = High (6-7) | "
        "Amber = Moderate (4-5) | Slate = Low (2-3) | Blue rings = Certified vernal pool habitat"
    )
    st.caption(
        "Click any road segment for its risk score, or use the top-right layer menu to switch "
        "basemaps and toggle Upland Forest Cores, vernal habitat, or live NEXRAD radar."
    )

with tab_sites:
    rows = []
    for s in sites:
        role = "Oracle Pool" if s["type"] == "oracle" else "Road Crossing"
        rows.append({
            "Site": s["name"],
            "Role": role,
            "Rating": s["status"],
            "Avg Air (°F)": s["avg_temp"],
            "Avg Soil (°F)": s["avg_soil"],
            "Peak (in/hr)": s["peak_rain"],
            "Window Total (in)": s["window_total"],
            "Past 24h (in)": s["past_24h"],
            "Conditions": s["reason"],
        })

    rows_df = pd.DataFrame(rows)
    styled_rows = (
        rows_df.style
        .set_properties(**{"background-color": "#ffffff"})
        .format({
            "Avg Air (°F)": "{:.1f}",
            "Avg Soil (°F)": "{:.1f}",
            "Peak (in/hr)": "{:.2f}",
            "Window Total (in)": "{:.2f}",
            "Past 24h (in)": "{:.2f}",
        })
    )
    st.dataframe(styled_rows, width="stretch", hide_index=True)

    st.subheader("15-Minute Evening Breakdown")
    picked = st.selectbox("Select a site:", site_names)
    site_data = sites[0]
    for s in sites:
        if s["name"] == picked:
            site_data = s
            break

    chart_df = pd.DataFrame({
        "Time": pd.to_datetime(site_data["window_times"]),
        "Rain Rate (in/hr)": site_data["window_rates"],
        "Air Temp (°F)": site_data["window_temps"],
    })

    max_rain = max(site_data["window_rates"]) if site_data["window_rates"] else 0.0
    rain_ceiling = max(0.10, round(max_rain * 1.2, 2))

    rain_chart = (
        alt.Chart(chart_df)
        .mark_bar(color="#2e7d32")
        .encode(
            x=alt.X("Time:T", title=None, axis=alt.Axis(format="%I:%M %p")),
            y=alt.Y(
                "Rain Rate (in/hr):Q",
                title=None,
                scale=alt.Scale(domain=[0, rain_ceiling]),
            ),
            tooltip=[
                alt.Tooltip("Time:T", title="Time", format="%I:%M %p"),
                alt.Tooltip("Rain Rate (in/hr):Q", format=".2f"),
            ],
        )
        .properties(height=280)
        .configure(background="#ffffff", padding=12)
        .configure_view(fill="#ffffff", strokeWidth=0)
        .configure_axis(gridColor="#e5e7eb", labelColor="#334155", domainColor="#cbd5e1")
    )

    temp_chart = (
        alt.Chart(chart_df)
        .mark_line(color="#1565c0", strokeWidth=2.5)
        .encode(
            x=alt.X("Time:T", title=None, axis=alt.Axis(format="%I:%M %p")),
            y=alt.Y("Air Temp (°F):Q", title=None, scale=alt.Scale(zero=False)),
            tooltip=[
                alt.Tooltip("Time:T", title="Time", format="%I:%M %p"),
                alt.Tooltip("Air Temp (°F):Q", format=".1f"),
            ],
        )
        .properties(height=280)
        .configure(background="#ffffff", padding=12)
        .configure_view(fill="#ffffff", strokeWidth=0)
        .configure_axis(gridColor="#e5e7eb", labelColor="#334155", domainColor="#cbd5e1")
    )

    c1, c2 = st.columns(2)
    with c1:
        st.caption("Forecast Rain Rate (in/hr, 15-min steps)")
        st.altair_chart(rain_chart, theme=None, width="stretch")
    with c2:
        st.caption("Forecast Air Temperature (°F, 15-min steps)")
        st.altair_chart(temp_chart, theme=None, width="stretch")

with tab_info:
    st.subheader("Why this tool exists")
    st.write(
        "Standard weather models run on roughly a 3 km (~1.9 mile) grid, which is almost the "
        "entire width of all six Hopewell and East Amwell crossing sites combined. Storms moving "
        "toward the Sourland ridge often split around the mountain, soaking one road while leaving "
        "another dry just a couple miles away. This page combines short-range forecasts with live "
        "radar and real mountain rain gauges so people can see what is actually happening on "
        "crossing nights."
    )
    st.write(
        "It also includes a spatial road risk map covering 981 NJDEP road segments across the "
        "Sourland region. Volunteers currently monitor six known crossing sites, so the map scores "
        "every mapped wildlife road barrier from 0 to 10 based on nearby vernal pools, upland "
        "forest, and road traffic class. That helps show both why known crossings are active and "
        "which unmonitored stretches might be worth scouting."
    )

    with st.expander("Reading the map and layers", expanded=True):
        st.markdown(
            """
**Dots on the map (click any dot for details)**
- **Monitored road crossings (Green, Yellow, or Gray):** The color shows tonight's forecast rating (Green = Likely, Yellow = Possible, Gray = Unlikely). Clicking a site shows average evening air and soil temperatures, peak rainfall rate, 4-hour rain total, past 24-hour rain, and site notes.
- **Oracle Pool (Purple):** A woodland vernal pool with no road crossing that volunteers check to see if amphibians are moving on the mountain. Its pop-up also links to nearby Weather Underground station INJHOPEW2.
- **USGS Sourland Rain Gauge (Blue, northeast of the crossings):** Shows measured rainfall over the past 6 and 24 hours from USGS station 402758074431301 so you can verify whether rain is actually reaching the ground on the ridge.

**Basemaps (top-right layer button, pick one)**
- **Light Gray Canvas (Esri):** Default background. It keeps roads and land cover muted so the colored risk segments, vernal pools, and site dots are easy to read.
- **Street Map (OSM):** Standard OpenStreetMap view with full street names and local landmarks, useful if you need exact intersections.
- **Topographic (USGS):** Shows elevation contours, ridges, and streams so you can see where slopes and drainages meet a road.

**Map overlays (turn any combination on or off)**
- **Road & Town Labels:** Street and town names drawn on top of the Light Gray Canvas basemap.
- **Upland Forest Cores (CHANJ):** Soft green shapes showing NJDEP's larger connected upland forests where spotted salamanders and wood frogs overwinter underground. This starts on by default so you can see where forest habitat borders each road, and you can uncheck it if you turn on green weather radar so the two layers do not blend together.
- **Vernal Breeding Habitat (~300 m):** Translucent blue rings showing NJDEP's ~300 m (about 1,000 ft) breeding habitat buffer around certified vernal pools.
- **Certified Vernal Pools:** Small blue dots marking the centers of NJDEP-certified seasonal breeding pools.
- **Amphibian Crossing Risk Roads:** All 981 NJDEP road barrier segments colored by their 0-10 risk score: Crimson = Critical (8-10), Orange = High (6-7), Amber = Moderate (4-5), and Slate = Low (2-3). Clicking any segment displays its Crossing Risk Tier, Risk Score, NJDEP Road Traffic Class, and NJDEP Road ID.
- **Live NEXRAD Radar (~1 km):** Current Doppler weather radar showing where rain is falling right now, updated roughly every 5 minutes.
- **Past 1-Hr Radar Rainfall:** Radar estimate (MRMS) of how much rain fell over the past hour. Helpful if rain just moved through and you want to see whether roads and leaf litter are still wet.

**How to read Live NEXRAD Radar colors**
- **Light green:** Mist or very light drizzle. Sometimes this evaporates before reaching the ground, so check the USGS gauge to confirm roads are wet.
- **Medium to dark green:** Light, steady rain. Enough to wet pavement and get amphibians moving if temperatures are warm enough.
- **Yellow:** Moderate, soaking rain. Usually the best rainfall conditions for a busy crossing night.
- **Orange or red:** Heavy downpour or storm cell. Watch for low driver visibility and standing water on the road.

*(Note: Past 1-Hr Radar Rainfall uses its own accumulation scale for recent rainfall totals rather than current rain intensity.)*
"""
        )

    with st.expander("How tonight's forecast and ratings work"):
        st.markdown(
            """
Spotted salamanders and wood frogs usually start crossing about 30 minutes after sunset. Each day, the app calculates the exact sunset time for every site and checks the 4-hour window right after dusk using 15-minute NOAA forecast intervals instead of hourly averages, which can hide short bursts of rain.

It also tracks two ground conditions that matter on migration nights: past 24-hour rainfall (dry leaf litter soaks up early rain before amphibians come out) and topsoil temperature in the top 0-10 cm (amphibians stay underground if the ground is frozen, even on a mild evening).

**Crossing site ratings**
- **Likely (Green):** Average air temp at least 45°F, thawed topsoil (above 35°F), peak rain rate of 0.08 in/hr or higher, and at least 0.10 in total during the 4-hour window.
- **Possible (Yellow):** Thawed ground with lighter rain (0.03 to 0.07 in/hr), a short burst that might dry out quickly, or steady rain when air temps are between 40°F and 44.9°F.
- **Unlikely (Gray):** Too dry (under 0.03 in/hr), too cold (under 40°F), or frozen topsoil (35°F or colder).

**Top banner and ground-truth metrics**
The banner at the top summarizes how many of the six road crossings are rated Likely or Possible for tonight. If forecast models do not rate sites Likely, but the USGS mountain gauge measures at least 0.10 in over the past 6 hours while the topsoil is thawed (above 35°F) and evening air is 40°F or warmer, a Ground-Truth Override warning appears. Right below the banner, the page displays the evening migration window, measured 6-hour and 24-hour rainfall from the USGS mountain gauge, and direct links to USGS Station 402758074431301 and Weather Underground station INJHOPEW2.
"""
        )

    with st.expander("How the 0-10 road risk map was built"):
        st.markdown(
            """
All 981 NJDEP CHANJ road barrier segments in the Sourland study area were projected to meters (`EPSG:26918`, NAD83 / UTM Zone 18N) and scored in QGIS on a 0-10 scale using three ecological factors:

- **Vernal breeding proximity (0 to 4 pts):** +4 if the road intersects a 150 m core migration buffer around a certified vernal pool, +2 if it intersects NJDEP's ~300 m vernal habitat buffer outside 150 m, and 0 otherwise.
- **NJDEP road barrier severity (1 to 4 pts):** +4 for `Severe_hv` (high-volume road), +3 for `Severe` (major road barrier), and +2 for `Moderate` (2-lane or rural road), with +1 as a fallback for any lower class.
- **Upland forest core adjacency (0 to 2 pts):** +2 if the road sits within 50 m of an NJDEP CHANJ upland forest core, and 0 otherwise.

Scores are grouped into four tiers: **Critical (8-10)**, **High (6-7)**, **Moderate (4-5)**, and **Low (2-3)**.

**Crossing risk vs. road traffic class**
Road pop-ups show both our Crossing Risk Tier and NJDEP's Road Traffic Class because they measure different things. A quiet 2-lane rural road (`Moderate` traffic) can still score **Critical (8/10)** when it sits right next to an upland forest core and cuts within 150 m of a certified vernal pool. On the other hand, a high-volume road (`Severe_hv`) next to a forest core can reach **High (6/10)** even without a certified vernal pool nearby, while roads scoring 8 or 9 always have a certified pool within 150 m.

**Breakdown across all 981 segments**
- **Critical (8-10):** 14 segments (1.4%). The highest score in the study area is 9 (2 segments), since no high-volume highway overlaps a 150 m certified pool zone here.
- **High (6-7):** 27 segments (2.8%)
- **Moderate (4-5):** 494 segments (50.4%)
- **Low (2-3):** 446 segments (45.5%)

**Checking the model against known crossings**
Only 4.2% of all road segments (41 of 981) fall into the High or Critical tiers, yet 3 of the 6 known crossing sites (Stony Brook 3 at score 8, Ridge Rd at score 6, and Hopewell-Amwell Rd at score 6) are within 150 m of a High or Critical road. Both of the Score 9 segments in the study area are also within 400 m of an existing crossing site. More than 400 m away from the six monitored crossings, the model flags 31 unmonitored High and Critical segments (10 Critical and 21 High) as potential scouting targets.

**Known limitation (uncertified wetlands)**
The other three known crossings (Mountain Church Rd, Mountain Rd, and Snydertown Rd) each score 4 (Moderate). All three receive points for road barrier (+2) and nearby upland forest (+2), but 0 for vernal pools because NJDEP's layer only maps officially certified vernal pools. Uncertified pools on private land, woodland seeps, and stream crossings do not appear in state records, so local volunteer observations still fill an important gap.
"""
        )

    with st.expander("Site Breakdown tab"):
        st.markdown(
            """
Compares all six road crossings and Oracle Pool side by side with their rating, average air and topsoil temperatures, peak rain rate, 4-hour rain total, past 24-hour rainfall, and the reason behind each rating. Below the table, selecting any site from the dropdown plots its forecast rain rate (bar chart) and air temperature (line chart) in 15-minute steps across the 4-hour evening window.
"""
        )

    with st.expander("Data sources"):
        st.markdown(
            """
- **Weather and soil forecasts:** NOAA GFS/RRFS 15-minute and hourly models through [Open-Meteo](https://open-meteo.com/).
- **Live radar and 1-hour rainfall:** ~1 km NEXRAD base reflectivity (`n0q`) and MRMS past 1-hour rainfall (`mrms_p1h`) from [Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/), updating roughly every 5 minutes.
- **On-mountain ground readings:** [USGS Sourland Mountain rain gauge (402758074431301)](https://waterdata.usgs.gov/monitoring-location/USGS-402758074431301) and [Weather Underground station INJHOPEW2](https://www.wunderground.com/dashboard/pws/INJHOPEW2).
- **GIS habitat and road layers:** NJDEP Connecting Habitat Across New Jersey (CHANJ) wildlife road barriers and upland forest cores; NJDEP Landscape Project v3.4 certified vernal pools and vernal breeding habitat.
- **Basemaps and photo:** Esri World Light Gray Canvas and Reference Labels, OpenStreetMap, USGS National Map Topographic tiles, and spotted salamander photo by Riley Stanton (CC BY-SA 4.0).
"""
        )