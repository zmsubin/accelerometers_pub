"""Functions for finding slow periods on the aboveground M and K lines."""

from pathlib import Path
import zipfile

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
INPUT_DIR = ROOT / "inputdata" / "Muni Train"
GTFS_DIR = ROOT / "inputdata" / "gtfs" / "current"
OUTPUT_DIR = ROOT / "outputdata" / "delay"

# Location.speed is m/s; one mile per hour is 0.44704 m/s.
# Distances are in m unless otherwise noted.
SPEED_LIMIT = 0.44704
MIN_SLOW_SECONDS = 30
EDGE_MARGIN = 30
CORRIDOR_BUFFER = 250
SEGMENT_LENGTH = 100
FULL_COVERAGE_FRACTION = 0.80

# A local tangent projection is accurate to well under a metre over this corridor.
ORIGIN_LAT = 37.735
ORIGIN_LON = -122.460
M_LAT = 110540.0
M_LON = 111320.0 * np.cos(np.radians(ORIGIN_LAT))
BALBOA = (37.7218, -122.4474)
WEST_PORTAL = (37.74145, -122.46537)


def lonlat_to_xy(lon, lat):
    return (lon - ORIGIN_LON) * M_LON, (lat - ORIGIN_LAT) * M_LAT


def load_corridor(gtfs_dir=GTFS_DIR):
    """Return clipped M and K shapes from Balboa Park to West Portal."""
    routes = pd.read_csv(gtfs_dir / "routes.txt", dtype=str)
    trips = pd.read_csv(
        gtfs_dir / "trips.txt",
        usecols=["route_id", "shape_id"],
        dtype=str,
    )
    shapes = pd.read_csv(gtfs_dir / "shapes.txt", dtype={"shape_id": str})

    corridor = {}
    for name in ["K", "M"]:
        route_ids = routes.loc[routes.route_short_name == name, "route_id"]
        shape_counts = trips.loc[trips.route_id.isin(route_ids), "shape_id"].value_counts()
        chosen = None
        for shape_id, count in shape_counts.items():
            d = shapes.loc[shapes.shape_id == shape_id].sort_values("shape_pt_sequence")
            if d.empty:
                continue
            x, y = lonlat_to_xy(d.shape_pt_lon.to_numpy(), d.shape_pt_lat.to_numpy())
            bx, by = lonlat_to_xy(*BALBOA[::-1])
            wx, wy = lonlat_to_xy(*WEST_PORTAL[::-1])
            i_balboa = int(np.argmin(np.hypot(x - bx, y - by)))
            i_west = int(np.argmin(np.hypot(x - wx, y - wy)))
            if i_balboa < i_west:
                chosen = (shape_id, count, i_balboa, i_west)
                break
        if chosen is None:
            raise RuntimeError(f"Could not find an outbound {name} shape through both endpoints")

        shape_id, count, i0, i1 = chosen
        d = shapes.loc[shapes.shape_id == shape_id].sort_values("shape_pt_sequence").iloc[i0:i1 + 1].copy()
        x, y = lonlat_to_xy(d.shape_pt_lon.to_numpy(), d.shape_pt_lat.to_numpy())
        chainage = np.r_[0.0, np.cumsum(np.hypot(np.diff(x), np.diff(y)))]
        d["x"], d["y"], d["s"] = x, y, chainage
        d["shape_id"] = shape_id
        d["line"] = name
        d.attrs["shape_trips"] = int(count)
        corridor[name] = d.reset_index(drop=True)
    return corridor


def split_shared(corridor):
    """Separate unique K/M branches from the section they share into West Portal."""
    k, m = corridor["K"], corridor["M"]
    k_to_m, _, _, _ = project_to_line(k["shape_pt_lon"], k["shape_pt_lat"], m)
    m_to_k, _, _, _ = project_to_line(m["shape_pt_lon"], m["shape_pt_lat"], k)
    k_overlap = np.flatnonzero(k_to_m <= 3.0)
    m_overlap = np.flatnonzero(m_to_k <= 3.0)
    if not len(k_overlap) or not len(m_overlap):
        raise RuntimeError("Could not locate the shared K/M alignment")
    k0, m0 = int(k_overlap[0]), int(m_overlap[0])

    unique = {"K": k.iloc[:k0 + 1].copy(), "M": m.iloc[:m0 + 1].copy()}
    shared = k.iloc[k0:].copy().reset_index(drop=True)
    x, y = lonlat_to_xy(shared.shape_pt_lon.to_numpy(), shared.shape_pt_lat.to_numpy())
    shared["s"] = np.r_[0.0, np.cumsum(np.hypot(np.diff(x), np.diff(y)))]
    shared["line"] = "M/K shared"
    for name, geom in unique.items():
        geom["line"] = name
        geom.reset_index(drop=True, inplace=True)
    return unique, shared


def project_to_line(lon, lat, line):
    """Project points onto a polyline, returning distance, chainage and snapped coordinates."""
    px, py = lonlat_to_xy(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
    x = line["x"].to_numpy()
    y = line["y"].to_numpy()
    s = line["s"].to_numpy()
    dist_out = np.full(len(px), np.nan)
    chain_out = np.full(len(px), np.nan)
    lat_out = np.full(len(px), np.nan)
    lon_out = np.full(len(px), np.nan)

    for i, (qx, qy) in enumerate(zip(px, py)):
        if not np.isfinite(qx) or not np.isfinite(qy):
            continue
        dx = np.diff(x)
        dy = np.diff(y)
        seg_len2 = dx**2 + dy**2
        t = np.clip(((qx - x[:-1]) * dx + (qy - y[:-1]) * dy) / seg_len2, 0, 1)
        nx = x[:-1] + t * dx
        ny = y[:-1] + t * dy
        j = int(np.argmin(np.hypot(qx - nx, qy - ny)))
        dist_out[i] = np.hypot(qx - nx[j], qy - ny[j])
        chain_out[i] = s[j] + t[j] * (s[j + 1] - s[j])
        lat_out[i] = line["shape_pt_lat"].iloc[j] + t[j] * (
            line["shape_pt_lat"].iloc[j + 1] - line["shape_pt_lat"].iloc[j]
        )
        lon_out[i] = line["shape_pt_lon"].iloc[j] + t[j] * (
            line["shape_pt_lon"].iloc[j + 1] - line["shape_pt_lon"].iloc[j]
        )
    return dist_out, chain_out, lat_out, lon_out


def read_trip(zip_path):
    """Read only the location and metadata files from a Sensor Logger zip."""
    with zipfile.ZipFile(zip_path) as archive:
        meta = pd.read_csv(archive.open("Metadata.csv")).iloc[0].to_dict()
        loc = pd.read_csv(archive.open("Location.csv"))

    loc = loc.sort_values("time").drop_duplicates("time").reset_index(drop=True)
    loc["speed"] = pd.to_numeric(loc["speed"], errors="coerce")
    loc.loc[loc["speed"] < 0, "speed"] = np.nan
    valid_position = (
        loc["latitude"].between(-90, 90)
        & loc["longitude"].between(-180, 180)
        & loc["latitude"].notna()
        & loc["longitude"].notna()
    )
    loc.loc[~valid_position, ["latitude", "longitude"]] = np.nan
    loc["t"] = (loc["time"] - loc["time"].min()) / 1e9
    return loc, meta


def median_filter(values, size=3):
    """Centred rolling median, used only to suppress one-sample speed glitches."""
    s = pd.Series(values)
    return s.rolling(size, center=True, min_periods=1).median().to_numpy()


def low_intervals(t, speed, threshold=SPEED_LIMIT, max_gap=30, merge_gap=0.01):
    """Return intervals where a sampled speed profile is below threshold.

    Speed is treated as linear between observations. Runs separated by a missing
    observation longer than max_gap are not joined. A short high-speed blip is
    suppressed by the median filter before this function is called.
    """
    t = np.asarray(t, dtype=float)
    speed = np.asarray(speed, dtype=float)
    valid = np.isfinite(t) & np.isfinite(speed)
    t, speed = t[valid], speed[valid]
    if len(t) < 2:
        return []

    keep = np.r_[True, np.diff(t) <= max_gap]
    group = np.cumsum(~keep)
    intervals = []
    for _, idx in pd.Series(np.arange(len(t))).groupby(group):
        ii = idx.to_numpy()
        ti = t[ii]
        vi = median_filter(speed[ii])
        if len(ti) < 2:
            continue
        for a, b, va, vb in zip(ti[:-1], ti[1:], vi[:-1], vi[1:]):
            if va < threshold and vb < threshold:
                intervals.append((a, b))
            elif va < threshold <= vb and vb != va:
                cross = a + (threshold - va) * (b - a) / (vb - va)
                intervals.append((a, cross))
            elif va >= threshold > vb and va != vb:
                cross = a + (va - threshold) * (b - a) / (va - vb)
                intervals.append((cross, b))

    if not intervals:
        return []
    intervals.sort()
    merged = [list(intervals[0])]
    for start, end in intervals[1:]:
        if start <= merged[-1][1] + merge_gap:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [tuple(x) for x in merged if x[1] > x[0]]


def find_events(loc, trip_id, threshold=SPEED_LIMIT, min_seconds=MIN_SLOW_SECONDS, max_gap=30):
    """Return one row per detected slow period, with internal timestamps."""
    intervals = low_intervals(
        loc["t"].to_numpy(),
        loc["speed"].to_numpy(),
        threshold=threshold,
        max_gap=max_gap,
    )
    t_min, t_max = loc["t"].min(), loc["t"].max()
    rows = []
    for start, end in intervals:
        duration = end - start
        if duration <= min_seconds:
            continue
        inside = loc[(loc["t"] >= start) & (loc["t"] <= end) & loc["latitude"].notna()]
        if inside.empty:
            continue
        mid = inside.iloc[(inside["t"] - start).abs().argsort().iloc[0]]
        rows.append({
            "trip_id": trip_id,
            "start_t": start,
            "end_t": end,
            "timestamp_utc": pd.to_datetime(loc["time"].iloc[0] + start * 1e9, unit="ns", utc=True),
            "latitude": inside["latitude"].median(),
            "longitude": inside["longitude"].median(),
            "duration_s": duration,
            "duration_min": duration / 60,
            "n_fixes": len(inside),
            "horizontal_accuracy_m": inside["horizontalAccuracy"].median()
            if "horizontalAccuracy" in inside else np.nan,
            "edge_period": start < t_min + EDGE_MARGIN or end > t_max - EDGE_MARGIN,
            "speed_source": "reported",
        })
    return pd.DataFrame(rows)


def assign_events(events, line, corridor, shared, shared_starts, buffer=CORRIDOR_BUFFER):
    """Assign one trip's events to its branch or the shared West Portal section."""
    if events.empty or line is None:
        return events.iloc[0:0].copy()
    events = events.copy()

    for name in ["line", "chainage_m", "distance_to_line", "snap_latitude", "snap_longitude"]:
        events[name] = np.nan
    events["in_corridor"] = False

    if line in ["K", "M"]:
        geom = corridor[line]
        dist, chain, snap_lat, snap_lon = project_to_line(
            events["longitude"], events["latitude"], geom
        )
        use_shared = chain >= shared_starts[line]
    elif line == "shared":
        geom = shared
        dist, chain, snap_lat, snap_lon = project_to_line(
            events["longitude"], events["latitude"], geom
        )
        use_shared = np.ones(len(events), dtype=bool)
    else:
        return events.iloc[0:0].copy()

    events["line"] = line
    events["chainage_m"] = chain
    events["distance_to_line"] = dist
    events["snap_latitude"] = snap_lat
    events["snap_longitude"] = snap_lon
    events["in_corridor"] = dist <= buffer

    if use_shared.any():
        idx = events.index[use_shared & events["in_corridor"]]
        if len(idx):
            sd, ss, slat, slon = project_to_line(
                events.loc[idx, "longitude"], events.loc[idx, "latitude"], shared
            )
            events.loc[idx, "line"] = shared["line"].iloc[0]
            events.loc[idx, "chainage_m"] = ss
            events.loc[idx, "distance_to_line"] = sd
            events.loc[idx, "snap_latitude"] = slat
            events.loc[idx, "snap_longitude"] = slon
            events.loc[idx, "in_corridor"] = sd <= buffer

    events["segment_m"] = np.floor(events["chainage_m"] / SEGMENT_LENGTH) * SEGMENT_LENGTH
    return events


def _exposure(loc, geom):
    valid = loc.loc[loc["speed"].notna() & loc["latitude"].notna()]
    result = {"segments": set(), "start": np.nan, "end": np.nan, "distance_m": 0.0}
    if len(valid) < 2:
        return result
    d, s, _, _ = project_to_line(valid["longitude"], valid["latitude"], geom)
    within = d <= CORRIDOR_BUFFER
    if not within.any():
        return result
    result["start"] = float(np.nanmin(s[within]))
    result["end"] = float(np.nanmax(s[within]))

    # Exposure only where valid speed observations bracket the passage. This
    # prevents missing-speed gaps from being counted as zero-delay travel.
    tt = valid["t"].to_numpy()
    ss = np.asarray(s)
    dd = np.asarray(d)
    max_speed = 35.0  # m/s, generous upper bound for a Muni train
    exposed = set()
    n_segments = int(np.ceil(geom["s"].max() / SEGMENT_LENGTH))
    for i in range(len(valid) - 1):
        dt = tt[i + 1] - tt[i]
        if dt > 30 or dt <= 0 or dd[i] > CORRIDOR_BUFFER or dd[i + 1] > CORRIDOR_BUFFER:
            continue
        if abs(ss[i + 1] - ss[i]) > max_speed * dt + 2 * SEGMENT_LENGTH:
            continue
        lo, hi = sorted((ss[i], ss[i + 1]))
        a = int(max(0, np.floor(lo / SEGMENT_LENGTH)))
        b = int(min(n_segments - 1, np.floor(hi / SEGMENT_LENGTH)))
        exposed.update(range(a, b + 1))
    result["segments"] = exposed
    result["distance_m"] = len(exposed) * SEGMENT_LENGTH
    return result


def trip_route_and_coverage(loc, corridor, shared):
    """Assign a trip to K, M or their shared section and find observed exposure."""
    valid = loc.loc[loc["speed"].notna() & loc["latitude"].notna()].copy()
    result = {
        "line": None,
        "coverage_start": np.nan,
        "coverage_end": np.nan,
        "exposed_segments": set(),
        "exposure_distance_m": 0.0,
        "shared_exposed_segments": set(),
        "shared_exposure_distance_m": 0.0,
        "branch_points": 0,
        "line_margin": np.nan,
        "platform_distance": np.nan,
    }
    if len(valid) < 2:
        return result

    dist = {}
    for name, geom in corridor.items():
        d, _, _, _ = project_to_line(valid["longitude"], valid["latitude"], geom)
        dist[name] = d
    near_either = (dist["K"] <= CORRIDOR_BUFFER) | (dist["M"] <= CORRIDOR_BUFFER)
    if not near_either.any():
        return result

    diff = dist["M"][near_either] - dist["K"][near_either]  # positive means closer to K
    result["platform_distance"] = float(np.nanmin([np.nanmedian(dist["K"][near_either]),
                                                   np.nanmedian(dist["M"][near_either])]))
    # K and M share the last section into West Portal. Only points where the
    # two shapes are clearly separated can identify which branch was ridden.
    branch_points = int(np.sum(np.abs(diff) > 80))
    result["branch_points"] = branch_points
    if branch_points < 3:
        result["line"] = "shared"
        result["line_margin"] = 0.0
        exposure = _exposure(loc, shared)
        result["exposed_segments"] = exposure["segments"]
        result["exposure_distance_m"] = exposure["distance_m"]
        result["coverage_start"], result["coverage_end"] = exposure["start"], exposure["end"]
        result["shared_exposed_segments"] = set(exposure["segments"])
        result["shared_exposure_distance_m"] = exposure["distance_m"]
        return result

    name = "K" if np.nanmean(diff) > 0 else "M"
    result["line"] = name
    result["line_margin"] = float(abs(np.nanmean(diff)))
    exposure = _exposure(loc, corridor[name])
    result["exposed_segments"] = exposure["segments"]
    result["exposure_distance_m"] = exposure["distance_m"]
    result["coverage_start"], result["coverage_end"] = exposure["start"], exposure["end"]
    shared_exposure = _exposure(loc, shared)
    result["shared_exposed_segments"] = shared_exposure["segments"]
    result["shared_exposure_distance_m"] = shared_exposure["distance_m"]
    return result


def corridor_segments(geoms):
    """Build a fixed-distance segment table for each route or the shared section."""
    rows = []
    for name, line in geoms.items():
        label = "M/K shared" if name == "shared" else name
        length = float(line["s"].max())
        n = int(np.ceil(length / SEGMENT_LENGTH))
        for i in range(n):
            start = i * SEGMENT_LENGTH
            end = min((i + 1) * SEGMENT_LENGTH, length)
            mid = (start + end) / 2
            lat = np.interp(mid, line["s"], line["shape_pt_lat"])
            lon = np.interp(mid, line["s"], line["shape_pt_lon"])
            rows.append({
                "line": label, "segment_m": start, "segment_end_m": end,
                "segment_length_m": end - start, "latitude": lat, "longitude": lon,
                "start_latitude": np.interp(start, line["s"], line["shape_pt_lat"]),
                "start_longitude": np.interp(start, line["s"], line["shape_pt_lon"]),
                "end_latitude": np.interp(end, line["s"], line["shape_pt_lat"]),
                "end_longitude": np.interp(end, line["s"], line["shape_pt_lon"]),
            })
    return pd.DataFrame(rows)
