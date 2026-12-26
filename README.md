# accelerometers
Functions for processing output from Sensor Logger and making power spectrum charts.
The goal of this project is to measure acceleration across frequency ranges
on various transportation modes to understand and document motion sickness triggers.

See app info at https://www.tszheichoi.com/sensorlogger.
And https://github.com/tszheichoi/awesome-sensor-logger/.
Technical note in "writeup/", viewable on the [online repo](https://github.com/zmsubin/accelerometers_pub/blob/main/writeup/TechNote.md).

Workflow:
0. Install the Sensor Logger app.
1. Export recordings with "Accelerometer" toggled as an included sensor at 100 Hz or as high as allowed.
    * You'll need to enable location tracking in the background for the app
on iOS, and it's useful to save location too for trip naming and reconstruction if needed. Try to keep each recording to ~>5-10 min and as much as possible limited to a single activity with a constant phone position.
2. Save the files in subfolders with the mode or other category desired. Move output zips to ignored input directory defaulting to "inputdata/".
3. Run unzip.sh from the inputdata directory, adjusting paths if needed.
4. (Optional) Adjust ModeKey.csv to customize the meta-categories of trip modes or activities.
    * You can also create alternative dictionaries and load at runtime using the command-line option '-m'.
5. Run analyze as a command-line python script ("python analyze.py") to make plots for new files and print stats and summary plot.
6. (Optional) Make additional custom plots using explore_analyzed in a notebook.

**If you are checking in code** and using notebooks, make sure to restart kernel and clear outputs, or otherwise mask your location, to avoid checking in personal
location info. The code is written to not reference any filenames or trip titles directly as variable names or literal strings.

Currently analyze_functionalized is not optimized for large numbers of trips, as it loads each file into memory and stores in a large dictionary. It's currently working fine for several dozen trips on a 16 GB RAM Mac mini. For future
development files could be first merged onto the (much sparser) interpolated output dataframe and then cleared from memory; or the output could be designed
to be built up incrementally over time in timestamped files and merged in another plotting script.

## Local transit delay analysis (`delay/`)

*Attribution: This pipeline was developed with substantial assistance from DeepSeek Flash Latest (TEE) via OpenRouter, running in OpenCode 2.6.7.*

The `delay/` pipeline is separate from the acceleration analysis. It measures routine low-speed time on the aboveground K and M alignments between Balboa Park and West Portal. It does not use GTFS schedules or running times; the current Muni GTFS is used only to locate the two alignments, their shared West Portal section, and nearby stations.

### Inputs

- `inputdata/Muni Train/*.zip`: all Muni Train recordings, old and new. The scripts read `Location.csv` and `Metadata.csv` directly from the zips, so these recordings do not need to be extracted with `unzip.sh`.
- `inputdata/gtfs/current/`: static route geometry from the current Muni GTFS. Run `sh delay/fetch_gtfs.sh` to fetch it.

### Method

- `Location.speed` is in m/s; negative values are invalid. Reported GPS speed is the primary signal. Coordinates are used for line assignment and distance along the corridor, not to calculate speed, because the coordinates have been rounded to roughly 100 m.
- A slow period is longer than 30 seconds below 1 mph (0.44704 m/s). A three-sample median suppresses single-sample speed glitches; threshold crossings are interpolated between fixes. Missing-speed gaps longer than 30 seconds are not bridged.
- Periods touching the first or last 30 seconds of a recording are flagged separately because they may include waiting before or after the ride. They are excluded from the primary results.
- The corridor is the M and K geometry within 250 m of the route, divided into 100 m segments. K and M have separate aboveground branches and a shared section approaching West Portal. Trips are assigned to K, M or the shared section using the portion of the route where the branches are distinct.
- Segment denominators count only trips with valid-speed observations bracketing that segment. Line averages use trips with at least 300 m of observed corridor exposure. This prevents missing speed data from being counted as zero-delay travel.

### Running

```sh
sh delay/fetch_gtfs.sh
python delay/run_delay.py
python delay/plot_delay.py
```

The plotting script caches muted OpenStreetMap tiles under `inputdata/map_tiles/` and embeds them in the HTML map, so the resulting map is self-contained.

### Outputs

All outputs are written to `outputdata/delay/`.

- `delay_periods_internal.csv`: one row per detected slow period, with dummy trip ID, UTC timestamp, latitude, longitude, duration, assigned line and segment, and quality flags. This file contains timestamps and is not for publication.
- `trip_coverage_internal.csv`: exposure and route-assignment diagnostics by dummy trip ID. Also internal.
- `delay_by_segment.csv`: public aggregate table with observed trip counts, average delay per trip, and delay per trip per mile for each 100 m segment. It contains no dates, timestamps, trip IDs, or filenames.
- `delay_by_line.csv`: public line-level averages and observed exposure.
- `delay_period_durations.csv`: public duration distribution without timestamps, locations, or trip IDs.
- `delay_map.html`: interactive map of the public segment aggregates on a muted OpenStreetMap background.
- `delay_map.svg` and `delay_summary.svg`: static map and summary figures for a writeup.

The plotting script reads only the public aggregate tables. Maps omit segments with fewer than three observed trips. Missing-speed recordings and the shared-section line attribution remain the main limitations; threshold and map-resolution constants are near the top of `delay/muni_delay.py` and `delay/run_delay.py`.

## ext
Zack's handy plotting functions.

## inputdata
Put gitignored input files here.

## outputdata
Output figs will appear here.

## scratch
Testing

## example_outputs
Sample figures

## writeup
Technical note

## delay
Separate pipeline for measuring low-speed periods on the aboveground K and M lines.

## accelerometers.py
Module for cleaning and calculating Power Spectrum

## analyze.py
Driver script

## explore_analyzed.ipynb
Additional user-customized plots

## unzip.sh
Adapted a bash script from Stack Overflow -- use at your own risk.

## ModeKey.csv
Dictionary of mode types to analyze (major categories above the minor mode categories implemented in subfolders).
