"""Detect slow periods in Muni Train recordings and build map/summary tables."""

from collections import defaultdict
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import muni_delay as md

MIN_LINE_EXPOSURE = 300  # metres; excludes very short corridor fragments from line averages
M_PER_MI = 1609.344 # m per mile


def main():
    corridor = md.load_corridor()
    unique, shared = md.split_shared(corridor)
    geoms = {"K": unique["K"], "M": unique["M"], "shared": shared}
    segments = md.corridor_segments(geoms)
    shared_starts = {"K": unique["K"]["s"].max(), "M": unique["M"]["s"].max()}
    segment_keys = set(zip(segments["line"], segments["segment_m"]))

    md.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    zips = sorted(md.INPUT_DIR.glob("*.zip"))

    event_frames = []
    trips = []
    for i, zip_path in enumerate(zips, start=1):
        trip_id = f"trip_{i:03d}"
        loc, _ = md.read_trip(zip_path)
        route = md.trip_route_and_coverage(loc, corridor, shared)
        events = md.find_events(loc, trip_id)

        if not events.empty:
            if route["line"] is None:
                events = events.copy()
                for col in ["line", "chainage_m", "distance_to_line", "snap_latitude", "snap_longitude", "segment_m"]:
                    events[col] = np.nan
                events["in_corridor"] = False
            else:
                events = md.assign_events(
                    events, route["line"], corridor, shared, shared_starts
                )
            events["trip_line"] = route["line"]
            event_frames.append(events)

        trips.append({
            "trip_id": trip_id,
            "trip_line": route["line"],
            "branch_points": route["branch_points"],
            "line_margin_m": route["line_margin"],
            "coverage_start_m": route["coverage_start"],
            "coverage_end_m": route["coverage_end"],
            "exposure_distance_m": route["exposure_distance_m"],
            "shared_exposure_distance_m": route["shared_exposure_distance_m"],
            "n_location_fixes": len(loc),
            "valid_speed_fraction": float(loc["speed"].notna().mean()),
            "exposed_segments": route["exposed_segments"],
            "shared_exposed_segments": route["shared_exposed_segments"],
        })
        if i % 25 == 0 or i == len(zips):
            print(f"processed {i}/{len(zips)} trips", flush=True)

    events = pd.concat(event_frames, ignore_index=True) if event_frames else pd.DataFrame()
    trips_df = pd.DataFrame(trips)

    # Add trip totals and retain a private coverage table for reproducibility.
    primary = events.loc[events["in_corridor"].fillna(False) & ~events["edge_period"].fillna(True)].copy()
    trip_delay = primary.groupby("trip_id")["duration_s"].sum() / 60
    trip_events = primary.groupby("trip_id").size()
    trips_df["delay_min"] = trips_df["trip_id"].map(trip_delay).fillna(0.0)
    trips_df["n_primary_delay_periods"] = trips_df["trip_id"].map(trip_events).fillna(0).astype(int)
    trips_df["sufficient_exposure"] = trips_df["exposure_distance_m"] >= MIN_LINE_EXPOSURE

    # Exposed trips for each map segment. K/M exposures use the branch shape;
    # shared-section exposure includes every trip that traversed that track.
    exposure = defaultdict(set)
    for row in trips_df.itertuples():
        tid = row.trip_id
        if row.trip_line in ["K", "M"]:
            for seg in row.exposed_segments:
                key = (row.trip_line, seg * md.SEGMENT_LENGTH)
                if key in segment_keys:
                    exposure[key].add(tid)
            for seg in row.shared_exposed_segments:
                key = ("M/K shared", seg * md.SEGMENT_LENGTH)
                if key in segment_keys:
                    exposure[key].add(tid)
        elif row.trip_line == "shared":
            for seg in row.exposed_segments:
                key = ("M/K shared", seg * md.SEGMENT_LENGTH)
                if key in segment_keys:
                    exposure[key].add(tid)

    segments["n_trips"] = [
        len(exposure.get((r.line, r.segment_m), set())) for r in segments.itertuples()
    ]
    event_by_segment = primary.groupby(["line", "segment_m"]).agg(
        total_delay_s=("duration_s", "sum"),
        n_delay_periods=("duration_s", "size"),
    ).reset_index()
    segments = segments.merge(event_by_segment, on=["line", "segment_m"], how="left")
    segments["n_delay_periods"] = segments["n_delay_periods"].fillna(0).astype(int)
    segments["total_delay_s"] = segments["total_delay_s"].fillna(0.0)
    segments["total_delay_min"] = segments["total_delay_s"] / 60
    segments["mean_delay_min_per_trip"] = np.where(
        segments["n_trips"] > 0, segments["total_delay_min"] / segments["n_trips"], np.nan
    )
    segments["mean_delay_min_per_trip_per_mi"] = (
        segments["mean_delay_min_per_trip"] / (segments["segment_length_m"] / M_PER_MI)
    )
    segments.loc[segments["n_trips"] == 0, "mean_delay_min_per_trip_per_mi"] = np.nan

    # Line totals count all corridor delay belonging to eligible trips,
    # including shared-section delay for trips identified as K or M.
    eligible = trips_df.loc[trips_df["sufficient_exposure"] & trips_df["trip_line"].notna()]
    eligible_ids = set(eligible["trip_id"])
    eligible_events = primary.loc[primary["trip_id"].isin(eligible_ids)]
    line_rows = []
    for line in ["K", "M", "shared"]:
        label = "M/K shared" if line == "shared" else line
        t = eligible.loc[eligible["trip_line"] == line]
        e = eligible_events.loc[eligible_events["trip_line"] == line]
        if t.empty:
            continue
        total_min = e["duration_s"].sum() / 60
        exposure_mi = t["exposure_distance_m"].sum() / M_PER_MI
        n_with_delay = e.loc[e["duration_s"] > 0, "trip_id"].nunique()
        line_rows.append({
            "line": label,
            "n_trips": len(t),
            "total_observed_mi": exposure_mi,
            "mean_observed_mi_per_trip": exposure_mi / len(t),
            "n_delay_periods": len(e),
            "n_trips_with_delay": n_with_delay,
            "pct_trips_with_delay": 100 * n_with_delay / len(t),
            "total_delay_min": total_min,
            "mean_delay_min_per_trip": total_min / len(t),
            "mean_delay_min_per_trip_per_mi": total_min / exposure_mi if exposure_mi else np.nan,
        })
    line_summary = pd.DataFrame(line_rows)

    # Private intermediate output: one row per slow period with timestamp.
    event_columns = [
        "trip_id", "timestamp_utc", "latitude", "longitude", "duration_s", "duration_min",
        "trip_line", "line", "chainage_m", "segment_m", "distance_to_line_m",
        "in_corridor", "edge_period", "speed_source", "n_fixes", "horizontal_accuracy_m",
    ]
    events_out = events.rename(columns={"distance_to_line": "distance_to_line_m"})
    for col in event_columns:
        if col not in events_out:
            events_out[col] = np.nan
    events_out = events_out[event_columns].sort_values(["trip_id", "timestamp_utc"])
    events_out.to_csv(md.OUTPUT_DIR / "delay_periods_internal.csv", index=False)

    coverage_out = trips_df.copy()
    for col in ["exposed_segments", "shared_exposed_segments"]:
        coverage_out[col] = coverage_out[col].apply(lambda x: len(x))
    coverage_out = coverage_out.drop(columns=["sufficient_exposure"])
    coverage_out.to_csv(md.OUTPUT_DIR / "trip_coverage_internal.csv", index=False)

    # Public outputs: deliberately no timestamps, dates, trip identifiers or filenames.
    public_segments = segments[[
        "line", "segment_m", "segment_end_m", "segment_length_m",
        "start_latitude", "start_longitude", "end_latitude", "end_longitude",
        "n_trips", "n_delay_periods", "total_delay_min",
        "mean_delay_min_per_trip", "mean_delay_min_per_trip_per_mi",
    ]].copy()
    public_segments.to_csv(md.OUTPUT_DIR / "delay_by_segment.csv", index=False)
    line_summary.to_csv(md.OUTPUT_DIR / "delay_by_line.csv", index=False)

    durations = primary[["duration_min", "line", "trip_line"]].copy()
    durations.to_csv(md.OUTPUT_DIR / "delay_period_durations.csv", index=False)

    print(f"\nTrips with a corridor match: {trips_df['trip_line'].notna().sum()}/{len(trips_df)}")
    print(trips_df["trip_line"].fillna("none").value_counts().to_string())
    print(f"Slow periods detected: {len(events)}; primary in-corridor periods: {len(primary)}")
    print("\nLine summary")
    print(line_summary.round(2).to_string(index=False))
    print(f"\nWrote outputs to {md.OUTPUT_DIR}")


if __name__ == "__main__":
    main()
