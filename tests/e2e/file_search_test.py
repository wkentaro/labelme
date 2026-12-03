from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

import labelme._app
from labelme._core._document import document_annotation

from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import draw_and_commit_polygon
from .conftest import open_document
from .conftest import show_window_and_wait_for_imagedata


def test_file_search_filters_loaded_images_without_changing_active_annotation(
    *,
    main_win: MainWinFactory,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
) -> None:
    image_dir = data_path / "annotated_nested/images"
    annotation_dir = data_path / "annotated_nested/annotations"
    scan_calls: list[str] = []
    scan_image_files = labelme._app._scan_image_files

    def _track_scan_image_files(*, root_dir: str) -> list[str]:
        scan_calls.append(root_dir)
        return scan_image_files(root_dir=root_dir)

    monkeypatch.setattr(labelme._app, "_scan_image_files", _track_scan_image_files)

    win = main_win(
        file_or_dir=str(image_dir),
        config_overrides={"auto_save": False},
        output_dir=str(annotation_dir),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    all_image_paths = win.image_list[:]
    assert len(all_image_paths) == 3
    assert scan_calls == [str(image_dir)]

    draw_and_commit_polygon(
        qtbot=qtbot,
        win=win,
        label="cat",
        vertices=((0.2, 0.2), (0.6, 0.2), (0.6, 0.6)),
    )
    assert win.windowTitle().endswith("*")

    active_image_path = open_document(win).image_path
    active_annotation = document_annotation(document=open_document(win))
    active_shape_ids = [id(shape) for shape in win._canvas_widgets.canvas.shapes]
    continue_checks: list[bool] = []
    load_calls: list[str] = []
    questions: list[bool] = []
    can_continue = win._can_continue
    load_file = win._load_file

    def _track_can_continue() -> bool:
        continue_checks.append(True)
        return can_continue()

    def _track_load_file(*, image_or_label_path: str) -> None:
        load_calls.append(image_or_label_path)
        load_file(image_or_label_path=image_or_label_path)

    def _track_question(
        *_args: object, **_kwargs: object
    ) -> QMessageBox.StandardButton:
        questions.append(True)
        return QMessageBox.StandardButton.Discard

    monkeypatch.setattr(win, "_can_continue", _track_can_continue)
    monkeypatch.setattr(win, "_load_file", _track_load_file)
    monkeypatch.setattr(QMessageBox, "question", _track_question)

    win._docks.file_search.setText(r"2011_00000[6]\.jpg$")

    assert [Path(path).name for path in win.image_list] == ["2011_000006.jpg"]
    assert win._docks.file_list.currentItem() is None
    assert open_document(win).image_path == active_image_path
    assert document_annotation(document=open_document(win)) is active_annotation
    assert [
        id(shape) for shape in win._canvas_widgets.canvas.shapes
    ] == active_shape_ids
    assert win.windowTitle().endswith("*")
    assert scan_calls == [str(image_dir)]
    assert continue_checks == []
    assert load_calls == []
    assert questions == []

    win._docks.file_search.setText(r"JPG$")

    assert win.image_list == []
    assert open_document(win).image_path == active_image_path
    assert document_annotation(document=open_document(win)) is active_annotation
    assert scan_calls == [str(image_dir)]
    assert continue_checks == []
    assert load_calls == []
    assert questions == []

    win._docks.file_search.clear()

    assert win.image_list == all_image_paths
    current_item = win._docks.file_list.currentItem()
    assert current_item is not None
    assert current_item.data(Qt.ItemDataRole.UserRole) == active_image_path
    assert open_document(win).image_path == active_image_path
    assert document_annotation(document=open_document(win)) is active_annotation
    assert [
        id(shape) for shape in win._canvas_widgets.canvas.shapes
    ] == active_shape_ids
    assert win.windowTitle().endswith("*")
    assert scan_calls == [str(image_dir)]
    assert continue_checks == []
    assert load_calls == []
    assert questions == []

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_invalid_search_keeps_last_valid_filter_on_current_directory(
    *, main_win: MainWinFactory, data_path: Path
) -> None:
    win = main_win(file_or_dir=data_path / "raw")
    search = win._docks.file_search
    search.setText(r"2011_000006\.jpg$")
    matching_paths = win.image_list[:]
    active_path = open_document(win).image_path
    assert len(matching_paths) == 1

    search.setText("[")
    assert win.image_list == matching_paths
    assert open_document(win).image_path == active_path
    assert not win._docks.file_search_error.isHidden()

    win._load_from_file_or_dir(file_or_dir=str(data_path / "annotated"))
    assert win.image_list == [str(data_path / "annotated/2011_000006.jpg")]
    assert not win._docks.file_search_error.isHidden()

    search.setText("does-not-match")
    assert win.image_list == []
    assert win._docks.file_search_error.isHidden()
    search.setText("(")
    assert win.image_list == []
    assert not win._docks.file_search_error.isHidden()
    search.clear()
    assert len(win.image_list) == 3
    assert win._docks.file_search_error.isHidden()


def test_invalid_startup_search_leaves_images_available(
    *, main_win: MainWinFactory, data_path: Path
) -> None:
    win = main_win(file_or_dir=data_path / "raw", config_overrides={"file_search": "["})
    assert len(win.image_list) == 3
    assert win._document is not None
    assert not win._docks.file_search_error.isHidden()
    win._docks.file_search.setText(r"2011_000006\.jpg$")
    assert len(win.image_list) == 1
    assert win._docks.file_search_error.isHidden()


def test_file_list_shows_paths_relative_to_opened_folder(
    *, main_win: MainWinFactory, data_path: Path
) -> None:
    raw_dir = data_path / "raw"
    (raw_dir / "sub").mkdir()
    (raw_dir / "2011_000006.jpg").rename(raw_dir / "sub/2011_000006.jpg")

    win = main_win(file_or_dir=str(raw_dir / "2011_000003.jpg"))
    file_list = win._docks.file_list
    items = [file_list.item(row) for row in range(file_list.count())]

    assert [item.text() for item in items] == [
        "2011_000003.jpg",
        "2011_000025.jpg",
        str(Path("sub/2011_000006.jpg")),
    ]
    assert [item.toolTip() for item in items] == win.image_list
    assert all(Path(path).is_absolute() for path in win.image_list)

    win._docks.file_search.setText(r"^sub")
    assert win.image_list == [str(raw_dir / "sub/2011_000006.jpg")]


def test_file_list_tooltip_is_absolute_for_relative_input(
    *, main_win: MainWinFactory, data_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(data_path)

    win = main_win(file_or_dir="raw")
    item = win._docks.file_list.item(0)

    assert item is not None
    assert item.text() == "2011_000003.jpg"
    assert item.toolTip() == str(data_path / "raw/2011_000003.jpg")


def test_file_list_shows_each_folder_once_as_a_heading(
    *, main_win: MainWinFactory, qtbot: QtBot, tmp_path: Path, data_path: Path
) -> None:
    image = (data_path / "raw/2011_000003.jpg").read_bytes()
    root = tmp_path / "images"
    for folder in ("site_kyoto", "site_osaka"):
        (root / folder).mkdir(parents=True)
        for name in ("img_0001.jpg", "img_0002.jpg"):
            (root / folder / name).write_bytes(image)
    win = main_win(file_or_dir=str(root))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    file_list = win._docks.file_list

    def headings() -> list[str | None]:
        return [
            win._docks.file_list_delegate.heading(file_list.model().index(row, 0))
            for row in range(file_list.count())
        ]

    assert file_list.count() == 4
    assert headings() == ["site_kyoto" + os.sep, None, "site_osaka" + os.sep, None]

    # Rows still map one to one to Images, so Next Image crosses folders.
    file_list.setCurrentRow(1)
    win._open_next_image()
    assert open_document(win).image_path == str(root / "site_osaka/img_0001.jpg")

    # A search keeps the folder above its first match.
    win._docks.file_search.setText("0002")
    qtbot.waitUntil(lambda: file_list.count() == 2)
    assert headings() == ["site_kyoto" + os.sep, "site_osaka" + os.sep]
