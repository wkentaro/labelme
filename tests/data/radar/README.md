# Radar fixtures

`capella_anchorage_slc.tif` is a 192×192 crop of two ships at anchor, taken from Capella Space's single-look complex scene `CAPELLA_C09_SP_SLC_HH_20230731182357_20230731182421`, starting at row 7560 and column 640. It keeps the source's complex int16 samples.

Source: [Capella Space Open Data](https://registry.opendata.aws/capella_opendata/), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

Regenerate it with `uv run python tests/data/radar/fetch_capella_anchorage.py`, which downloads only the file header and the two tiles under the crop.
