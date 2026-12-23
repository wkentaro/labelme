from __future__ import annotations

import base64
import json
import shutil
import struct
import zlib
from collections.abc import Callable
from collections.abc import Iterator
from pathlib import Path
from typing import Literal
from typing import NamedTuple

import numpy as np
import PIL.Image
import pytest
import tifffile
from PySide6 import QtCore
from PySide6 import QtGui
from PySide6 import QtWidgets
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._core import _document
from labelme._core._annotation_file import read_annotation_file

from ..conftest import assert_annotation_file_sanity
from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import has_unsaved_changes
from .conftest import nudge_shape_right
from .conftest import open_document
from .conftest import relabel_first_shape
from .conftest import show_window_and_wait_for_imagedata


def test_MainWindow_open_img(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
) -> None:
    image_file: str = str(data_path / "raw/2011_000003.jpg")
    win = main_win(file_or_dir=image_file)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_MainWindow_open_json(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
) -> None:
    json_files: list[str] = [
        str(data_path / "annotated_with_data/apc2016_obj3.json"),
        str(data_path / "annotated/2011_000003.json"),
    ]
    json_file: str
    for json_file in json_files:
        assert_annotation_file_sanity(json_file)

        win = main_win(file_or_dir=json_file)
        show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
        assert "[" not in win.windowTitle()

        close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize("scenario", ["raw", "annotated", "annotated_nested"])
def test_MainWindow_open_dir(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    scenario: Literal["raw", "annotated", "annotated_nested"],
    data_path: Path,
    pause: bool,
) -> None:
    directory: str
    output_dir: str | None
    if scenario == "annotated_nested":
        directory = str(data_path / "annotated_nested" / "images")
        output_dir = str(data_path / "annotated_nested" / "annotations")
    else:
        directory = str(data_path / scenario)
        output_dir = None

    win = main_win(file_or_dir=directory, output_dir=output_dir)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    first_image_name: str = "2011_000003.jpg"
    second_image_name: str = "2011_000006.jpg"

    assert Path(open_document(win).image_path).name == first_image_name
    assert "[1/3]" in win.windowTitle()

    annotation_before = _document.annotation(document=open_document(win))
    win._load_from_file_or_dir(file_or_dir=directory)
    qtbot.waitUntil(
        lambda: _document.annotation(document=open_document(win))
        is not annotation_before
    )
    assert win._docks.file_list.currentRow() == 0

    win._open_prev_image()
    assert Path(open_document(win).image_path).name == first_image_name

    win._open_next_image()
    assert Path(open_document(win).image_path).name == second_image_name
    win._open_prev_image()
    assert Path(open_document(win).image_path).name == first_image_name

    win._open_next_image()
    qtbot.waitUntil(
        lambda: Path(open_document(win).image_path).name == second_image_name
    )
    win._load_from_file_or_dir(file_or_dir=directory)
    qtbot.waitUntil(
        lambda: Path(open_document(win).image_path).name == first_image_name
    )
    assert win._docks.file_list.currentRow() == 0

    assert win._docks.file_list.count() == 3
    expected_check_state = (
        Qt.CheckState.Checked
        if scenario.startswith("annotated")
        else Qt.CheckState.Unchecked
    )
    for index in range(win._docks.file_list.count()):
        item: QtWidgets.QListWidgetItem | None = win._docks.file_list.item(index)
        assert item
        assert item.checkState() == expected_check_state

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_reopening_directory_preserves_session_when_first_image_fails(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    create_annotated_session_image: Path,
    critical_messages: list[str],
    pause: bool,
) -> None:
    current_image = create_annotated_session_image
    win = main_win(file_or_dir=current_image.parent)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    annotation_before = _document.annotation(document=open_document(win))
    current_item_before = win._docks.file_list.currentItem()
    assert current_item_before is not None
    current_path_before = current_item_before.data(Qt.ItemDataRole.UserRole)

    current_image.write_bytes(b"not an image")
    win._load_from_file_or_dir(file_or_dir=str(current_image.parent))

    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    assert _document.annotation(document=open_document(win)) is annotation_before
    current_item = win._docks.file_list.currentItem()
    assert current_item is not None
    assert current_item.data(Qt.ItemDataRole.UserRole) == current_path_before
    assert win._docks.file_list.currentRow() == 0

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize(
    ("action", "expected_loaded"),
    [("Open Anyway", True), ("Enter", False)],
)
def test_MainWindow_prompts_when_image_exceeds_decode_limit(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    tmp_path: Path,
    critical_messages: list[str],
    set_allocation_limit: Callable[[int], None],
    pause: bool,
    action: Literal["Open Anyway", "Enter"],
    expected_loaded: bool,
) -> None:
    image_path = tmp_path / "too_large.png"
    image = QtGui.QImage(800, 600, QtGui.QImage.Format.Format_RGB32)
    image.fill(0)
    assert image.save(str(image_path))

    set_allocation_limit(1)
    annotation_before = _document.annotation(document=open_document(raw_win))
    image_path_before = open_document(raw_win).image_path
    prompts: list[tuple[str, list[str], str | None]] = []

    def respond_to_prompt() -> None:
        dialog = QtWidgets.QApplication.activeModalWidget()
        assert isinstance(dialog, QtWidgets.QMessageBox)
        buttons = dialog.buttons()
        informative_text = dialog.informativeText()
        assert "800x600" in informative_text
        assert "2 MB" in informative_text
        assert "1 MB" in informative_text
        default_button = dialog.defaultButton()
        prompts.append(
            (
                dialog.text(),
                [button.text() for button in buttons],
                default_button.text() if default_button is not None else None,
            )
        )
        if action == "Enter":
            qtbot.keyClick(dialog, Qt.Key.Key_Return)
        else:
            next(button for button in buttons if button.text() == action).click()

    QtCore.QTimer.singleShot(0, respond_to_prompt)

    loaded = raw_win._load_file(image_or_label_path=str(image_path))

    assert loaded is expected_loaded
    assert critical_messages == []
    assert prompts == [
        (
            "Large image requires more memory",
            ["Open Anyway", "Cancel"],
            "Cancel",
        )
    ]
    assert QtGui.QImageReader.allocationLimit() == 1
    if expected_loaded:
        assert open_document(raw_win).image_path == str(image_path)
    else:
        assert (
            _document.annotation(document=open_document(raw_win)) is annotation_before
        )
        assert open_document(raw_win).image_path == image_path_before

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


@pytest.mark.parametrize("open_via", ["image", "label"])
def test_MainWindow_rejects_oversized_image_from_header_instantly(
    *,
    open_via: Literal["image", "label"],
    raw_win: MainWindow,
    qtbot: QtBot,
    tmp_path: Path,
    critical_messages: list[str],
    pause: bool,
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
    image_path = tmp_path / "oversized.png"
    image_path.write_bytes(png_bytes)
    open_path = image_path
    if open_via == "label":
        open_path = tmp_path / "oversized.json"
        open_path.write_text(
            json.dumps({"imagePath": image_path.name, "imageData": None, "shapes": []})
        )

    annotation_before = _document.annotation(document=open_document(raw_win))
    image_path_before = open_document(raw_win).image_path

    loaded = raw_win._load_file(image_or_label_path=str(open_path))

    assert loaded is False
    assert len(critical_messages) == 1
    assert "37296x49319" in critical_messages[0]
    assert "32767" in critical_messages[0]
    assert "gdal_retile.py" in critical_messages[0]
    assert _document.annotation(document=open_document(raw_win)) is annotation_before
    assert open_document(raw_win).image_path == image_path_before

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


@pytest.mark.parametrize(
    ("first_compressed_byte", "later_chunk_type", "reason"),
    [
        (b"\x79", b"IDAT", "broken data stream when reading image file"),
        (b"\x78", b"ID?T", "broken PNG file (chunk b'ID?T')"),
    ],
    ids=["corrupt_data", "corrupt_chunk_type"],
)
def test_MainWindow_says_why_a_damaged_png_does_not_open(
    *,
    raw_win: MainWindow,
    tmp_path: Path,
    critical_messages: list[str],
    first_compressed_byte: bytes,
    later_chunk_type: bytes,
    reason: str,
) -> None:
    def make_chunk(chunk_type: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + chunk_type
            + data
            + struct.pack(">I", zlib.crc32(chunk_type + data))
        )

    compressed = zlib.compress(bytes(8 * (1 + 8)), level=0)
    path = tmp_path / "damaged.png"
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + make_chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 0, 0, 0, 0))
        + make_chunk(b"IDAT", first_compressed_byte + compressed[1:40])
        + make_chunk(later_chunk_type, compressed[40:])
        + make_chunk(b"IEND", b"")
    )

    loaded = raw_win._load_file(image_or_label_path=str(path))

    assert loaded is False
    assert len(critical_messages) == 1
    assert critical_messages[0].endswith(f"\n\n{reason}")


@pytest.mark.parametrize("open_via", ["image", "label"])
def test_MainWindow_opens_wide_image_within_decode_limit(
    *,
    open_via: Literal["image", "label"],
    raw_win: MainWindow,
    qtbot: QtBot,
    tmp_path: Path,
    critical_messages: list[str],
    pause: bool,
) -> None:
    image_path = tmp_path / "wide.png"
    image = QtGui.QImage(40000, 100, QtGui.QImage.Format.Format_Grayscale8)
    image.fill(0)
    assert image.save(str(image_path))
    open_path = image_path
    if open_via == "label":
        open_path = tmp_path / "wide.json"
        open_path.write_text(
            json.dumps({"imagePath": image_path.name, "imageData": None, "shapes": []})
        )

    loaded = raw_win._load_file(image_or_label_path=str(open_path))

    assert loaded is True
    assert critical_messages == []
    assert raw_win._canvas_widgets.canvas.pixmap.width() == 40000

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


@pytest.mark.parametrize(
    ("invalid_shape", "error_field"),
    [
        (
            {
                "label": "unknown",
                "points": [[0.0, 0.0]],
                "shape_type": "triangle",
            },
            "shape_type",
        ),
        (
            {
                "label": "rectangle",
                "points": [[0.0, 0.0]],
                "shape_type": "rectangle",
            },
            "points",
        ),
        (
            {
                "label": "mask",
                "points": [[0.0, 0.0], [1.0, 1.0]],
                "shape_type": "mask",
            },
            "mask",
        ),
    ],
    ids=["unknown-shape-type", "invalid-point-count", "missing-mask"],
)
def test_MainWindow_rejects_malformed_shapes_before_installing_any(
    *,
    raw_win: MainWindow,
    critical_messages: list[str],
    data_path: Path,
    tmp_path: Path,
    invalid_shape: dict[str, object],
    error_field: str,
) -> None:
    image_path = data_path / "raw/2011_000003.jpg"
    label_path = tmp_path / "malformed.json"
    label_path.write_text(
        json.dumps(
            {
                "version": "7.0.0",
                "flags": {},
                "shapes": [
                    {
                        "label": "valid",
                        "points": [[0.0, 0.0]],
                        "shape_type": "point",
                    },
                    invalid_shape,
                ],
                "imagePath": image_path.name,
                "imageData": base64.b64encode(image_path.read_bytes()).decode(),
            }
        )
    )
    raw_win._load_file(image_or_label_path=str(label_path))

    assert len(critical_messages) == 1
    assert str(label_path) in critical_messages[0]
    assert "shapes[1]" in critical_messages[0]
    assert error_field in critical_messages[0]
    assert raw_win._canvas_widgets.canvas.shapes == []
    assert len(raw_win._docks.label_list) == 0


@pytest.fixture
def create_annotated_session_image(*, data_path: Path, tmp_path: Path) -> Path:
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    image_path = session_dir / "01-current.jpg"
    shutil.copyfile(
        src=data_path / "annotated/2011_000003.jpg",
        dst=image_path,
    )
    annotation_data = json.loads((data_path / "annotated/2011_000003.json").read_text())
    annotation_data["imagePath"] = image_path.name
    image_path.with_suffix(".json").write_text(json.dumps(annotation_data))
    return image_path


@pytest.fixture
def choose_candidate_output_dir(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Path:
    candidate_dir = tmp_path / "candidate"
    candidate_dir.mkdir()
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getExistingDirectory",
        lambda *_args, **_kwargs: str(candidate_dir),
    )
    return candidate_dir


@pytest.mark.parametrize(
    ("failure", "navigation"),
    [
        ("missing_image", "next"),
        ("unreadable_image", "next"),
        ("unreadable_tiff", "open_file"),
        ("corrupt_annotation", "next"),
        ("corrupt_annotation", "open_file"),
        ("semantically_invalid_annotation", "next"),
    ],
)
def test_failed_navigation_preserves_current_session(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    create_annotated_session_image: Path,
    critical_messages: list[str],
    pause: bool,
    failure: str,
    navigation: str,
) -> None:
    source_image = data_path / "annotated/2011_000003.jpg"
    current_image = create_annotated_session_image
    session_dir = current_image.parent
    current_annotation = session_dir / "01-current.json"
    next_suffix = ".tiff" if failure == "unreadable_tiff" else ".jpg"
    next_image = session_dir / f"02-next{next_suffix}"
    next_annotation = session_dir / "02-next.json"

    current_annotation_data = json.loads(current_annotation.read_text())

    if failure == "unreadable_tiff":
        next_image.write_bytes(b"II*\x00")
    elif failure == "unreadable_image":
        next_image.write_bytes(b"not an image")
    else:
        shutil.copyfile(src=source_image, dst=next_image)
    if failure == "corrupt_annotation":
        next_annotation.write_text("{")
    elif failure == "semantically_invalid_annotation":
        invalid_annotation_data = dict(current_annotation_data)
        invalid_annotation_data["imagePath"] = next_image.name
        invalid_annotation_data["shapes"] = [
            dict(current_annotation_data["shapes"][0], shape_type="unsupported")
        ]
        next_annotation.write_text(json.dumps(invalid_annotation_data))

    win = main_win(file_or_dir=session_dir)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    if failure == "missing_image":
        next_image.unlink()

    canvas = win._canvas_widgets.canvas
    annotation_before = _document.annotation(document=open_document(win))
    image_cache_key_before = win._image.cacheKey()
    pixmap_cache_key_before = canvas.pixmap.cacheKey()
    shapes_before = canvas.shapes[:]
    row_before = win._docks.file_list.currentRow()

    if navigation == "open_file":
        win._load_from_file_or_dir(file_or_dir=str(next_image))
    else:
        win._open_next_image()

    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    assert open_document(win).image_path == str(current_image)
    assert open_document(win).annotation_file_path == str(current_annotation)
    assert _document.annotation(document=open_document(win)) is annotation_before
    assert win._image.cacheKey() == image_cache_key_before
    assert canvas.pixmap.cacheKey() == pixmap_cache_key_before
    assert len(canvas.shapes) == len(shapes_before)
    assert all(
        actual is expected for actual, expected in zip(canvas.shapes, shapes_before)
    )
    assert canvas.isEnabled()
    assert win._docks.file_list.currentRow() == row_before
    current_item = win._docks.file_list.currentItem()
    assert current_item is not None
    assert current_item.data(Qt.ItemDataRole.UserRole) == str(current_image)

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_failed_navigation_restores_selected_source_item(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    create_annotated_session_image: Path,
    critical_messages: list[str],
    pause: bool,
) -> None:
    current_image = create_annotated_session_image
    current_annotation = current_image.with_suffix(".json")
    annotation_data = json.loads(current_annotation.read_text())
    annotation_data["imagePath"] = current_image.name.upper()
    annotation_data["imageData"] = base64.b64encode(current_image.read_bytes()).decode()
    current_annotation.write_text(json.dumps(annotation_data))
    next_image = current_image.parent / "02-next.jpg"
    next_image.write_bytes(b"not an image")

    win = main_win(file_or_dir=current_image.parent)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    assert open_document(win).image_path != str(current_image)

    win._open_next_image()

    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    current_item = win._docks.file_list.currentItem()
    assert current_item is not None
    assert current_item.data(Qt.ItemDataRole.UserRole) == str(current_image)
    assert win._docks.file_list.currentRow() == 0
    assert "[1/2]" in win.windowTitle()

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize("use_output_dir", [False, True])
def test_auto_save_uses_source_image_when_embedded_path_differs(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    create_annotated_session_image: Path,
    tmp_path: Path,
    critical_messages: list[str],
    use_output_dir: bool,
) -> None:
    image_path = create_annotated_session_image
    output_dir = tmp_path / "output" if use_output_dir else image_path.parent
    output_dir.mkdir(exist_ok=True)
    label_path = output_dir / image_path.with_suffix(".json").name
    annotation_data = json.loads(image_path.with_suffix(".json").read_text())
    annotation_data["imagePath"] = "embedded-source.jpg"
    annotation_data["imageData"] = base64.b64encode(image_path.read_bytes()).decode()
    label_path.write_text(json.dumps(annotation_data))
    win = main_win(
        file_or_dir=image_path.parent,
        config_overrides={"auto_save": True},
        output_dir=output_dir if use_output_dir else None,
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    item = win._docks.file_list.currentItem()
    assert item is not None
    item.setCheckState(Qt.CheckState.Unchecked)
    relabel_first_shape(win, label="updated")
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)

    assert json.loads(label_path.read_text())["shapes"][0]["label"] == "updated"
    assert not (output_dir / "embedded-source.json").exists()
    assert item.checkState() == Qt.CheckState.Checked
    assert win.current_annotation_file_path() == str(label_path)
    assert read_annotation_file(filename=str(label_path)).image_data
    assert win._load_file(image_or_label_path=str(image_path))
    assert critical_messages == []


def test_direct_image_open_preserves_source_selection(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    create_annotated_session_image: Path,
    pause: bool,
) -> None:
    current_image = create_annotated_session_image
    direct_image = current_image.parent / "02-direct.jpg"
    shutil.copyfile(src=current_image, dst=direct_image)
    direct_annotation = direct_image.with_suffix(".json")
    annotation_data = json.loads(current_image.with_suffix(".json").read_text())
    annotation_data["imagePath"] = direct_image.name.upper()
    annotation_data["imageData"] = base64.b64encode(direct_image.read_bytes()).decode()
    direct_annotation.write_text(json.dumps(annotation_data))

    win = main_win(file_or_dir=current_image.parent)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    win._load_from_file_or_dir(file_or_dir=str(direct_image))

    current_item = win._docks.file_list.currentItem()
    assert current_item is not None
    assert current_item.data(Qt.ItemDataRole.UserRole) == str(direct_image)
    assert win._docks.file_list.currentRow() == 1
    assert "[2/2]" in win.windowTitle()
    assert open_document(win).image_path != str(direct_image)

    win._docks.file_search.setText(r"02-direct\.jpg$")
    current_item = win._docks.file_list.currentItem()
    assert current_item is not None
    assert current_item.data(Qt.ItemDataRole.UserRole) == str(direct_image)
    assert "[1/1]" in win.windowTitle()

    win._docks.file_search.clear()
    assert win._docks.file_list.currentRow() == 1
    assert "[2/2]" in win.windowTitle()

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_failed_navigation_restores_filtered_out_selection(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    create_annotated_session_image: Path,
    critical_messages: list[str],
    pause: bool,
) -> None:
    current_image = create_annotated_session_image
    next_image = current_image.parent / "02-next.jpg"
    shutil.copyfile(src=current_image, dst=next_image)

    win = main_win(file_or_dir=current_image.parent)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    next_image.unlink()
    win._docks.file_search.setText(r"02-next\.jpg$")
    assert win._docks.file_list.currentItem() is None

    win._docks.file_list.setCurrentRow(0)

    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    assert open_document(win).image_path == str(current_image)
    assert win._docks.file_list.currentItem() is None
    assert win._docks.file_list.currentRow() == -1

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize("hide_active_image", [False, True])
def test_prompt_output_dir_rejects_corrupt_annotation(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    create_annotated_session_image: Path,
    choose_candidate_output_dir: Path,
    critical_messages: list[str],
    pause: bool,
    hide_active_image: bool,
) -> None:
    current_image = create_annotated_session_image
    candidate_dir = choose_candidate_output_dir
    candidate_annotation = candidate_dir / current_image.with_suffix(".json").name
    candidate_annotation.write_text("{")
    win = main_win(file_or_dir=current_image.parent)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    if hide_active_image:
        win._docks.file_search.setText(r"does-not-match$")

    annotation_before = _document.annotation(document=open_document(win))
    pixmap_cache_key_before = win._canvas_widgets.canvas.pixmap.cacheKey()
    title_before = win.windowTitle()
    current_item_before = win._docks.file_list.currentItem()
    win.prompt_output_dir()

    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    assert win._opened_folder.output_dir is None
    assert _document.annotation(document=open_document(win)) is annotation_before
    assert win._canvas_widgets.canvas.pixmap.cacheKey() == pixmap_cache_key_before
    assert open_document(win).annotation_file_path == str(
        current_image.with_suffix(".json")
    )
    assert win._docks.file_list.currentItem() is current_item_before
    assert win.windowTitle() == title_before
    assert candidate_annotation.read_text() == "{"

    nudge_shape_right(qtbot=qtbot, win=win)
    assert candidate_annotation.read_text() == "{"

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_prompt_output_dir_loads_candidate_before_committing(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    create_annotated_session_image: Path,
    choose_candidate_output_dir: Path,
    pause: bool,
) -> None:
    current_image = create_annotated_session_image
    current_annotation = current_image.with_suffix(".json")
    candidate_dir = choose_candidate_output_dir
    candidate_annotation = candidate_dir / current_annotation.name
    annotation_data = json.loads(current_annotation.read_text())
    annotation_data["imageData"] = base64.b64encode(current_image.read_bytes()).decode()
    annotation_data["candidateMarker"] = True
    candidate_annotation.write_text(json.dumps(annotation_data))

    win = main_win(file_or_dir=current_image.parent)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    current_annotation.unlink()
    win._refresh_file_list()
    current_item = win._docks.file_list.currentItem()
    assert current_item is not None
    assert current_item.checkState() == Qt.CheckState.Unchecked
    win.prompt_output_dir()

    assert win._opened_folder.output_dir == candidate_dir
    assert open_document(win).annotation_file_path == str(candidate_annotation)
    assert (
        _document.annotation(document=open_document(win)).other_data["candidateMarker"]
        is True
    )
    current_item = win._docks.file_list.currentItem()
    assert current_item is not None
    assert current_item.checkState() == Qt.CheckState.Checked

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_failed_load_of_dropped_image_preserves_current_session(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    create_annotated_session_image: Path,
    critical_messages: list[str],
    pause: bool,
) -> None:
    current_image = create_annotated_session_image
    session_dir = current_image.parent
    existing_image = session_dir / "02-existing.jpg"
    shutil.copyfile(
        src=data_path / "raw/2011_000006.jpg",
        dst=existing_image,
    )

    win = main_win(file_or_dir=session_dir)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    annotation_before = _document.annotation(document=open_document(win))

    win.import_dropped_image_files(image_files=[str(existing_image)])
    assert open_document(win).image_path == str(current_image)

    corrupt_image = tmp_path / "dropped.jpg"
    corrupt_image.write_bytes(b"not an image")
    win.import_dropped_image_files(image_files=[str(corrupt_image)])

    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    assert open_document(win).image_path == str(current_image)
    assert _document.annotation(document=open_document(win)) is annotation_before
    assert win._canvas_widgets.canvas.isEnabled()
    assert win._docks.file_list.currentRow() == 0
    assert str(corrupt_image) in critical_messages[0]

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_dropping_an_image_twice_lists_it_once(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
) -> None:
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    opened_image = session_dir / "01-opened.jpg"
    shutil.copyfile(src=data_path / "raw/2011_000003.jpg", dst=opened_image)
    dropped_image = tmp_path / "dropped.jpg"
    shutil.copyfile(src=data_path / "raw/2011_000006.jpg", dst=dropped_image)
    win = main_win(file_or_dir=session_dir)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    win.import_dropped_image_files(image_files=[str(dropped_image)] * 2)

    assert win.image_list == [str(opened_image), str(dropped_image)]
    assert win._docks.file_list.count() == 2  # noqa: PLR2004

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_open_dir_with_failing_first_image_keeps_other_images_reachable(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    create_annotated_session_image: Path,
    critical_messages: list[str],
    pause: bool,
) -> None:
    current_image = create_annotated_session_image
    session_dir = current_image.parent

    other_dir = tmp_path / "other"
    other_dir.mkdir()
    corrupt_image = other_dir / "01-corrupt.jpg"
    corrupt_image.write_bytes(b"not an image")
    valid_image = other_dir / "02-valid.jpg"
    shutil.copyfile(src=data_path / "raw/2011_000003.jpg", dst=valid_image)

    win = main_win(file_or_dir=session_dir)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    annotation_before = _document.annotation(document=open_document(win))

    win._load_from_file_or_dir(file_or_dir=str(other_dir))

    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    # The directory swap itself succeeds; the previous session stays alive
    # until a load succeeds, and the remaining images stay reachable.
    assert win.image_list == [str(corrupt_image), str(valid_image)]
    assert _document.annotation(document=open_document(win)) is annotation_before
    assert win._docks.file_list.currentItem() is None

    win._docks.file_list.setCurrentRow(1)
    qtbot.waitUntil(lambda: open_document(win).image_path == str(valid_image))

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize("configured", [None, [], ["new", "shared", "new"]])
def test_image_flags_survive_save_and_navigation(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    create_annotated_session_image: Path,
    configured: list[str] | None,
) -> None:
    image_path = create_annotated_session_image
    label_path = image_path.with_suffix(".json")
    data = json.loads(label_path.read_text())
    data["flags"] = {"file_only": True, "shared": True, "unchecked": False}
    label_path.write_text(json.dumps(data))
    next_image = image_path.with_name("02-next.jpg")
    shutil.copyfile(src=image_path, dst=next_image)
    win = main_win(
        file_or_dir=image_path.parent,
        config_overrides={"flags": configured, "auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    expected = (
        [("new", False), ("shared", True), ("file_only", True), ("unchecked", False)]
        if configured
        else [("file_only", True), ("shared", True), ("unchecked", False)]
    )
    assert list(win._read_flag_dock_states().items()) == expected
    assert not has_unsaved_changes(win)

    item = win._docks.flag_list.item(0)
    assert item is not None
    item.setCheckState(Qt.CheckState.Checked if configured else Qt.CheckState.Unchecked)
    expected[0] = (expected[0][0], bool(configured))
    assert has_unsaved_changes(win)
    win._save_annotation_file(save_as=False)
    assert list(json.loads(label_path.read_text())["flags"].items()) == expected
    assert not has_unsaved_changes(win)

    win._open_next_image()
    assert open_document(win).image_path == str(next_image)
    assert list(win._read_flag_dock_states().items()) == (
        [("new", False), ("shared", False)] if configured else []
    )
    assert not has_unsaved_changes(win)
    win._open_prev_image()
    assert list(win._read_flag_dock_states().items()) == expected
    assert not has_unsaved_changes(win)


def test_opening_one_image_prefetches_its_folder_neighbors(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
) -> None:
    source_image = data_path / "annotated/2011_000003.jpg"
    paths = [tmp_path / f"{i}.jpg" for i in range(3)]
    for path in paths:
        shutil.copyfile(src=source_image, dst=path)

    win = main_win(file_or_dir=paths[1])
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    # The Image List fills only after the image loads; its neighbors are
    # still scheduled.
    assert set(win._image_prefetcher._decoded) == {str(path) for path in paths}

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_image_opens_with_annotation_recording_a_stale_image_path(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
) -> None:
    image = tmp_path / "moved.jpg"
    shutil.copy(data_path / "raw" / "2011_000003.jpg", image)
    annotation = tmp_path / "moved.json"
    annotation_data = json.loads(
        (data_path / "annotated" / "2011_000003.json").read_text(encoding="utf-8")
    )
    annotation_data["imageData"] = None
    annotation_data["imagePath"] = "../old/moved.jpg"
    annotation.write_text(json.dumps(annotation_data), encoding="utf-8")
    original_bytes = annotation.read_bytes()

    win = main_win(file_or_dir=str(image))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    assert open_document(win).annotation_file_path == str(annotation)
    assert len(win._canvas_widgets.canvas.shapes) == len(annotation_data["shapes"])
    assert not has_unsaved_changes(win)
    assert annotation.read_bytes() == original_bytes

    win._save_annotation_file(save_as=False)
    qtbot.waitUntil(lambda: annotation.read_bytes() != original_bytes, timeout=5_000)
    assert json.loads(annotation.read_text(encoding="utf-8"))["imagePath"] == (
        "moved.jpg"
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_MainWindow_applies_image_decode_limit_from_config(
    *,
    main_win: MainWinFactory,
    set_allocation_limit: Callable[[int], None],  # noqa: ARG001 -- restores the limit
) -> None:
    main_win(config_overrides={"image_decode_limit_mb": 300})
    assert QtGui.QImageReader.allocationLimit() == 300


class _PromptAnswerer(NamedTuple):
    start: Callable[..., list[str]]
    stop: Callable[[], None]


@pytest.fixture
def prompt_answerer() -> Iterator[_PromptAnswerer]:
    timers: list[QtCore.QTimer] = []

    def stop() -> None:
        # A stopped timer never fires again, so a late poll cannot answer the
        # next test's dialog.
        for timer in timers:
            timer.stop()
            timer.deleteLater()
        timers.clear()

    def start(*, answer: Literal["Open Anyway", "Cancel"]) -> list[str]:
        stop()
        prompts: list[str] = []

        def respond() -> None:
            dialog = QtWidgets.QApplication.activeModalWidget()
            if isinstance(dialog, QtWidgets.QMessageBox):
                prompts.append(dialog.text())
                next(b for b in dialog.buttons() if b.text() == answer).click()

        # Polling also answers a second prompt for the same open, so it shows
        # up in the list instead of hanging the test.
        timer = QtCore.QTimer()
        timer.setInterval(20)
        timer.timeout.connect(respond)
        timer.start()
        timers.append(timer)
        return prompts

    yield _PromptAnswerer(start=start, stop=stop)
    stop()


def test_MainWindow_cancel_on_large_tiff_prompts_before_decoding(
    *,
    raw_win: MainWindow,
    prompt_answerer: _PromptAnswerer,
    tmp_path: Path,
    critical_messages: list[str],
    set_allocation_limit: Callable[[int], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "big.tif"
    tifffile.imwrite(str(path), np.zeros((600, 600), dtype=np.float32))
    set_allocation_limit(1)
    annotation_before = _document.annotation(document=open_document(raw_win))
    monkeypatch.setattr(
        tifffile.TiffPageSeries, "asarray", lambda _self: pytest.fail("decoded pixels")
    )
    prompts = prompt_answerer.start(answer="Cancel")

    loaded = raw_win._load_file(image_or_label_path=str(path))
    prompt_answerer.stop()

    assert critical_messages == []
    assert prompts == ["Large image requires more memory"]
    assert loaded is False
    assert _document.annotation(document=open_document(raw_win)) is annotation_before


def test_MainWindow_open_anyway_on_large_tiff_prompts_once(
    *,
    raw_win: MainWindow,
    prompt_answerer: _PromptAnswerer,
    tmp_path: Path,
    critical_messages: list[str],
    set_allocation_limit: Callable[[int], None],
) -> None:
    path = tmp_path / "big.tif"
    tifffile.imwrite(str(path), np.zeros((600, 600), dtype=np.uint8))
    set_allocation_limit(1)
    prompts = prompt_answerer.start(answer="Open Anyway")

    loaded = raw_win._load_file(image_or_label_path=str(path))
    prompt_answerer.stop()

    assert critical_messages == []
    assert prompts == ["Large image requires more memory"]
    assert loaded is True
    assert QtGui.QImageReader.allocationLimit() == 1


@pytest.mark.parametrize(
    ("image_format", "intact", "damaged"),
    [("JPEG", b"\xff\xdb", b"\xff\xfe"), ("PNG", b"IDAT\x78", b"IDAT\x00")],
)
def test_MainWindow_open_anyway_on_damaged_image_does_not_blame_its_size(
    *,
    raw_win: MainWindow,
    prompt_answerer: _PromptAnswerer,
    tmp_path: Path,
    critical_messages: list[str],
    set_allocation_limit: Callable[[int], None],
    image_format: str,
    intact: bytes,
    damaged: bytes,
) -> None:
    path = tmp_path / f"damaged.{image_format.lower()}"
    PIL.Image.new("RGB", (600, 600)).save(path, format=image_format)
    data = path.read_bytes()
    assert intact in data
    path.write_bytes(data.replace(intact, damaged))
    set_allocation_limit(1)
    prompts = prompt_answerer.start(answer="Open Anyway")

    loaded = raw_win._load_file(image_or_label_path=str(path))
    prompt_answerer.stop()

    assert loaded is False
    assert prompts == ["Large image requires more memory"]
    assert len(critical_messages) == 1
    assert "too large" not in critical_messages[0]


def test_MainWindow_does_not_decode_embedded_image_of_unknown_size(
    *,
    raw_win: MainWindow,
    tmp_path: Path,
    critical_messages: list[str],
    set_allocation_limit: Callable[[int], None],
) -> None:
    image_path = tmp_path / "truncated.pcx"
    PIL.Image.new("RGB", (600, 600)).save(image_path)
    truncated = image_path.read_bytes()[:-1000]
    label_path = tmp_path / "embedded.json"
    label_path.write_text(
        json.dumps(
            {
                "imagePath": image_path.name,
                "imageData": base64.b64encode(truncated).decode(),
                "shapes": [],
            }
        )
    )
    set_allocation_limit(1)

    loaded = raw_win._load_file(image_or_label_path=str(label_path))

    assert loaded is False
    assert len(critical_messages) == 1
    assert "Allowed formats" in critical_messages[0]
    assert "truncated" not in critical_messages[0]


def test_MainWindow_open_anyway_on_label_of_large_image_prompts_once(
    *,
    raw_win: MainWindow,
    prompt_answerer: _PromptAnswerer,
    tmp_path: Path,
    critical_messages: list[str],
    set_allocation_limit: Callable[[int], None],
) -> None:
    QtGui.QImage(800, 600, QtGui.QImage.Format.Format_RGB32).save(
        str(tmp_path / "big.png")
    )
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
                "imageWidth": 800,
            }
        )
    )
    set_allocation_limit(1)
    prompts = prompt_answerer.start(answer="Open Anyway")

    loaded = raw_win._load_file(image_or_label_path=str(label_path))
    prompt_answerer.stop()

    assert critical_messages == []
    assert prompts == ["Large image requires more memory"]
    assert loaded is True


@pytest.mark.parametrize("stored_image_path", ["gone.jpg", "only.json"])
def test_auto_save_keeps_embedded_image_without_an_image_file(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    stored_image_path: str,
) -> None:
    label_path = tmp_path / "only.json"
    annotation_data = json.loads((data_path / "annotated/2011_000003.json").read_text())
    annotation_data["imagePath"] = stored_image_path
    image_data = base64.b64encode(
        (data_path / "annotated/2011_000003.jpg").read_bytes()
    ).decode()
    annotation_data["imageData"] = image_data
    label_path.write_text(json.dumps(annotation_data))
    win = main_win(
        file_or_dir=label_path,
        config_overrides={"auto_save": True, "with_image_data": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    nudge_shape_right(qtbot=qtbot, win=win)
    qtbot.waitUntil(lambda: not has_unsaved_changes(win))

    # The Annotation File holds the only copy of its Image.
    assert json.loads(label_path.read_text())["imageData"] == image_data
