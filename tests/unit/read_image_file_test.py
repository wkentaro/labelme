from __future__ import annotations

import io
import json
import struct
import zlib
from pathlib import Path
from typing import Final
from typing import Literal

import numpy as np
import PIL.features
import PIL.Image
import pytest
import tifffile

from labelme._core._annotation_file import RASTER_MAX_SIDE
from labelme._core._annotation_file import AnnotationFileReadError
from labelme._core._annotation_file import ImageDecodeLimitError
from labelme._core._annotation_file import ImageTooLargeError
from labelme._core._annotation_file import read_annotation_file
from labelme._core._annotation_file import read_image_file
from tests.data.radar.fetch_capella_anchorage import fetch_crop


def _make_image(*, tmp_path: Path, filename: str, mode: str) -> Path:
    channels = 4 if mode == "RGBA" else 3
    arr = np.random.randint(0, 255, (100, 100, channels), dtype=np.uint8)
    path = tmp_path / filename
    PIL.Image.fromarray(arr, mode=mode).save(str(path))
    return path


def test_tiff_without_alpha_encoded_as_jpeg(*, tmp_path: Path) -> None:
    path = _make_image(tmp_path=tmp_path, filename="test.tiff", mode="RGB")
    data = read_image_file(filename=str(path))
    assert data[:2] == b"\xff\xd8"


def test_tiff_with_alpha_encoded_as_png(*, tmp_path: Path) -> None:
    path = _make_image(tmp_path=tmp_path, filename="test.tiff", mode="RGBA")
    data = read_image_file(filename=str(path))
    assert data[:4] == b"\x89PNG"


def test_corrupt_tiff_raises_os_error(*, tmp_path: Path) -> None:
    path = tmp_path / "corrupt.tiff"
    path.write_bytes(b"II*\x00")

    with pytest.raises(OSError, match="failed to read image"):
        read_image_file(filename=str(path))


def test_jpeg_returns_raw_bytes(*, tmp_path: Path) -> None:
    path = _make_image(tmp_path=tmp_path, filename="test.jpg", mode="RGB")
    data = read_image_file(filename=str(path))
    assert data == path.read_bytes()


def test_png_ending_early_raises_os_error(*, tmp_path: Path) -> None:
    path = _make_image(tmp_path=tmp_path, filename="test.png", mode="RGB")
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])

    with pytest.raises(OSError, match="image file is truncated"):
        read_image_file(filename=str(path))


def test_png_returns_raw_bytes(*, tmp_path: Path) -> None:
    path = _make_image(tmp_path=tmp_path, filename="test.png", mode="RGB")
    data = read_image_file(filename=str(path))
    assert data == path.read_bytes()


@pytest.mark.skipif(
    not PIL.features.check_codec("jpg_2000"), reason="Pillow needs OpenJPEG"
)
@pytest.mark.parametrize("suffix", [".jp2", ".jpx", ".j2k", ".j2c"])
@pytest.mark.parametrize("mode", ["L", "RGB", "RGBA", "I;16"])
def test_jpeg2000_encoded_as_lossless_png(
    *, tmp_path: Path, suffix: str, mode: str
) -> None:
    path = tmp_path / f"image{suffix}"
    rng = np.random.default_rng(0)
    shape = (24, 32) if mode in ("L", "I;16") else (24, 32, len(mode))
    pixels = rng.integers(
        0,
        65536 if mode == "I;16" else 256,
        size=shape,
        dtype=np.uint16 if mode == "I;16" else np.uint8,
    )
    PIL.Image.fromarray(pixels).save(
        path, format="JPEG2000", no_jp2=suffix in (".j2k", ".j2c")
    )

    data = read_image_file(filename=str(path))

    with PIL.Image.open(io.BytesIO(data)) as decoded:
        assert decoded.format == "PNG"
        np.testing.assert_array_equal(np.asarray(decoded), pixels)


def test_cmyk_jpeg_returns_raw_bytes(*, tmp_path: Path) -> None:
    arr = np.random.randint(0, 255, (100, 100, 4), dtype=np.uint8)
    path = tmp_path / "test.jpg"
    PIL.Image.fromarray(arr, mode="CMYK").save(str(path))
    with PIL.Image.open(path) as image:
        assert image.mode == "CMYK"

    data = read_image_file(filename=str(path))

    assert data == path.read_bytes()


def test_16bit_grayscale_png_returns_raw_bytes(*, tmp_path: Path) -> None:
    arr = np.random.randint(0, 65535, (100, 100), dtype=np.uint16)
    path = tmp_path / "test.png"
    PIL.Image.fromarray(arr).save(str(path))
    with PIL.Image.open(path) as image:
        assert image.mode == "I;16"

    data = read_image_file(filename=str(path))

    assert data == path.read_bytes()


def _gradient_16bit() -> np.ndarray:
    return np.linspace(0, 65535, 32 * 24).reshape(24, 32).astype(np.uint16)


def test_16bit_pgm_keeps_its_16_bits(*, tmp_path: Path) -> None:
    path = tmp_path / "test.pgm"
    PIL.Image.fromarray(_gradient_16bit()).save(str(path))

    data = read_image_file(filename=str(path))

    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.format == "PNG"
        np.testing.assert_array_equal(np.asarray(image), _gradient_16bit())


@pytest.mark.parametrize("byteorder", ["<", ">"])
def test_16bit_grayscale_tiff_keeps_its_16_bits(
    *, tmp_path: Path, byteorder: Literal["<", ">"]
) -> None:
    path = tmp_path / "test.tif"
    tifffile.imwrite(path, _gradient_16bit(), byteorder=byteorder)

    data = read_image_file(filename=str(path))

    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.format == "PNG"
        np.testing.assert_array_equal(np.asarray(image), _gradient_16bit())


def test_16bit_lzw_grayscale_tiff_keeps_its_16_bits(*, tmp_path: Path) -> None:
    """Pillow-readable LZW TIFFs do not require the optional imagecodecs package."""
    path = tmp_path / "test.tif"
    pixels = _gradient_16bit()
    PIL.Image.fromarray(pixels).save(path, compression="tiff_lzw")

    data = read_image_file(filename=str(path))

    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.format == "PNG"
        np.testing.assert_array_equal(np.asarray(image), pixels)


def test_16bit_gray_alpha_tiff_keeps_its_gray_16_bits(*, tmp_path: Path) -> None:
    path = tmp_path / "test.tif"
    alpha = np.full_like(_gradient_16bit(), 65535)
    tifffile.imwrite(
        path,
        np.dstack([_gradient_16bit(), alpha]),
        photometric="minisblack",
        extrasamples=["unassalpha"],
    )

    data = read_image_file(filename=str(path))

    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.format == "PNG"
        np.testing.assert_array_equal(np.asarray(image), _gradient_16bit())


def test_16bit_png_with_exif_rotation_keeps_its_16_bits(*, tmp_path: Path) -> None:
    path = tmp_path / "test.png"
    exif = PIL.Image.Exif()
    exif[0x0112] = 6  # Orientation: rotate 90 degrees clockwise to display
    PIL.Image.fromarray(_gradient_16bit()).save(str(path), exif=exif)

    data = read_image_file(filename=str(path))

    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.format == "PNG"
        np.testing.assert_array_equal(
            np.asarray(image), np.rot90(_gradient_16bit(), k=-1)
        )


def test_float_image_is_scaled_to_8_bits(*, tmp_path: Path) -> None:
    path = tmp_path / "test.pfm"
    arr = np.linspace(-1.0, 3.0, 32 * 24, dtype=np.float32).reshape(24, 32)
    PIL.Image.fromarray(arr).save(str(path))

    data = read_image_file(filename=str(path))

    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.mode == "L"
        assert image.size == (32, 24)


@pytest.mark.parametrize("ext", ["gif", "bmp"])
def test_palette_image_without_alpha_encoded_as_jpeg(
    *, tmp_path: Path, ext: str
) -> None:
    arr = np.random.randint(0, 255, (100, 100, 3), dtype=np.uint8)
    path = tmp_path / f"test.{ext}"
    PIL.Image.fromarray(arr, mode="RGB").convert("P").save(str(path))
    with PIL.Image.open(path) as image:
        assert image.mode == "P"

    data = read_image_file(filename=str(path))
    assert data[:2] == b"\xff\xd8"


def test_transparent_palette_gif_encoded_as_png(*, tmp_path: Path) -> None:
    arr = np.random.randint(0, 255, (100, 100, 4), dtype=np.uint8)
    arr[:20, :20, 3] = 0
    path = tmp_path / "test.gif"
    PIL.Image.fromarray(arr, mode="RGBA").save(str(path), transparency=0)
    with PIL.Image.open(path) as image:
        assert image.mode == "P"
        assert "transparency" in image.info

    data = read_image_file(filename=str(path))
    assert data[:4] == b"\x89PNG"
    with PIL.Image.open(io.BytesIO(data)) as image:
        assert "transparency" in image.info


def test_palette_with_alpha_tiff_encoded_as_png(*, tmp_path: Path) -> None:
    path = tmp_path / "test.tiff"
    PIL.Image.new("PA", (100, 100)).save(str(path))
    with PIL.Image.open(path) as image:
        assert image.mode == "PA"

    data = read_image_file(filename=str(path))
    assert data[:4] == b"\x89PNG"


def test_bilevel_image_encoded_as_jpeg_without_widening(*, tmp_path: Path) -> None:
    path = tmp_path / "test.bmp"
    PIL.Image.new("1", (100, 100)).save(str(path))
    with PIL.Image.open(path) as image:
        assert image.mode == "1"

    data = read_image_file(filename=str(path))
    assert data[:2] == b"\xff\xd8"
    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.mode == "L"


def test_multispectral_tiff_float32(*, tmp_path: Path) -> None:
    arr = np.random.rand(64, 64, 5).astype(np.float32) * 0.5
    path = tmp_path / "multispectral.tif"
    tifffile.imwrite(str(path), arr)

    data = read_image_file(filename=str(path))
    assert data[:2] == b"\xff\xd8"

    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.mode == "RGB"
        assert image.size == (64, 64)


def test_grayscale_tiff_float32(*, tmp_path: Path) -> None:
    arr = np.random.rand(64, 64).astype(np.float32)
    path = tmp_path / "grayscale.tif"
    tifffile.imwrite(str(path), arr)

    data = read_image_file(filename=str(path))
    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.size == (64, 64)


def test_constant_value_tiff_returns_black(*, tmp_path: Path) -> None:
    arr = np.full((64, 64), 42.0, dtype=np.float32)
    path = tmp_path / "constant.tif"
    tifffile.imwrite(str(path), arr)

    data = read_image_file(filename=str(path))
    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.size == (64, 64)
        assert np.array(image).max() == 0


_RAMP_16BIT: Final = np.tile(np.arange(64, dtype=np.uint16) * 1000, (48, 1))


@pytest.mark.parametrize(
    ("white_zero_levels", "black_zero_levels"),
    [
        pytest.param(_RAMP_16BIT, 65535 - _RAMP_16BIT, id="uint16-ramp"),
        pytest.param(
            np.zeros((48, 64), np.uint16),
            np.full((48, 64), 65535, np.uint16),
            id="uint16-flat-white",
        ),
        pytest.param(
            np.full((48, 64), 65535, np.uint16),
            np.zeros((48, 64), np.uint16),
            id="uint16-flat-black",
        ),
        pytest.param(
            _RAMP_16BIT.astype(np.float32),
            -_RAMP_16BIT.astype(np.float32),
            id="float32-ramp",
        ),
        pytest.param(
            _RAMP_16BIT.astype(np.complex64),
            -np.clip(_RAMP_16BIT, *np.percentile(_RAMP_16BIT, [2, 98])),
            id="complex64-ramp",
        ),
    ],
)
def test_miniswhite_tiff_reads_as_the_same_minisblack_tiff(
    *,
    tmp_path: Path,
    white_zero_levels: np.ndarray,
    black_zero_levels: np.ndarray,
) -> None:
    tifffile.imwrite(
        tmp_path / "white_zero.tif", white_zero_levels, photometric="miniswhite"
    )
    tifffile.imwrite(
        tmp_path / "black_zero.tif", black_zero_levels, photometric="minisblack"
    )

    read = {}
    for name in ("white_zero.tif", "black_zero.tif"):
        data = read_image_file(filename=str(tmp_path / name))
        with PIL.Image.open(io.BytesIO(data)) as image:
            read[name] = np.asarray(image)

    np.testing.assert_array_equal(read["white_zero.tif"], read["black_zero.tif"])


_CAPELLA_ANCHORAGE_SLC: Final = (
    Path(__file__).parents[1] / "data" / "radar" / "capella_anchorage_slc.tif"
)
_ANCHORAGE_SHIPS: Final = (
    (slice(15, 90), slice(20, 60)),
    (slice(30, 125), slice(140, 175)),
)
_ANCHORAGE_SEA: Final = (slice(140, 192), slice(0, 192))


def _read_displayed_pixels(*, path: Path) -> np.ndarray:
    data = read_image_file(filename=str(path))
    with PIL.Image.open(io.BytesIO(data)) as image:
        return np.asarray(image, dtype=np.float64)


@pytest.mark.network
def test_capella_anchorage_fixture_matches_its_source() -> None:
    np.testing.assert_array_equal(tifffile.imread(_CAPELLA_ANCHORAGE_SLC), fetch_crop())


def test_complex_radar_tiff_shows_ships_brighter_than_the_sea() -> None:
    pixels = _read_displayed_pixels(path=_CAPELLA_ANCHORAGE_SLC)

    sea = pixels[_ANCHORAGE_SEA].mean()
    for ship in _ANCHORAGE_SHIPS:
        assert pixels[ship].mean() >= 2 * sea


def test_complex_radar_tiff_shows_ships_well_above_black() -> None:
    pixels = _read_displayed_pixels(path=_CAPELLA_ANCHORAGE_SLC)

    for ship in _ANCHORAGE_SHIPS:
        assert pixels[ship].mean() >= 255 / 4


@pytest.mark.parametrize("fill", [np.inf, np.nan])
def test_complex_tiff_with_non_finite_rows_still_shows_its_other_samples(
    *, tmp_path: Path, fill: float
) -> None:
    levels = _RAMP_16BIT.astype(np.complex64)
    clean, damaged = tmp_path / "clean.tif", tmp_path / "damaged.tif"
    tifffile.imwrite(clean, levels[8:])
    levels[:8] = fill
    tifffile.imwrite(damaged, levels)

    np.testing.assert_array_equal(
        _read_displayed_pixels(path=damaged)[8:], _read_displayed_pixels(path=clean)
    )


def test_complex_tiff_shows_the_few_samples_that_differ_from_the_rest(
    *, tmp_path: Path
) -> None:
    levels = np.zeros((64, 64), np.complex64)
    target = (slice(10, 13), slice(10, 13))
    levels[target] = 5 + 5j
    path = tmp_path / "few_samples.tif"
    tifffile.imwrite(path, levels)

    pixels = _read_displayed_pixels(path=path)

    assert pixels[target].min() >= 200
    assert np.median(pixels) == 0


def test_complex_radar_tiff_padded_with_zeros_still_shows_its_ships(
    *, tmp_path: Path
) -> None:
    scene = tifffile.imread(_CAPELLA_ANCHORAGE_SLC)
    padded = np.zeros((1400, 1400), scene.dtype)
    window = (slice(100, 292), slice(100, 292))
    padded[window] = scene
    path = tmp_path / "padded.tif"
    tifffile.imwrite(path, padded)

    pixels = _read_displayed_pixels(path=path)[window]

    sea = pixels[_ANCHORAGE_SEA].mean()
    for ship in _ANCHORAGE_SHIPS:
        assert pixels[ship].mean() >= 2 * sea
        assert pixels[ship].mean() >= 255 / 4


def test_two_band_tiff_falls_back_to_first_band(*, tmp_path: Path) -> None:
    arr = np.random.rand(64, 64, 2).astype(np.float32)
    path = tmp_path / "twoband.tif"
    tifffile.imwrite(str(path), arr)

    data = read_image_file(filename=str(path))
    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.size == (64, 64)


def test_planar_separate_tiff_keeps_image_size_and_bands(*, tmp_path: Path) -> None:
    arr = np.zeros((3, 64, 200), dtype=np.float32)
    for band in range(3):
        arr[band, :, band * 64 : (band + 1) * 64] = 1  # band i lights block i
    path = tmp_path / "planar.tif"
    tifffile.imwrite(str(path), arr, photometric="rgb", planarconfig="separate")

    data = read_image_file(filename=str(path))
    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.size == (200, 64)
        rgb = image.convert("RGB")
        for band in range(3):
            pixel = rgb.getpixel((band * 64 + 32, 32))
            assert isinstance(pixel, tuple)
            assert pixel[band] > 200
            assert sum(pixel) - pixel[band] < 50


@pytest.mark.parametrize("max_decode_mb", [256, 2048])
def test_read_image_file_rejects_oversized_png_from_header(
    *, tmp_path: Path, max_decode_mb: int
) -> None:
    def make_chunk(chunk_type: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + chunk_type
            + data
            + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", 37296, 49319, 8, 2, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + make_chunk(b"IHDR", ihdr)
        + make_chunk(b"IDAT", b"")
        + make_chunk(b"IEND", b"")
    )
    path = tmp_path / "oversized.png"
    path.write_bytes(png_bytes)

    with pytest.raises(ImageTooLargeError) as exc_info:
        read_image_file(filename=str(path), max_decode_mb=max_decode_mb)

    assert exc_info.value.width == 37296
    assert exc_info.value.height == 49319
    assert exc_info.value.max_side == RASTER_MAX_SIDE
    assert "37296x49319" in str(exc_info.value)
    assert str(RASTER_MAX_SIDE) in str(exc_info.value)


def test_read_image_file_rejects_oversized_tiff_from_header(*, tmp_path: Path) -> None:
    # Little-endian TIFF header: 'II', 42, IFD offset 8
    header = b"II\x2a\x00\x08\x00\x00\x00"
    num_tags = struct.pack("<H", 2)
    # Tag 256: ImageWidth LONG=49319, Tag 257: ImageLength LONG=37296
    tag_width = struct.pack("<HHII", 256, 4, 1, 49319)
    tag_height = struct.pack("<HHII", 257, 4, 1, 37296)
    next_ifd = b"\x00\x00\x00\x00"
    tiff_bytes = header + num_tags + tag_width + tag_height + next_ifd

    path = tmp_path / "oversized.tif"
    path.write_bytes(tiff_bytes)

    with pytest.raises(ImageTooLargeError) as exc_info:
        read_image_file(filename=str(path), max_decode_mb=256)

    assert exc_info.value.width == 49319
    assert exc_info.value.height == 37296
    assert exc_info.value.max_side == RASTER_MAX_SIDE
    assert "49319x37296" in str(exc_info.value)


def test_read_image_file_rejects_oversized_planar_tiff_before_decoding(
    *, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "planar.tif"
    tifffile.imwrite(
        str(path),
        np.zeros((3, 64, 32768), dtype=np.float32),
        photometric="rgb",
        planarconfig="separate",
        compression="zlib",
    )
    monkeypatch.setattr(
        tifffile.TiffPageSeries, "asarray", lambda _self: pytest.fail("decoded pixels")
    )

    with pytest.raises(ImageTooLargeError) as exc_info:
        read_image_file(filename=str(path), max_decode_mb=1)

    assert exc_info.value.width == 32768
    assert exc_info.value.height == 64


def test_read_image_file_reads_wide_image_within_decode_limit(
    *, tmp_path: Path
) -> None:
    path = tmp_path / "wide.png"
    PIL.Image.new("L", (40000, 100)).save(path)

    data = read_image_file(filename=str(path), max_decode_mb=256)
    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.size == (40000, 100)


def test_read_image_file_raises_decode_limit_error_within_side_limit(
    *, tmp_path: Path
) -> None:
    path = tmp_path / "big.png"
    PIL.Image.new("RGB", (600, 600)).save(path)

    with pytest.raises(ImageDecodeLimitError) as exc_info:
        read_image_file(filename=str(path), max_decode_mb=1)

    assert exc_info.value.width == 600
    assert exc_info.value.height == 600
    assert exc_info.value.required_mb == 2


@pytest.mark.parametrize("max_decode_mb", [2, None])
def test_read_image_file_reads_image_within_or_without_decode_limit(
    *, tmp_path: Path, max_decode_mb: int | None
) -> None:
    path = tmp_path / "big.png"
    PIL.Image.new("RGB", (600, 600)).save(path)

    data = read_image_file(filename=str(path), max_decode_mb=max_decode_mb)

    with PIL.Image.open(io.BytesIO(data)) as image:
        assert image.size == (600, 600)


def test_read_image_file_raises_decode_limit_error_for_tiff_before_decoding(
    *, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "big.tif"
    tifffile.imwrite(str(path), np.zeros((600, 600), dtype=np.float32))
    monkeypatch.setattr(
        tifffile.TiffPageSeries, "asarray", lambda _self: pytest.fail("decoded pixels")
    )

    with pytest.raises(ImageDecodeLimitError):
        read_image_file(filename=str(path), max_decode_mb=1)


def test_read_image_file_raises_decode_limit_error_before_exif_rotation(
    *, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "rotated.jpg"
    exif = PIL.Image.Exif()
    exif[0x0112] = 6
    PIL.Image.new("RGB", (600, 600)).save(path, exif=exif)
    monkeypatch.setattr(
        PIL.Image.Image, "load", lambda _self: pytest.fail("decoded pixels")
    )

    with pytest.raises(ImageDecodeLimitError):
        read_image_file(filename=str(path), max_decode_mb=1)


def test_read_annotation_file_wraps_decode_limit_error_with_cause(
    *, tmp_path: Path
) -> None:
    PIL.Image.new("RGB", (600, 600)).save(tmp_path / "big.png")
    label_path = tmp_path / "big.json"
    label_path.write_text(
        json.dumps(
            {
                "version": "5.0.0",
                "flags": {},
                "shapes": [],
                "imagePath": "big.png",
                "imageData": None,
                "imageHeight": 600,
                "imageWidth": 600,
            }
        )
    )

    with pytest.raises(AnnotationFileReadError) as exc_info:
        read_annotation_file(filename=str(label_path), max_decode_mb=1)

    assert isinstance(exc_info.value.__cause__, ImageDecodeLimitError)
