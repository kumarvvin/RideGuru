# Houston map data package (#250)

The real Houston map is built from public OpenStreetMap data. It is **not in git**, because it is
too large and is a derived database under its own licence. It is kept as one archive in the owner's
storage and installed into a persistent folder, for example a Railway volume.

## Published package (26 December 2026)

| | |
|---|---|
| Archive | `rideguru-houston-map-20261224.tar.gz`, 30,889,667 bytes |
| Archive sha256 | `69be4328ca5992e715b4b07d86644d66501b3981dc9466a1d1065a5a20f25478` |
| Manifest | `rideguru-houston-map-20261224.manifest.json`: the source, the builder commit, per-file sha256 and the licence |
| Dataset id | `e2b49204fc7245768d568c8757baff08` (content digest of every data file) |
| Source extract | Geofabrik Texas, `texas-261224.osm.pbf`, 732,574,673 bytes |
| Source sha256 | `b5ff6f94cceb4f507952a9dd503f42a3d27a8f078fee8340f19efca319a41136` |
| OSM data as of | 2026-12-24T21:21:14Z |
| Builder | `scripts/build_houston_map.py` at commit `d2b37fe6cc611fec8a13ca85ede96cdba34a472e` |
| Area | 29.20–30.30 N, 96.10–94.70 W |
| Contents | 615,009 road nodes, 805,430 road edges, 24,675 water, park and airport shapes, 173,234 places and 126,653 street addresses |

## Licence and attribution

Map data © OpenStreetMap contributors, available under the
[Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/). The package is a
Derivative Database of OpenStreetMap and is offered under the ODbL 1.0. Anyone who receives it may
use it under those terms. The RideGuru map shows "© OpenStreetMap contributors" on screen, and that
credit must stay wherever the map is shown.

## Install (verified, atomic)

```sh
python3 -I scripts/houston_map_package.py install \
  --archive rideguru-houston-map-20261224.tar.gz \
  --manifest rideguru-houston-map-20261224.manifest.json \
  --dest /data/houston-map \
  --expect-sha256 69be4328ca5992e715b4b07d86644d66501b3981dc9466a1d1065a5a20f25478
```

Then set `RIDEGURU_MAP_DATA_DIR=/data/houston-map` and restart. Before anything changes, the installer
refuses:

- a different archive
- a changed, missing or extra file
- an unsafe path
- a dataset id that doesn't match

The previous copy is kept as `/data/houston-map.previous`. For Railway, see
`deploy/railway-protected/README.md`.

## Rebuild (reproducible)

A copy of the extract whose sha256 is the one above builds the same data, byte for byte:

```sh
sudo apt-get install osmium-tool && pip install -r requirements-mapdata.txt
sha256sum texas-261224.osm.pbf          # must print b5ff6f94…19efca319a41136
python3 scripts/build_houston_map.py --pbf texas-261224.osm.pbf --out /data/houston-map
```

- Expect `"dataset_id": "e2b49204fc7245768d568c8757baff08"` in the new `manifest.json`. Two independent
  builds on 26 December 2026 gave that id, about 2½ minutes each. Only `built_at` in `manifest.json`
  differs between builds.
- `pack` of the same folder always gives the same archive bytes.
- Geofabrik keeps dated extracts for a limited time. If the dated file is gone, use the owner's copy:
  the sha256 is what pins it.
- A newer extract builds a new dataset id. Publish it with `pack` and update this table.

## Package a new build

```sh
python3 -I scripts/houston_map_package.py pack --data /data/houston-map --out rideguru-houston-map-YYYYMMDD
```

It refuses a folder that doesn't match its own manifest.
