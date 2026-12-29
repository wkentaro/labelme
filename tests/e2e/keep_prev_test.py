from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from .conftest import MainWinFactory
from .conftest import answer_unsaved_changes_prompt
from .conftest import assert_screen_shows_document
from .conftest import has_unsaved_changes
from .conftest import mark_saved
from .conftest import nudge_shape_right
from .conftest import open_document
from .conftest import show_window_and_wait_for_imagedata


def test_keep_prev_leaves_an_empty_annotation_file_empty(
    *, main_win: MainWinFactory, data_path: Path
) -> None:
    empty = data_path / "annotated" / "2011_000006.json"
    raw = json.loads(empty.read_text(encoding="utf-8"))
    raw["shapes"] = []
    empty.write_text(json.dumps(raw), encoding="utf-8")

    win = main_win(
        file_or_dir=data_path / "annotated/2011_000003.jpg",
        config_overrides={"keep_prev": True, "auto_save": False},
    )
    assert win._canvas_widgets.canvas.shapes

    assert win._load_file(
        image_or_label_path=str(data_path / "annotated/2011_000006.jpg")
    )

    shapes = list(win._canvas_widgets.canvas.shapes)
    is_changed = has_unsaved_changes(win)
    # A dirty window would block teardown on the Unsaved Changes dialog.
    mark_saved(win)

    assert shapes == []
    assert not is_changed


def test_keep_prev_carries_shapes_onto_an_image_without_a_file(
    *, main_win: MainWinFactory, data_path: Path
) -> None:
    win = main_win(
        file_or_dir=data_path / "annotated/2011_000003.jpg",
        config_overrides={"keep_prev": True, "auto_save": False},
    )
    carried = len(win._canvas_widgets.canvas.shapes)
    assert carried

    assert win._load_file(image_or_label_path=str(data_path / "raw/2011_000003.jpg"))

    assert len(win._canvas_widgets.canvas.shapes) == carried
    assert has_unsaved_changes(win)
    mark_saved(win)


def test_keep_prev_carries_a_hidden_shape_hidden(
    *, main_win: MainWinFactory, data_path: Path
) -> None:
    win = main_win(
        file_or_dir=data_path / "annotated/2011_000003.jpg",
        config_overrides={"keep_prev": True, "auto_save": False},
    )
    win._docks.label_list[0].setCheckState(Qt.CheckState.Unchecked)

    assert win._load_file(image_or_label_path=str(data_path / "raw/2011_000003.jpg"))

    canvas = win._canvas_widgets.canvas
    visibility = [canvas._is_visible(shape=shape) for shape in canvas.shapes]
    check_state = win._docks.label_list[0].checkState()
    mark_saved(win)

    assert visibility[:2] == [False, True]
    assert check_state == Qt.CheckState.Unchecked


def test_keep_prev_does_not_carry_shapes_onto_the_reloaded_image(
    *, main_win: MainWinFactory, data_path: Path, tmp_path: Path
) -> None:
    win = main_win(
        file_or_dir=data_path / "annotated",
        config_overrides={"keep_prev": True, "auto_save": False},
    )
    assert win._canvas_widgets.canvas.shapes
    empty_folder = tmp_path / "empty"
    empty_folder.mkdir()

    # Changing the Annotation Folder reloads the open Image against it.
    assert win._switch_output_dir(output_dir=empty_folder)

    shapes = list(win._canvas_widgets.canvas.shapes)
    is_changed = has_unsaved_changes(win)
    mark_saved(win)

    assert shapes == []
    assert not is_changed


@pytest.mark.parametrize(
    "response",
    [
        QMessageBox.StandardButton.Discard,
        QMessageBox.StandardButton.Save,
        QMessageBox.StandardButton.Cancel,
    ],
)
def test_keep_prev_respects_unsaved_changes_choice(
    *,
    main_win: MainWinFactory,
    data_path: Path,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    response: QMessageBox.StandardButton,
) -> None:
    folder = data_path / "annotated"
    (folder / "2011_000006.json").unlink()
    win = main_win(
        file_or_dir=folder,
        config_overrides={"keep_prev": True, "auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    saved = canvas.shapes[0].points.tolist()
    nudge_shape_right(qtbot=qtbot, win=win)
    moved = canvas.shapes[0].points.tolist()
    assert moved != saved
    prompts = answer_unsaved_changes_prompt(monkeypatch=monkeypatch, response=response)

    win._open_next_image()

    assert len(prompts) == 1
    cancelled = response == QMessageBox.StandardButton.Cancel
    image = "2011_000003.jpg" if cancelled else "2011_000006.jpg"
    assert open_document(win).image_path == str(folder / image)
    expected = saved if response == QMessageBox.StandardButton.Discard else moved
    assert canvas.shapes[0].points.tolist() == expected
    assert_screen_shows_document(win)
    assert has_unsaved_changes(win)
    mark_saved(win)


def test_keep_prev_discards_shapes_never_saved_on_the_source_image(
    *, main_win: MainWinFactory, data_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    win = main_win(
        file_or_dir=data_path / "annotated/2011_000003.jpg",
        config_overrides={"keep_prev": True, "auto_save": False},
    )
    assert win._load_file(image_or_label_path=str(data_path / "raw/2011_000006.jpg"))
    assert win._canvas_widgets.canvas.shapes
    assert has_unsaved_changes(win)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    assert win._load_file(image_or_label_path=str(data_path / "raw/2011_000025.jpg"))

    assert len(prompts) == 1
    assert not win._canvas_widgets.canvas.shapes
    assert not has_unsaved_changes(win)
