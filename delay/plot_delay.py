"""Create summary figures and aggregate-only maps from the delay tables."""

import base64
import io
import json
import math
from pathlib import Path
import sys
import urllib.request

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from PIL import Image, ImageEnhance, ImageOps
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import muni_delay as md

MIN_MAP_TRIPS = 3
RATE_BINS = [
    (1.0, "#fff3b0", "0–1"),
    (2.0, "#fed976", "1–2"),
    (3.0, "#feb24c", "2–3"),
    (5.0, "#fd8d3c", "3–5"),
    (8.0, "#f03b20", "5–8"),
    (np.inf, "#bd0026", ">8"),
]
ZERO_COLOR = "#e4fff9" #Swap to light blue-green; "#d9d9d9" Gray is too similar to background streets on map


def rate_color(value):
    if not np.isfinite(value) or value <= 0:
        return ZERO_COLOR
    for upper, color, _ in RATE_BINS:
        if value <= upper:
            return color
    return RATE_BINS[-1][1]


def _tile_coords(lon, lat, zoom):
    n = 2 ** zoom
    x = (lon + 180.0) / 360.0 * n
    lat_rad = np.radians(lat)
    y = (1.0 - np.arcsinh(np.tan(lat_rad)) / np.pi) / 2.0 * n
    return x, y


def _mute_tile(tile):
    """Make the standard OSM basemap quieter behind the data."""
    gray = ImageOps.grayscale(tile)
    gray = ImageEnhance.Contrast(gray).enhance(0.72)
    gray = ImageEnhance.Brightness(gray).enhance(1.12)
    rgb = Image.merge("RGB", (gray, gray, gray))
    return Image.blend(rgb, Image.new("RGB", tile.size, (250, 249, 245)), 0.28)


def fetch_base_tiles(seg, zoom, west_pad=1):
    """Fetch and cache muted OpenStreetMap tiles covering the corridor."""
    raw_cache = md.ROOT / "inputdata" / "map_tiles" / "osm" / str(zoom)
    cache = md.ROOT / "inputdata" / "map_tiles" / "osm_muted" / str(zoom)
    raw_cache.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    tile_size = 256
    xs, ys = [], []
    for row in seg.itertuples():
        for lon, lat in [(row.start_longitude, row.start_latitude), (row.end_longitude, row.end_latitude)]:
            x, y = _tile_coords(lon, lat, zoom)
            xs.append(int(math.floor(x)))
            ys.append(int(math.floor(y)))
    x0, x1, y0, y1 = min(xs) - west_pad, max(xs), min(ys), max(ys)

    tile_arrays = {}
    try:
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                raw_path = raw_cache / f"{x}_{y}.png"
                if not raw_path.exists():
                    url = f"https://tile.openstreetmap.org/{zoom}/{x}/{y}.png"
                    req = urllib.request.Request(url, headers={"User-Agent": "accelerometers-delay-map/1.0"})
                    with urllib.request.urlopen(req, timeout=20) as response:
                        raw_path.write_bytes(response.read())
                muted = _mute_tile(Image.open(raw_path).convert("RGB").resize((tile_size, tile_size)))
                muted.save(cache / f"{x}_{y}.png")
                tile_arrays[(x, y)] = muted
    except Exception as exc:
        print(f"Basemap unavailable: {exc}")
        return None

    stitched = Image.new("RGB", (tile_size * (x1 - x0 + 1), tile_size * (y1 - y0 + 1)))
    for (x, y), tile in tile_arrays.items():
        stitched.paste(tile, (tile_size * (x - x0), tile_size * (y - y0)))

    def tile_lat(y):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / (2 ** zoom)))))

    def tile_lon(x):
        return x / (2 ** zoom) * 360.0 - 180.0

    return {
        "image": stitched,
        "x0": x0, "x1": x1, "y0": y0, "y1": y1,
        "zoom": zoom, "cache": cache,
        "left": tile_lon(x0), "right": tile_lon(x1 + 1),
        "top": tile_lat(y0), "bottom": tile_lat(y1 + 1),
    }


def plot_summary(line, durations):
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    order = ["K", "M", "M/K shared"]
    line = line.set_index("line").reindex([x for x in order if x in set(line.line)]).reset_index()
    colors = {"K": "#437C93", "M": "#008547", "M/K shared": "#777777"}
    ax = axes[0]
    y = np.arange(len(line))
    ax.barh(y, line["mean_delay_min_per_trip"], color=[colors[x] for x in line["line"]])
    ax.set_yticks(y, line["line"])
    ax.invert_yaxis()
    for yi, (value, n) in enumerate(zip(line["mean_delay_min_per_trip"], line["n_trips"])):
        ax.text(value + 0.04, yi, f"{value:.2f} min  (n={n})", va="center", fontsize=9)
    ax.set_xlabel("Average low-speed minutes per trip")
    ax.set_title("A. Delay per trip")
    ax.set_xlim(0, line["mean_delay_min_per_trip"].max() * 1.45)

    ax = axes[1]
    for label in order:
        d = durations.loc[durations["line"] == label, "duration_min"].sort_values()
        if d.empty:
            continue
        ax.step(d, np.arange(1, len(d) + 1) / len(d), where="post", color=colors[label],
                label=f"{label} (n={len(d)})", linewidth=1.8)
    x_max = 5
    ax.set_xlim(0, x_max)
    ax.set_ylim(0, 1.02)
    ax.set_xticks(np.arange(0, x_max + 1, 1))
    ax.set_xlabel("Slow-period duration (minutes)")
    ax.set_ylabel("Cumulative share of periods")
    ax.set_title("B. Duration of low-speed periods")
    n_above = int((durations["duration_min"] > x_max).sum())
    if n_above:
        ax.text(0.98, 0.12, f"{n_above} period(s) longer than {x_max} min not shown",
                transform=ax.transAxes, ha="right", fontsize=8, color="#555555")
    ax.legend(frameon=False, fontsize=8)
    ax.grid(axis="y", alpha=0.2)
    for ax in axes:
        ax.spines[["top", "right"]].set_visible(False)
    fig.suptitle(
        "Muni K and M aboveground corridor: periods >30 s below 1 mph",
        fontsize=12,
    )
    fig.tight_layout()
    fig.savefig(md.OUTPUT_DIR / "delay_summary.svg")
    plt.close(fig)


def plot_static_map(seg):
    fig, ax = plt.subplots(figsize=(7.4, 7.4))
    # Use local metres so the corridor has a true geographic aspect.
    def xy(lon, lat):
        return (lon - md.ORIGIN_LON) * md.M_LON, (lat - md.ORIGIN_LAT) * md.M_LAT

    base = fetch_base_tiles(seg, 15, west_pad=1)
    if base is not None:
        left, bottom = xy(base["left"], base["bottom"])
        right, top = xy(base["right"], base["top"])
        ax.imshow(base["image"], extent=[left, right, bottom, top], origin="upper", zorder=0)

    route_x, route_y = [], []
    for row in seg.itertuples():
        x0, y0 = xy(row.start_longitude, row.start_latitude)
        x1, y1 = xy(row.end_longitude, row.end_latitude)
        route_x.extend([x0, x1])
        route_y.extend([y0, y1])
        ax.plot([x0, x1], [y0, y1], color=rate_color(row.mean_delay_min_per_trip_per_mi),
                linewidth=7, solid_capstyle="butt", zorder=2)
    # Extra room west keeps 19th Avenue comfortably inside the frame.
    ax.set_xlim(min(route_x) - 1000, max(route_x) + 250)
    ax.set_ylim(min(route_y) - 350, max(route_y) + 350)
    smoothed = seg.loc[seg["n_trips"] >= MIN_MAP_TRIPS]
    for name, offset in [("K", (-700, 150)), ("M", (-700, -350)), ("M/K shared", (450, 0))]:
        d = smoothed.loc[smoothed["line"] == name]
        if d.empty:
            continue
        i = 0 if name != "M/K shared" else len(d) - 1
        row = d.iloc[i]
        x, y = xy((row.start_longitude + row.end_longitude) / 2,
                  (row.start_latitude + row.end_latitude) / 2)
        ax.annotate(name, (x, y), xytext=offset, textcoords="offset points",
                    fontsize=11, fontweight="bold", color="#333333")

    stations = [
        ("Balboa Park", 37.7218, -122.4474),
        ("City College", 37.7230, -122.4514),
        ("West Portal", 37.74145, -122.46537),
    ]
    for name, lat, lon in stations:
        x, y = xy(lon, lat)
        ax.plot(x, y, marker="o", markersize=5, color="white", markeredgecolor="#333333", zorder=4)
        ax.annotate(name, (x, y), xytext=(8, 5), textcoords="offset points", fontsize=9, zorder=5)

    # Half-kilometre scale bar.
    xmin, xmax = ax.get_xlim()
    ymin, ymax = ax.get_ylim()
    x0 = xmin + 0.08 * (xmax - xmin)
    y0 = ymin + 0.06 * (ymax - ymin)
    ax.plot([x0, x0 + 500], [y0, y0], color="black", linewidth=2.5)
    ax.text(x0 + 250, y0 + 35, "500 m", ha="center", fontsize=8)

    handles = [Patch(facecolor=ZERO_COLOR, label="0")]
    handles += [Patch(facecolor=color, label=label) for _, color, label in RATE_BINS]
    ax.legend(handles=handles, title="Delay min. per trip per mi.", loc="lower right",
              frameon=True, fontsize=8, title_fontsize=8)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title("Average low-speed delay by corridor segment", fontsize=12)
    ax.text(0.01, 0.01, "Segments with fewer than 3 observed trips are not drawn.",
            transform=ax.transAxes, fontsize=7, color="#444444",
            bbox=dict(facecolor="white", alpha=0.7, edgecolor="none", pad=1.5))
    ax.text(0.99, 0.995, "© OpenStreetMap contributors", ha="right", va="top",
            transform=ax.transAxes, fontsize=6, color="#333333",
            bbox=dict(facecolor="white", alpha=0.7, edgecolor="none", pad=1.5))
    fig.subplots_adjust(left=0.02, right=0.98, top=0.94, bottom=0.02)
    fig.savefig(md.OUTPUT_DIR / "delay_map.svg")
    plt.close(fig)


def plot_html_map(seg):
    rows = seg.loc[seg["n_trips"] >= MIN_MAP_TRIPS].copy()
    payload = []
    for row in rows.itertuples():
        payload.append({
            "line": row.line,
            "start": [row.start_latitude, row.start_longitude],
            "end": [row.end_latitude, row.end_longitude],
            "start_m": int(row.segment_m),
            "end_m": int(row.segment_end_m),
            "trips": int(row.n_trips),
            "periods": int(row.n_delay_periods),
            "mean": round(float(row.mean_delay_min_per_trip), 3),
            "rate": round(float(row.mean_delay_min_per_trip_per_mi), 2),
            "color": rate_color(row.mean_delay_min_per_trip_per_mi),
        })
    stations = [
        {"name": "Balboa Park", "lat": 37.7218, "lon": -122.4474},
        {"name": "City College", "lat": 37.7230, "lon": -122.4514},
        {"name": "West Portal", "lat": 37.74145, "lon": -122.46537},
    ]
    base = fetch_base_tiles(seg, 14, west_pad=1)
    lon_min = pd.concat([seg["start_longitude"], seg["end_longitude"]]).min()
    lon_max = pd.concat([seg["start_longitude"], seg["end_longitude"]]).max()
    lat_min = pd.concat([seg["start_latitude"], seg["end_latitude"]]).min()
    lat_max = pd.concat([seg["start_latitude"], seg["end_latitude"]]).max()
    center = [(lat_min + lat_max) / 2, (lon_min + lon_max) / 2 - 0.0025]
    if base is not None:
        tiles = {}
        for y in range(base["y0"], base["y1"] + 1):
            for x in range(base["x0"], base["x1"] + 1):
                data = (base["cache"] / f"{x}_{y}.png").read_bytes()
                tiles[f"{base['zoom']}/{x}/{y}"] = "data:image/png;base64," + base64.b64encode(data).decode()
        tile_setup = f"""
const baseTiles = {json.dumps(tiles)};
const EmbeddedTiles = L.TileLayer.extend({{
  getTileUrl(coords) {{ return baseTiles[`${{coords.z}}/${{coords.x}}/${{coords.y}}`] || L.Util.emptyImageUrl; }}
}});
const map = L.map('map', {{minZoom: {base['zoom']}, maxZoom: {base['zoom']}, zoomControl: false}})
  .setView({json.dumps(center)}, {base['zoom']});
new EmbeddedTiles('', {{attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'}}).addTo(map);
"""
    else:
        tile_setup = """
const map = L.map('map');
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
  maxZoom: 19, className: 'muted-tiles',
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
}).addTo(map);
"""

    fit_js = "" if base is not None else """
if (lines.length) map.fitBounds(L.featureGroup(lines).getBounds().pad(0.12));
"""
    css = (Path(__file__).resolve().parent / "assets" / "leaflet.css").read_text()
    js = (Path(__file__).resolve().parent / "assets" / "leaflet.js").read_text()
    legend = '<div class="legend"><b>Delay min. per trip per mi.</b><br>'
    legend += f'<span class="swatch" style="background:{ZERO_COLOR}"></span>0<br>'
    for _, color, label in RATE_BINS:
        legend += f'<span class="swatch" style="background:{color}"></span>{label}<br>'
    legend += '</div>'

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Muni K and M low-speed delay</title>
<style>{css}</style>
<style>
html, body {{ height: 100%; margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
#map {{ height: 100%; }}
.title {{ position: absolute; z-index: 500; top: 14px; left: 54px; background: rgba(255,255,255,.94);
          padding: 10px 14px; border-radius: 5px; box-shadow: 0 1px 5px rgba(0,0,0,.3); max-width: 360px; }}
.title h1 {{ font-size: 16px; margin: 0 0 4px; }}
.title p {{ font-size: 11px; margin: 0; color: #444; line-height: 1.35; }}
.legend {{ position: absolute; z-index: 500; bottom: 24px; left: 14px; background: rgba(255,255,255,.95);
           padding: 9px 12px; border-radius: 5px; box-shadow: 0 1px 5px rgba(0,0,0,.25); font-size: 11px; line-height: 1.4; }}
.swatch {{ display: inline-block; width: 16px; height: 10px; margin-right: 6px; vertical-align: middle; }}
.leaflet-popup-content {{ font-size: 12px; line-height: 1.45; }}
.muted-tiles {{ filter: grayscale(0.9) brightness(1.08) contrast(0.82); }}
</style>
</head>
<body>
<div id="map"></div>
<div class="title">
  <h1>Muni K and M: routine low-speed delay</h1>
  <p>Average minutes per trip in each {md.SEGMENT_LENGTH} m segment, per mile.
     Slow periods are longer than {md.MIN_SLOW_SECONDS} s below 1 mph.
     Click a segment for counts.</p>
</div>
{legend}
<script>{js}</script>
<script>
const segments = {json.dumps(payload, separators=(",", ":"))};
const stations = {json.dumps(stations, separators=(",", ":"))};
{tile_setup}
const lines = [];
for (const s of segments) {{
  const line = L.polyline([s.start, s.end], {{color: s.color, weight: 11, opacity: 0.95, lineCap: 'butt'}}).addTo(map);
  line.bindPopup(
    `<b>${{s.line}}</b><br>${{s.start_m}}–${{s.end_m}} m from Balboa Park<br>` +
    `${{s.trips}} observed trips; ${{s.periods}} slow periods<br>` +
    `${{s.mean.toFixed(2)}} min per trip in this segment<br>` +
    `${{s.rate.toFixed(2)}} min per trip per mile`
  );
  lines.push(line);
}}
for (const st of stations) {{
  L.circleMarker([st.lat, st.lon], {{radius: 4, color: '#333', weight: 1, fillColor: '#fff', fillOpacity: 1}})
    .bindTooltip(st.name, {{permanent: false}}).addTo(map);
}}
{fit_js}
L.control.scale({{metric: true, imperial: false}}).addTo(map);
</script>
</body>
</html>
"""
    (md.OUTPUT_DIR / "delay_map.html").write_text(html)


def main():
    seg = pd.read_csv(md.OUTPUT_DIR / "delay_by_segment.csv")
    line = pd.read_csv(md.OUTPUT_DIR / "delay_by_line.csv")
    durations = pd.read_csv(md.OUTPUT_DIR / "delay_period_durations.csv")
    plot_summary(line, durations)
    plot_static_map(seg)
    plot_html_map(seg)
    print("Wrote delay_summary.svg, delay_map.svg and delay_map.html")


if __name__ == "__main__":
    main()
