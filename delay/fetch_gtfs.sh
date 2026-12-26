#!/bin/sh
# Fetch the current Muni GTFS for corridor geometry only (no timetable data are used).
set -eu
cd "$(dirname "$0")/.."
mkdir -p inputdata/gtfs/current
curl -L --fail --silent --show-error \
  https://muni-gtfs.apps.sfmta.com/data/muni_gtfs-current.zip \
  -o inputdata/gtfs/muni_gtfs.zip
unzip -q -o inputdata/gtfs/muni_gtfs.zip routes.txt trips.txt shapes.txt stops.txt \
  -d inputdata/gtfs/current
echo "Wrote inputdata/gtfs/current"
