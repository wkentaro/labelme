from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QFileDialog
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._core import _document

from .conftest import MainWinFactory
from .conftest import answer_unsaved_changes_prompt
from .conftest import draw_and_commit_polygon
from .conftest import has_unsaved_changes
from .conftest import nudge_shape_right
from .conftest import open_document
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


def _copy_annotated_image(*, data_path: Path, folder: Path) -> Path:
    folder.mkdir()
    shutil.copy(data_path / "annotated/2011_000003.json", folder)
    shutil.copy(data_path / "annotated/2011_000003.jpg", folder)
    return folder / "2011_000003.jpg"


def _open_edited(
    *, main_win: MainWinFactory, qtbot: QtBot, file_or_dir: Path
) -> MainWindow:
    win = main_win(file_or_dir=str(file_or_dir), config_overrides={"auto_save": False})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    nudge_shape_right(qtbot=qtbot, win=win)
    assert has_unsaved_changes(win)
    return win


def _pick_files(*, monkeypatch: pytest.MonkeyPatch, paths: list[Path | str]) -> None:
    picks: Iterator[Path | str] = iter(paths)
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(next(picks)), "")
    )


def _pick_folder(*, monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(folder)
    )


def test_cancelling_the_open_file_picker_does_not_ask(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    _pick_files(monkeypatch=monkeypatch, paths=[""])
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    win._actions.open.trigger()

    assert prompts == []
    assert has_unsaved_changes(win)


def test_opening_a_broken_annotation_file_shows_the_error_without_asking(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    critical_messages: list[str],
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    broken = tmp_path / "broken.json"
    broken.write_text("{")
    _pick_files(monkeypatch=monkeypatch, paths=[broken])
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    win._actions.open.trigger()

    assert len(critical_messages) == 1
    assert prompts == []
    assert open_document(win).image_path == str(image)
    assert has_unsaved_changes(win)
    _close(qtbot=qtbot, win=win)
    assert len(prompts) == 1


def test_failed_navigation_shows_the_error_without_asking(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    critical_messages: list[str],
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    (image.parent / "2011_000004.jpg").write_bytes(b"not an image")
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image.parent)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Save
    )

    win._actions.open_next_img.trigger()

    assert len(critical_messages) == 1
    assert prompts == []
    assert win._docks.file_list.currentRow() == 0
    assert has_unsaved_changes(win)


def test_discarding_after_a_failed_open_asks_once_and_opens_the_next_file(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    critical_messages: list[str],
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    saved_bytes = image.with_suffix(".json").read_bytes()
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    broken = tmp_path / "broken.json"
    broken.write_text("{")
    good = data_path / "annotated/2011_000006.jpg"
    _pick_files(monkeypatch=monkeypatch, paths=[broken, good])
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    win._actions.open.trigger()
    win._actions.open.trigger()

    assert len(critical_messages) == 1
    assert prompts == ['Save annotation changes to "2011_000003.jpg"?']
    assert open_document(win).image_path == str(good)
    assert not has_unsaved_changes(win)
    _close(qtbot=qtbot, win=win)
    assert len(prompts) == 1
    assert image.with_suffix(".json").read_bytes() == saved_bytes


def test_saving_before_reopening_the_open_annotation_file_shows_the_saved_edits(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    edited = win._canvas_widgets.canvas.shapes[0].points.copy()
    _pick_files(monkeypatch=monkeypatch, paths=[image.with_suffix(".json")])
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Save
    )

    win._actions.open.trigger()

    assert len(prompts) == 1
    saved = json.loads(image.with_suffix(".json").read_text())
    assert np.allclose(saved["shapes"][0]["points"], edited)
    assert np.allclose(win._canvas_widgets.canvas.shapes[0].points, edited)
    assert not has_unsaved_changes(win)


def test_saving_before_changing_the_annotation_folder_writes_where_the_image_saved(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    edited = win._canvas_widgets.canvas.shapes[0].points.copy()
    new_folder = tmp_path / "new"
    new_folder.mkdir()
    _pick_folder(monkeypatch=monkeypatch, folder=new_folder)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Save
    )

    win._actions.change_output_dir.trigger()
    win._wait_for_save()

    assert len(prompts) == 1
    saved = json.loads(image.with_suffix(".json").read_text())
    assert np.allclose(saved["shapes"][0]["points"], edited)
    assert list(new_folder.iterdir()) == []
    assert win._opened_folder.output_dir == new_folder


def _write_relinkable_annotation(*, image: Path, path: Path) -> Path:
    payload = json.loads(image.with_suffix(".json").read_text())
    payload.update(imagePath="absent.jpg", imageData=None)
    path.write_text(json.dumps(payload))
    return path


def _locate_on_next_dialog() -> list[str]:
    located: list[str] = []

    def locate() -> None:
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QMessageBox):
            located.append(dialog.text())
            next(b for b in dialog.buttons() if "Locate Image" in b.text()).click()

    QTimer.singleShot(0, locate)
    return located


def test_failed_relink_write_shows_the_error_without_asking(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    critical_messages: list[str],
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    relinked = _write_relinkable_annotation(
        image=image, path=tmp_path / "relinked.json"
    )
    before = relinked.read_bytes()
    _pick_files(monkeypatch=monkeypatch, paths=[relinked, image])
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    def fail_replace(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only folder")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_replace)
        located = _locate_on_next_dialog()
        win._actions.open.trigger()

    assert len(located) == 1
    assert len(critical_messages) == 1
    assert prompts == []
    assert relinked.read_bytes() == before
    assert open_document(win).image_path == str(image)
    assert has_unsaved_changes(win)
    _close(qtbot=qtbot, win=win)
    assert len(prompts) == 1


def test_cancelling_after_locate_image_keeps_the_repaired_reference(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    edited_annotation = _document.annotation(document=open_document(win))
    relinked = _write_relinkable_annotation(
        image=image, path=tmp_path / "relinked.json"
    )
    _pick_files(monkeypatch=monkeypatch, paths=[relinked, image])
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Cancel
    )

    located = _locate_on_next_dialog()
    win._actions.open.trigger()

    assert len(located) == 1
    assert len(prompts) == 1
    assert json.loads(relinked.read_text())["imagePath"] == str(
        Path("src") / "2011_000003.jpg"
    )
    assert _document.annotation(document=open_document(win)) is edited_annotation
    assert has_unsaved_changes(win)


def test_discarding_for_an_empty_folder_closes_the_open_image(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    saved_bytes = image.with_suffix(".json").read_bytes()
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    empty_folder = tmp_path / "empty"
    empty_folder.mkdir()
    _pick_folder(monkeypatch=monkeypatch, folder=empty_folder)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    win._actions.open_dir.trigger()

    assert prompts == ['Save annotation changes to "2011_000003.jpg"?']
    assert win._document is None
    assert win._canvas_widgets.canvas.shapes == []
    assert win.image_list == []
    assert win._opened_folder.root == str(empty_folder)
    _close(qtbot=qtbot, win=win)
    assert len(prompts) == 1
    assert image.with_suffix(".json").read_bytes() == saved_bytes


def test_opening_a_folder_whose_first_image_is_unreadable_does_not_ask(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    critical_messages: list[str],
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    other_folder = tmp_path / "other"
    other_folder.mkdir()
    (other_folder / "broken.jpg").write_bytes(b"not an image")
    _pick_folder(monkeypatch=monkeypatch, folder=other_folder)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    win._actions.open_dir.trigger()

    assert len(critical_messages) == 1
    assert prompts == []
    assert open_document(win).image_path == str(image)
    assert has_unsaved_changes(win)
    assert win.image_list == [str(other_folder / "broken.jpg")]


def test_changing_to_an_annotation_folder_with_a_broken_file_does_not_ask(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    critical_messages: list[str],
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    new_folder = tmp_path / "new"
    new_folder.mkdir()
    (new_folder / "2011_000003.json").write_text("{")
    _pick_folder(monkeypatch=monkeypatch, folder=new_folder)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    win._actions.change_output_dir.trigger()

    assert len(critical_messages) == 1
    assert prompts == []
    assert win._opened_folder.output_dir is None
    assert has_unsaved_changes(win)
