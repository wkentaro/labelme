from __future__ import annotations

import io
import urllib.request
from pathlib import Path
from typing import Final

import numpy as np
import tifffile

SOURCE_URL: Final = (
    "https://capella-open-data.s3.us-west-2.amazonaws.com/data/2023/7/31/"
    "CAPELLA_C09_SP_SLC_HH_20230731182357_20230731182421/"
    "CAPELLA_C09_SP_SLC_HH_20230731182357_20230731182421.tif"
)
HEADER_BYTES: Final = 1 << 16
CROP_TOP: Final = 7560
CROP_LEFT: Final = 640
CROP_SIZE: Final = 192
FIXTURE_PATH: Final = Path(__file__).parent / "capella_anchorage_slc.tif"


def _fetch_bytes(*, start: int, length: int) -> bytes:
    request = urllib.request.Request(
        SOURCE_URL, headers={"Range": f"bytes={start}-{start + length - 1}"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def _fetch_tile(*, page: tifffile.TiffPage, tile_row: int, tile_col: int) -> np.ndarray:
    index = tile_row * -(-page.imagewidth // page.tilewidth) + tile_col
    encoded = _fetch_bytes(
        start=page.dataoffsets[index], length=page.databytecounts[index]
    )
    tile = page.decode(encoded, index)[0]
    assert tile is not None
    return tile.reshape(page.tilelength, page.tilewidth)


def fetch_crop() -> np.ndarray:
    header = io.BytesIO(_fetch_bytes(start=0, length=HEADER_BYTES))
    with tifffile.TiffFile(header) as tif:
        page = tif.pages.first
        tile_rows = range(
            CROP_TOP // page.tilelength, -(-(CROP_TOP + CROP_SIZE) // page.tilelength)
        )
        tile_cols = range(
            CROP_LEFT // page.tilewidth, -(-(CROP_LEFT + CROP_SIZE) // page.tilewidth)
        )
        mosaic = np.block(
            [
                [
                    _fetch_tile(page=page, tile_row=tile_row, tile_col=tile_col)
                    for tile_col in tile_cols
                ]
                for tile_row in tile_rows
            ]
        )
        top = CROP_TOP - tile_rows.start * page.tilelength
        left = CROP_LEFT - tile_cols.start * page.tilewidth
    return mosaic[top : top + CROP_SIZE, left : left + CROP_SIZE]


def write_complex_int16_tiff(*, path: Path, samples: np.ndarray) -> None:
    parts = np.stack([samples.real, samples.imag], axis=-1)
    pairs = parts.astype("<i2")
    assert np.array_equal(pairs, parts)
    tifffile.imwrite(path, pairs.view("<i4")[..., 0])
    with tifffile.TiffFile(path, mode="r+") as tif:
        tif.pages.first.tags["SampleFormat"].overwrite(tifffile.SAMPLEFORMAT.COMPLEXINT)


if __name__ == "__main__":
    write_complex_int16_tiff(path=FIXTURE_PATH, samples=fetch_crop())
