from __future__ import annotations

import os
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Final

from loguru import logger
from PySide6 import QtGui

from ._core._annotation_file import read_image_file
from ._utils import get_reader_decode_requirement

_Decoded = tuple[bytes, QtGui.QImage] | None

# An image larger than this decodes on demand instead, so the cached images
# stay within a few hundred MB.
# ponytail: fixed cap, derive it from free memory if large images need prefetch.
_MAX_CACHED_MB: Final = 128


def _decode(image_path: str, /) -> _Decoded:
    # A re-encoded image (EXIF rotation, TIFF, ...) would need decoding from
    # memory, through a Python-wrapped QBuffer whose virtual calls take the GIL
    # inside Qt's locks and can deadlock the GUI thread. Decode only files the
    # loader uses as-is, straight from disk, and skip other formats before
    # the loader converts them.
    if Path(image_path).suffix.lower() not in (".jpg", ".jpeg", ".png"):
        return None
    try:
        # The reader opens the file at the size check and decodes from that
        # handle, while the byte checks reopen the path. A file replaced or
        # rewritten in between changes its stat, so keep the pixels only if
        # the stat still matches after the decode.
        before = _stat_identity(path=image_path)
        # QImage.fromData decodes through this same reader, so a prefetched
        # image is pixel-identical; unlike fromData, read() releases the GIL.
        reader = QtGui.QImageReader(image_path)
        requirement = get_reader_decode_requirement(reader=reader)
        if requirement is None or requirement.required_mb > _MAX_CACHED_MB:
            return None
        # The loader rotates an EXIF-oriented image and re-encodes it, which
        # the byte check below would reject; skip that work up front.
        if (
            reader.transformation()
            != QtGui.QImageIOHandler.Transformation.TransformationNone
        ):
            return None
        image_data = read_image_file(filename=image_path)
        with open(image_path, "rb") as f:
            if f.read() != image_data:
                return None
        image = reader.read()
        if image.isNull() or _stat_identity(path=image_path) != before:
            return None
    except OSError as e:
        logger.debug("Skipped prefetching {!r}: {}", image_path, e)
        return None
    return image_data, image


def _stat_identity(*, path: str) -> tuple[int, int, int, int]:
    st = os.stat(path)
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


class ImagePrefetcher:
    """Decodes the images next to the current one off the GUI thread."""

    _executor: ThreadPoolExecutor
    _decoded: dict[str, Future[_Decoded]]
    _transformation_none: QtGui.QImageIOHandler.Transformation

    def __init__(self) -> None:
        # PySide6 lazily creates this enum type. Touch it on the GUI thread
        # before worker threads can call QImageReader.transformation(), which
        # avoids concurrent enum construction in Python 3.13.
        self._transformation_none = (
            QtGui.QImageIOHandler.Transformation.TransformationNone
        )
        self._executor = ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="image-prefetch"
        )
        self._decoded = {}

    def retain(
        self,
        *,
        current: tuple[str, bytes, QtGui.QImage] | None,
        neighbors: list[str],
    ) -> None:
        # Keeps exactly these images, so memory stays bounded however far the
        # user navigates; the current one stays decoded for stepping back.
        decoded: dict[str, Future[_Decoded]] = {}
        if (
            current is not None
            and current[2].sizeInBytes() <= _MAX_CACHED_MB * 1024 * 1024
        ):
            path, image_data, image = current
            decoded[path] = Future()
            decoded[path].set_result((image_data, image))
        for path in neighbors:
            if path not in decoded:
                decoded[path] = self._decoded.pop(path, None) or self._executor.submit(
                    _decode, path
                )
        for future in self._decoded.values():
            future.cancel()
        self._decoded = decoded

    def take(self, *, image_path: str, image_data: bytes) -> QtGui.QImage | None:
        future = self._decoded.get(image_path)
        if future is None:
            return None
        # A decode still queued, behind ones for images the user already left,
        # would start late; decoding in the foreground is sooner.
        if future.cancel():
            return None
        # Waiting on a running decode beats starting a second one.
        decoded = future.result()
        # The file may have changed since it was prefetched.
        if decoded is None or decoded[0] != image_data:
            return None
        return decoded[1]

    def shutdown(self) -> None:
        self._decoded = {}
        # An in-flight decode must not outlive the QApplication.
        self._executor.shutdown(wait=True, cancel_futures=True)
