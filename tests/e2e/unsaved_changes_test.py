from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow

from .conftest import MainWinFactory
from .conftest import answer_unsaved_changes_prompt
from .conftest import draw_and_commit_polygon
from .conftest import has_unsaved_changes
from .conftest import nudge_shape_right
from .conftest import show_window_and_wait_for_imagedata


def _close(*, qtbot: QtBot, win: MainWindow) -> None:
    win.close()
    qtbot.waitUntil(lambda: not win.isVisible(), timeout=3000)


@pytest.mark.parametrize(
    "file_name", ["annotated/2011_000003.json", "raw/2011_000003.jpg"]
)
def test_opening_an_image_has_no_unsaved_changes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    file_name: str,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / file_name),
        config_overrides={
            "auto_save": False,
            "flags": ["blurry"],
            "label_flags": {".*": ["occluded"]},
        },
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Cancel
    )
    assert win._docks.flag_list.item(0).text() == "blurry"

    assert not has_unsaved_changes(win)
    _close(qtbot=qtbot, win=win)
    assert prompts == []


def test_moving_a_shape_back_by_hand_keeps_unsaved_changes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides={"auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    loaded_points = canvas.shapes[0].points.copy()

    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    nudge_shape_right(qtbot=qtbot, win=win)
    qtbot.keyClick(canvas, Qt.Key.Key_Left)

    assert np.array_equal(canvas.shapes[0].points, loaded_points)
    assert has_unsaved_changes(win)


def test_discarding_for_an_empty_folder_keeps_the_edits_shown_without_unsaved_changes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "raw/2011_000003.jpg"),
        config_overrides={"auto_save": False},
        output_dir=str(tmp_path / "output"),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    draw_and_commit_polygon(
        qtbot=qtbot, win=win, label="cat", vertices=((0.2, 0.2), (0.6, 0.2), (0.6, 0.6))
    )
    empty_folder = tmp_path / "empty"
    empty_folder.mkdir()
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(empty_folder)
    )
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    win._actions.open_dir.trigger()

    assert prompts == ['Save annotation changes to "2011_000003.jpg"?']
    assert [shape.label for shape in win._canvas_widgets.canvas.shapes] == ["cat"]
    assert not has_unsaved_changes(win)
    _close(qtbot=qtbot, win=win)
    assert len(prompts) == 1
    assert not (tmp_path / "output/2011_000003.json").exists()


def test_undo_to_the_edits_discarded_for_an_empty_folder_has_unsaved_changes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides={"auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    nudge_shape_right(qtbot=qtbot, win=win)
    empty_folder = tmp_path / "empty"
    empty_folder.mkdir()
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(empty_folder)
    )
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    win._actions.open_dir.trigger()
    assert not has_unsaved_changes(win)
    qtbot.keyClick(win._canvas_widgets.canvas, Qt.Key.Key_Right)

    win._actions.undo.trigger()

    assert has_unsaved_changes(win)
    _close(qtbot=qtbot, win=win)
    assert len(prompts) == 2


def test_undo_back_to_the_opened_annotation_with_configured_flags_is_clean(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides={
            "auto_save": False,
            "flags": ["blurry"],
            "label_flags": {".*": ["occluded"]},
        },
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    nudge_shape_right(qtbot=qtbot, win=win)
    assert has_unsaved_changes(win)

    win._actions.undo.trigger()

    assert not has_unsaved_changes(win)


def test_saving_an_opened_annotation_writes_configured_label_flags(
    *, main_win: MainWinFactory, qtbot: QtBot, data_path: Path
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    win = main_win(
        file_or_dir=str(label_file),
        config_overrides={"auto_save": False, "label_flags": {".*": ["occluded"]}},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    nudge_shape_right(qtbot=qtbot, win=win)

    win._actions.save.trigger()

    saved = json.loads(label_file.read_text())
    assert all(shape["flags"] == {"occluded": False} for shape in saved["shapes"])
    assert not has_unsaved_changes(win)
