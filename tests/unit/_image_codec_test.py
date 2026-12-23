from __future__ import annotations

import io
import struct
import zlib
from typing import Final

import numpy as np
import PIL.Image
import pytest

from labelme._core import _image_codec

from .utils.util import data_dir
from .utils.util import get_img_and_data


def test_img_b64_to_arr() -> None:
    img, _ = get_img_and_data()
    assert img.dtype == np.uint8
    assert img.shape == (240, 320, 3)


def test_img_arr_to_b64() -> None:
    img_file = data_dir / "annotated_with_data/apc2016_obj3.jpg"
    img_arr = np.asarray(PIL.Image.open(img_file))
    img_b64 = _image_codec.img_arr_to_b64(img_arr=img_arr)
    img_arr2 = _image_codec.img_b64_to_arr(img_b64=img_b64)
    np.testing.assert_allclose(img_arr, img_arr2)


def _make_jpeg_with_red_marker(*, orientation: int) -> PIL.Image.Image:
    # Round-trip through JPEG so apply_exif_orientation can read the EXIF
    # Orientation tag; pin quality so the red marker stays the brightest pixel.
    ORIENTATION_TAG: Final = 274  # EXIF Orientation tag (0x0112)
    arr = np.zeros((2, 3, 3), dtype=np.uint8)
    arr[0, 0] = [255, 0, 0]
    img = PIL.Image.fromarray(arr)
    exif = img.getexif()
    exif[ORIENTATION_TAG] = orientation
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes(), quality=95, subsampling=0)
    buf.seek(0)
    return PIL.Image.open(buf)


def _find_brightest_red_rowcol(*, image: PIL.Image.Image) -> tuple[int, int]:
    red = np.asarray(image)[:, :, 0]
    row, col = np.unravel_index(red.argmax(), red.shape)
    return int(row), int(col)


@pytest.mark.parametrize(
    ("orientation", "expected_size", "expected_rowcol"),
    [
        pytest.param(1, (3, 2), (0, 0), id="identity"),
        pytest.param(2, (3, 2), (0, 2), id="mirror-left-right"),
        pytest.param(3, (3, 2), (1, 2), id="rotate-180"),
        pytest.param(4, (3, 2), (1, 0), id="mirror-top-bottom"),
        pytest.param(5, (2, 3), (0, 0), id="transpose"),
        pytest.param(6, (2, 3), (0, 1), id="rotate-270"),
        pytest.param(7, (2, 3), (2, 1), id="transverse"),
        pytest.param(8, (2, 3), (2, 0), id="rotate-90"),
    ],
)
def test_apply_exif_orientation_transforms_marker(
    *,
    orientation: int,
    expected_size: tuple[int, int],
    expected_rowcol: tuple[int, int],
) -> None:
    out = _image_codec.apply_exif_orientation(
        image=_make_jpeg_with_red_marker(orientation=orientation)
    )
    assert out.size == expected_size
    assert _find_brightest_red_rowcol(image=out) == expected_rowcol


def test_apply_exif_orientation_passes_through_image_without_exif() -> None:
    arr = np.zeros((4, 4, 3), dtype=np.uint8)
    arr[0, 0] = [255, 0, 0]  # asymmetric marker so a wrongful transform is caught
    out = _image_codec.apply_exif_orientation(image=PIL.Image.fromarray(arr))
    np.testing.assert_array_equal(np.asarray(out), arr)


def test_apply_exif_orientation_passes_through_jpeg_without_exif() -> None:
    arr = np.zeros((4, 4, 3), dtype=np.uint8)
    buf = io.BytesIO()
    PIL.Image.fromarray(arr).save(buf, format="JPEG", quality=95, subsampling=0)
    buf.seek(0)
    jpeg = PIL.Image.open(buf)
    assert _image_codec.apply_exif_orientation(image=jpeg) is jpeg


def _make_png_chunk(*, chunk_type: bytes, data: bytes) -> bytes:
    checksum = zlib.crc32(chunk_type + data)
    return (
        struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", checksum)
    )


def _make_png(
    *,
    before_pixels: bytes = b"",
    pixels: bytes = zlib.compress((b"\x00" + bytes(9)) * 2),
    after_pixels: bytes = b"",
) -> bytes:
    header = struct.pack(">IIBBBBB", 3, 2, 8, 2, 0, 0, 0)
    return b"".join(
        (
            b"\x89PNG\r\n\x1a\n",
            _make_png_chunk(chunk_type=b"IHDR", data=header),
            before_pixels,
            _make_png_chunk(chunk_type=b"IDAT", data=pixels),
            after_pixels,
            _make_png_chunk(chunk_type=b"IEND", data=b""),
        )
    )


def _make_rotated_exif() -> bytes:
    exif = PIL.Image.Exif()
    exif[0x0112] = 6
    return exif.tobytes()


def _make_exif_chunk(*, storage: str) -> bytes:
    exif = _make_rotated_exif()
    raw_profile = f"\nexif\n{len(exif)}\n{exif.hex()}\n".encode()
    match storage:
        case "eXIf":
            return _make_png_chunk(
                chunk_type=b"eXIf", data=exif.removeprefix(b"Exif\x00\x00")
            )
        case "exif-text":
            return _make_png_chunk(chunk_type=b"tEXt", data=b"exif\x00" + exif)
        case "raw-profile-text":
            return _make_png_chunk(
                chunk_type=b"tEXt", data=b"Raw profile type exif\x00" + raw_profile
            )
        case "raw-profile-compressed-text":
            return _make_png_chunk(
                chunk_type=b"zTXt",
                data=b"Raw profile type exif\x00\x00" + zlib.compress(raw_profile),
            )
        case _:
            raise ValueError(storage)


@pytest.mark.parametrize("position", ["before_pixels", "after_pixels"])
@pytest.mark.parametrize(
    "storage",
    ["eXIf", "exif-text", "raw-profile-text", "raw-profile-compressed-text"],
)
def test_apply_exif_orientation_rotates_png(*, storage: str, position: str) -> None:
    png = _make_png(**{position: _make_exif_chunk(storage=storage)})
    out = _image_codec.apply_exif_orientation(image=PIL.Image.open(io.BytesIO(png)))
    assert out.size == (2, 3)


def test_apply_exif_orientation_does_not_decode_png_without_exif() -> None:
    png = PIL.Image.open(io.BytesIO(_make_png(pixels=b"undecodable")))
    assert _image_codec.apply_exif_orientation(image=png) is png


def test_apply_exif_orientation_reads_png_xmp_beside_empty_exif_text() -> None:
    xmp = b'XML:com.adobe.xmp\x00\x00\x00\x00\x00<x tiff:Orientation="6"/>'
    png = _make_png(
        before_pixels=_make_png_chunk(chunk_type=b"iTXt", data=xmp)
        + _make_png_chunk(chunk_type=b"tEXt", data=b"exif")
    )
    out = _image_codec.apply_exif_orientation(image=PIL.Image.open(io.BytesIO(png)))
    assert out.size == (2, 3)
