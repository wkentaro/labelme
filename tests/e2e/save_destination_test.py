from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path
from typing import Final

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

import labelme._core._label_path
from labelme._app import MainWindow
from labelme._core._save_state import SaveTarget

from .conftest import MainWinFactory
from .conftest import answer_unsaved_changes_prompt
from .conftest import has_unsaved_changes
from .conftest import mark_saved
from .conftest import nudge_shape_right
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata

_STEM: Final = "2011_000003"


def _move_first_shape(*, qtbot: QtBot, win: MainWindow) -> None:
    canvas = win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)


def test_auto_save_writes_the_opened_file_not_the_image_named_one(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
) -> None:
    # Issue #2967: other.json and 2011_000003.json both record the same Image.
    folder = data_path / "annotated"
    image_named = folder / f"{_STEM}.json"
    opened = folder / "other.json"
    shutil.copy(image_named, opened)
    image_named_before = image_named.read_bytes()
    opened_before = opened.read_bytes()

    win = main_win(file_or_dir=str(opened), config_overrides=dict(auto_save=True))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    _move_first_shape(qtbot=qtbot, win=win)

    # Read only after the save: opening the file while the worker replaces
    # it is a sharing violation on Windows.
    qtbot.waitUntil(
        lambda: not has_unsaved_changes(win) and not win._save_writer.is_busy
    )
    assert opened.read_bytes() != opened_before
    assert image_named.read_bytes() == image_named_before


def test_auto_save_writes_the_opened_file_when_its_image_is_elsewhere(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
) -> None:
    # annotated_nested/annotations/x.json records ../images/x.jpg.
    nested = data_path / "annotated_nested"
    opened = nested / "annotations" / f"{_STEM}.json"
    beside_image = nested / "images" / f"{_STEM}.json"
    opened_before = opened.read_bytes()

    win = main_win(file_or_dir=str(opened), config_overrides=dict(auto_save=True))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    _move_first_shape(qtbot=qtbot, win=win)

    qtbot.waitUntil(
        lambda: not has_unsaved_changes(win) and not win._save_writer.is_busy
    )
    assert opened.read_bytes() != opened_before
    assert not beside_image.exists()


def test_auto_save_keeps_an_existing_annotation_folder_file(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    opened = data_path / "annotated" / f"{_STEM}.json"
    in_folder = output_dir / f"{_STEM}.json"
    shutil.copy(opened, in_folder)
    in_folder_before = in_folder.read_bytes()
    opened_before = opened.read_bytes()

    win = main_win(
        file_or_dir=str(opened),
        config_overrides=dict(auto_save=True),
        output_dir=str(output_dir),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    _move_first_shape(qtbot=qtbot, win=win)

    qtbot.waitUntil(
        lambda: not has_unsaved_changes(win) and not win._save_writer.is_busy
    )
    assert opened.read_bytes() != opened_before
    assert in_folder.read_bytes() == in_folder_before


def test_save_keeps_the_save_as_destination(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> None:
    opened = data_path / "annotated" / f"{_STEM}.json"
    opened_before = opened.read_bytes()
    chosen = tmp_path / "chosen.json"

    win = main_win(file_or_dir=str(opened), config_overrides=dict(auto_save=False))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    _move_first_shape(qtbot=qtbot, win=win)
    # Save As records its choice here before writing; a failed write leaves it.
    win._save_state = dataclasses.replace(
        win._save_state,
        target=SaveTarget(path=str(chosen), overwrite_confirmed=True),
    )

    win._save_annotation_file(save_as=False)

    assert chosen.exists()
    assert opened.read_bytes() == opened_before


@pytest.mark.parametrize("auto_save", [False, True])
def test_save_after_save_as_rejects_an_externally_reassigned_file(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    critical_messages: list[str],
    auto_save: bool,
) -> None:
    """Only the confirmed Save As may overwrite another Image's annotations."""
    folder = data_path / "annotated"
    chosen = tmp_path / "chosen.json"
    foreign = json.loads((folder / "2011_000006.json").read_text())
    foreign["imagePath"] = str(folder / "2011_000006.jpg")
    chosen.write_text(json.dumps(foreign))
    foreign_bytes = chosen.read_bytes()
    win = main_win(
        file_or_dir=str(folder / f"{_STEM}.json"),
        config_overrides=dict(auto_save=False),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    monkeypatch.setattr(win, "prompt_save_file_path", lambda: str(chosen))

    win._actions.save_as.trigger()

    assert chosen.read_bytes() != foreign_bytes
    assert not has_unsaved_changes(win)
    chosen.write_bytes(foreign_bytes)
    win._actions.save_auto.setChecked(auto_save)
    _move_first_shape(qtbot=qtbot, win=win)
    if auto_save:
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    else:
        win._actions.save.trigger()

    assert chosen.read_bytes() == foreign_bytes
    assert win._status_bar.save.text() == "Save failed"
    assert "belongs to another Image" in win._status_bar.save.toolTip()
    assert has_unsaved_changes(win)
    assert len(critical_messages) == (0 if auto_save else 1)
    mark_saved(win)


def test_auto_save_keeps_its_folder_copy_after_a_stale_completion(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    opened = data_path / "annotated" / f"{_STEM}.json"
    in_folder = output_dir / f"{_STEM}.json"
    opened_before = opened.read_bytes()

    win = main_win(
        file_or_dir=str(opened),
        config_overrides=dict(auto_save=True),
        output_dir=str(output_dir),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    # First edit starts the first copy into the Annotation Folder.
    _move_first_shape(qtbot=qtbot, win=win)
    # Second edit with Auto Save off, before the first save's completion is
    # handled: no event loop runs between these calls.
    win._actions.save_auto.setChecked(False)
    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    assert in_folder.exists()
    assert has_unsaved_changes(win)
    first_copy = in_folder.read_bytes()

    win._actions.save_auto.setChecked(True)
    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)

    qtbot.waitUntil(
        lambda: not has_unsaved_changes(win) and not win._save_writer.is_busy
    )
    assert in_folder.read_bytes() != first_copy
    assert opened.read_bytes() == opened_before


def test_save_makes_the_first_copy_in_the_annotation_folder(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    opened = data_path / "annotated" / f"{_STEM}.json"
    in_folder = output_dir / f"{_STEM}.json"
    opened_before = opened.read_bytes()

    win = main_win(
        file_or_dir=str(opened),
        config_overrides=dict(auto_save=False),
        output_dir=str(output_dir),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    _move_first_shape(qtbot=qtbot, win=win)

    win._save_annotation_file(save_as=False)

    assert in_folder.exists()
    assert opened.read_bytes() == opened_before
    assert not has_unsaved_changes(win)


def _fail_next_save_request(*, monkeypatch: pytest.MonkeyPatch) -> None:
    original = labelme._core._label_path.resolve_stored_image_path
    failures = [OSError("image path unavailable")]

    def resolve(*, image_path: str, label_dir: Path) -> str:
        if failures:
            raise failures.pop()
        return original(image_path=image_path, label_dir=label_dir)

    monkeypatch.setattr(labelme._core._label_path, "resolve_stored_image_path", resolve)


def test_undo_after_a_failed_first_folder_copy_saves_it(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    opened = data_path / "annotated" / f"{_STEM}.json"
    in_folder = output_dir / f"{_STEM}.json"
    win = main_win(
        file_or_dir=str(opened),
        config_overrides=dict(auto_save=True),
        output_dir=str(output_dir),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    _fail_next_save_request(monkeypatch=monkeypatch)
    nudge_shape_right(qtbot=qtbot, win=win)
    assert win._status_bar.save.text() == "Save failed"

    win._actions.undo.trigger()

    qtbot.waitUntil(
        lambda: not has_unsaved_changes(win) and not win._save_writer.is_busy
    )
    assert in_folder.exists()


def test_undo_after_a_failed_save_as_keeps_unsaved_changes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated" / f"{_STEM}.json"),
        config_overrides=dict(auto_save=False),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    nudge_shape_right(qtbot=qtbot, win=win)
    chosen = tmp_path / "chosen.json"
    monkeypatch.setattr(win, "prompt_save_file_path", lambda: str(chosen))
    monkeypatch.setattr(
        QMessageBox, "critical", lambda *_a, **_k: QMessageBox.StandardButton.Ok
    )
    _fail_next_save_request(monkeypatch=monkeypatch)
    win._actions.save_as.trigger()
    assert not chosen.exists()

    win._actions.undo.trigger()

    assert has_unsaved_changes(win)
