from __future__ import annotations

import base64
import io
import json
import os
import shutil
from collections.abc import Callable
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import PIL.Image
import pytest
from PySide6.QtCore import QPoint
from PySide6.QtCore import Qt
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QFileDialog
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._core import _document
from labelme._core import _save_request

from .conftest import MainWinFactory
from .conftest import answer_unsaved_changes_prompt
from .conftest import has_unsaved_changes
from .conftest import move_held_mouse
from .conftest import nudge_shape_right
from .conftest import open_document
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata
from .conftest import start_shape_drag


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


def test_saving_before_opening_reads_again_without_asking_again(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    set_allocation_limit: Callable[[int], None],
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    win = _open_edited(main_win=main_win, qtbot=qtbot, file_or_dir=image)
    edited = win._canvas_widgets.canvas.shapes[0].points.copy()
    located = tmp_path / "located.png"
    PIL.Image.new("RGB", (800, 600)).save(located)
    relinked = tmp_path / "relinked.json"
    payload = json.loads(image.with_suffix(".json").read_text())
    payload.update(
        imagePath="absent.jpg", imageData=None, imageWidth=800, imageHeight=600
    )
    relinked.write_text(json.dumps(payload))
    _pick_files(monkeypatch=monkeypatch, paths=[relinked, located])
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Save
    )
    confirmed: list[object] = []

    def confirm(**kwargs: object) -> bool:
        confirmed.append(kwargs["limit_mb"])
        return True

    monkeypatch.setattr(win, "_confirm_large_image_open", confirm)
    located_dialogs: list[str] = []

    def locate() -> None:
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QMessageBox):
            located_dialogs.append(dialog.text())
            next(b for b in dialog.buttons() if "Locate Image" in b.text()).click()

    set_allocation_limit(1)
    QTimer.singleShot(0, locate)
    win._actions.open.trigger()

    assert len(located_dialogs) == 1
    assert confirmed == [1]
    assert len(prompts) == 1
    saved = json.loads(image.with_suffix(".json").read_text())
    assert np.allclose(saved["shapes"][0]["points"], edited)
    assert open_document(win).annotation_file_path == str(relinked)
    assert json.loads(relinked.read_text())["imagePath"] == "located.png"
    assert not has_unsaved_changes(win)


def _write_embedded_annotation(*, path: Path, image_path: str) -> None:
    image_data = io.BytesIO()
    PIL.Image.new("RGB", (800, 600)).save(image_data, format="PNG")
    path.write_text(
        json.dumps(
            dict(
                version="6.0.0",
                imagePath=image_path,
                imageData=base64.b64encode(image_data.getvalue()).decode(),
                imageWidth=800,
                imageHeight=600,
                flags={},
                shapes=[],
            )
        )
    )


@pytest.mark.parametrize(
    "route", ["open_file", "change_annotation_folder", "clear_annotation_folder"]
)
def test_saving_before_opening_an_embedded_large_image_confirms_it_once(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    set_allocation_limit: Callable[[int], None],
    route: str,
) -> None:
    image = _copy_annotated_image(data_path=data_path, folder=tmp_path / "src")
    output_dir = tmp_path / "output"
    if route == "clear_annotation_folder":
        output_dir.mkdir()
        shutil.move(image.with_suffix(".json"), output_dir)
        _write_embedded_annotation(
            path=image.with_suffix(".json"), image_path=image.name
        )
    win = main_win(
        file_or_dir=str(image),
        config_overrides={"auto_save": False},
        output_dir=str(output_dir) if route == "clear_annotation_folder" else None,
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    nudge_shape_right(qtbot=qtbot, win=win)
    edited = win._canvas_widgets.canvas.shapes[0].points.copy()
    embedded = tmp_path / "embedded.json"
    _write_embedded_annotation(path=embedded, image_path="embedded.png")
    new_folder = tmp_path / "new"
    new_folder.mkdir()
    _write_embedded_annotation(
        path=new_folder / "2011_000003.json", image_path="../src/2011_000003.jpg"
    )
    _pick_files(monkeypatch=monkeypatch, paths=[embedded])
    _pick_folder(monkeypatch=monkeypatch, folder=new_folder)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Save
    )
    confirmed: list[object] = []

    def confirm(**kwargs: object) -> bool:
        confirmed.append(kwargs["limit_mb"])
        return True

    monkeypatch.setattr(win, "_confirm_large_image_open", confirm)
    set_allocation_limit(1)

    match route:
        case "open_file":
            win._actions.open.trigger()
        case "change_annotation_folder":
            win._actions.change_output_dir.trigger()
        case "clear_annotation_folder":
            win._clear_output_dir()
    win._wait_for_save()

    assert confirmed == [1]
    assert len(prompts) == 1
    saved_folder = output_dir if route == "clear_annotation_folder" else image.parent
    saved = json.loads((saved_folder / "2011_000003.json").read_text())
    assert np.allclose(saved["shapes"][0]["points"], edited)
    assert win._image.width() == 800
    assert not has_unsaved_changes(win)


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


def _raise_os_error(**_kwargs: object) -> None:
    raise OSError("disk full")


def _saved_points(*, path: Path) -> list[list[float]]:
    return json.loads(path.read_text())["shapes"][0]["points"]


def test_each_save_during_a_drag_writes_the_shape_on_screen(
    *, main_win: MainWinFactory, qtbot: QtBot, data_path: Path
) -> None:
    opened = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(opened), config_overrides={"auto_save": False})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    nudge_shape_right(qtbot=qtbot, win=win)
    before_drag = canvas.shapes[0].points.tolist()
    pos = start_shape_drag(qtbot=qtbot, win=win)

    win._actions.save.trigger()
    assert _saved_points(path=opened) == canvas.shapes[0].points.tolist()

    pos += QPoint(15, 10)
    move_held_mouse(canvas=canvas, button=Qt.MouseButton.LeftButton, pos=pos)
    win._actions.save.trigger()
    dropped = canvas.shapes[0].points.tolist()
    assert _saved_points(path=opened) == dropped

    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=pos)
    assert canvas.shapes[0].points.tolist() == dropped
    win._actions.undo.trigger()
    assert canvas.shapes[0].points.tolist() == before_drag
    win._actions.save.trigger()
    assert _saved_points(path=opened) == before_drag


@pytest.mark.parametrize("auto_save", [False, True])
def test_retrying_a_failed_save_during_a_drag_writes_the_shape_on_screen(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    auto_save: bool,
) -> None:
    opened = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(opened), config_overrides={"auto_save": auto_save})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    pos = start_shape_drag(qtbot=qtbot, win=win)
    monkeypatch.setattr(win, "show_error_message", lambda **_kwargs: 0)
    with monkeypatch.context() as patch:
        patch.setattr(_save_request, "write_save_request", _raise_os_error)
        assert not win.save_labels(label_path=str(opened))

    win._status_bar.retry.click()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)

    dropped = canvas.shapes[0].points.tolist()
    assert _saved_points(path=opened) == dropped
    assert not has_unsaved_changes(win)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=pos)
    assert canvas.shapes[0].points.tolist() == dropped


@pytest.mark.parametrize("auto_save", [False, True])
def test_save_as_during_a_drag_writes_only_the_chosen_file(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    auto_save: bool,
) -> None:
    opened, copy = data_path / "annotated/2011_000003.json", tmp_path / "copy.json"
    original = opened.read_bytes()
    win = main_win(file_or_dir=str(opened), config_overrides={"auto_save": auto_save})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(copy), "")
    )
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    pos = start_shape_drag(qtbot=qtbot, win=win)

    win._actions.save_as.trigger()
    dropped = canvas.shapes[0].points.tolist()
    assert _saved_points(path=copy) == dropped
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    win._actions.save.trigger()

    assert _saved_points(path=copy) == dropped
    assert not has_unsaved_changes(win)
    assert opened.read_bytes() == original


@pytest.mark.parametrize("dragged_back", [False, True])
def test_save_as_during_a_drag_is_clean_only_when_the_shape_is_back(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dragged_back: bool,
) -> None:
    opened, copy = data_path / "annotated/2011_000003.json", tmp_path / "copy.json"
    win = main_win(file_or_dir=str(opened), config_overrides={"auto_save": False})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(copy), "")
    )
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    before_drag = canvas.shapes[0].points.tolist()
    pos = start_shape_drag(qtbot=qtbot, win=win)
    if dragged_back:
        pos -= QPoint(30, 20)
        move_held_mouse(canvas=canvas, button=Qt.MouseButton.LeftButton, pos=pos)
    assert (canvas.shapes[0].points.tolist() == before_drag) == dragged_back

    win._actions.save_as.trigger()
    assert _saved_points(path=copy) == canvas.shapes[0].points.tolist()
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=pos)

    assert has_unsaved_changes(win) != dragged_back
    _close(qtbot=qtbot, win=win)
    assert bool(prompts) != dragged_back
