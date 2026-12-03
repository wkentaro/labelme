from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path

import PIL.Image
import pytest
from PySide6 import QtWidgets
from PySide6.QtCore import QTimer
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._core import _document

from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import has_unsaved_changes
from .conftest import open_document
from .conftest import show_window_and_wait_for_imagedata


def _write_annotation_with_missing_image(
    *,
    path: Path,
    points: tuple[tuple[float, float], ...] = ((10.0, 10.0), (50.0, 50.0)),
    size: tuple[int, int] = (500, 338),
) -> bytes:
    path.write_text(
        json.dumps(
            {
                "version": "6.0.0",
                "flags": {},
                "shapes": [
                    {"label": "box", "points": points, "shape_type": "rectangle"}
                ],
                "imagePath": "absent.jpg",
                "imageData": None,
                "imageHeight": size[1],
                "imageWidth": size[0],
                "reviewer": "kept",
            }
        ),
        encoding="utf-8",
    )
    return path.read_bytes()


def _answer_dialog_and_file_chooser(
    *, monkeypatch: pytest.MonkeyPatch, locate: bool, chosen_path: str
) -> None:
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getOpenFileName",
        lambda *_args, **_kwargs: (chosen_path, ""),
    )

    def answer() -> None:
        dialog = QtWidgets.QApplication.activeModalWidget()
        assert isinstance(dialog, QtWidgets.QMessageBox)
        if locate:
            next(b for b in dialog.buttons() if "Locate Image" in b.text()).click()
        else:
            dialog.button(QtWidgets.QMessageBox.StandardButton.Cancel).click()

    QTimer.singleShot(0, answer)


@pytest.mark.parametrize("auto_save", [False, True], ids=["manual", "auto-save"])
@pytest.mark.parametrize("subfolder", ["", "moved"], ids=["beside", "subfolder"])
def test_locating_image_repairs_reference_and_opens_clean(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    raw_win: MainWindow,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
    auto_save: bool,
    subfolder: str,
) -> None:
    located_image = tmp_path / subfolder / "located.jpg"
    located_image.parent.mkdir(exist_ok=True)
    shutil.copy(data_path / "raw" / "2011_000003.jpg", located_image)
    annotation = tmp_path / "annotation.json"
    _write_annotation_with_missing_image(path=annotation)
    raw_win._actions.save_auto.setChecked(auto_save)

    _answer_dialog_and_file_chooser(
        monkeypatch=monkeypatch, locate=True, chosen_path=str(located_image)
    )
    assert raw_win._load_file(image_or_label_path=str(annotation))

    assert not has_unsaved_changes(raw_win)
    assert open_document(raw_win).annotation_file_path == str(annotation)
    assert Path(open_document(raw_win).image_path).samefile(located_image)
    assert [s.label for s in raw_win._canvas_widgets.canvas.shapes] == ["box"]
    saved = json.loads(annotation.read_text(encoding="utf-8"))
    assert saved["imagePath"] == str(Path(subfolder) / "located.jpg")
    # Only the reference is repaired; a full save would rewrite the version.
    assert saved["version"] == "6.0.0"
    assert saved["reviewer"] == "kept"
    assert not located_image.with_suffix(".json").exists()

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


@pytest.mark.parametrize("locate", [False, True], ids=["dialog", "file-chooser"])
def test_cancelling_locate_keeps_session_and_annotation_file(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    raw_win: MainWindow,
    tmp_path: Path,
    pause: bool,
    locate: bool,
) -> None:
    annotation = tmp_path / "annotation.json"
    original_bytes = _write_annotation_with_missing_image(path=annotation)
    session_before = _document.annotation(document=open_document(raw_win))

    _answer_dialog_and_file_chooser(
        monkeypatch=monkeypatch, locate=locate, chosen_path=""
    )
    assert not raw_win._load_file(image_or_label_path=str(annotation))

    assert _document.annotation(document=open_document(raw_win)) is session_before
    assert annotation.read_bytes() == original_bytes

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def test_locating_image_of_another_size_is_refused(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    raw_win: MainWindow,
    tmp_path: Path,
    critical_messages: list[str],
    pause: bool,
) -> None:
    other_size_image = tmp_path / "other_size.png"
    PIL.Image.new("RGB", (20, 10)).save(other_size_image)
    annotation = tmp_path / "annotation.json"
    original_bytes = _write_annotation_with_missing_image(path=annotation)
    session_before = _document.annotation(document=open_document(raw_win))

    _answer_dialog_and_file_chooser(
        monkeypatch=monkeypatch, locate=True, chosen_path=str(other_size_image)
    )
    assert not raw_win._load_file(image_or_label_path=str(annotation))

    assert _document.annotation(document=open_document(raw_win)) is session_before
    assert annotation.read_bytes() == original_bytes
    assert "imageHeight mismatch" in critical_messages[0]

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def test_failed_repair_write_opens_the_image_with_unsaved_changes(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    raw_win: MainWindow,
    data_path: Path,
    tmp_path: Path,
    critical_messages: list[str],
    pause: bool,
) -> None:
    located_image = tmp_path / "located.jpg"
    shutil.copy(data_path / "raw" / "2011_000003.jpg", located_image)
    annotation = tmp_path / "annotation.json"
    original_bytes = _write_annotation_with_missing_image(path=annotation)

    replace = os.replace

    def fail_replace(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only folder")

    monkeypatch.setattr(os, "replace", fail_replace)
    _answer_dialog_and_file_chooser(
        monkeypatch=monkeypatch, locate=True, chosen_path=str(located_image)
    )
    assert raw_win._load_file(image_or_label_path=str(annotation))

    assert open_document(raw_win).annotation_file_path == str(annotation)
    assert Path(open_document(raw_win).image_path).samefile(located_image)
    assert [s.label for s in raw_win._canvas_widgets.canvas.shapes] == ["box"]
    assert has_unsaved_changes(raw_win)
    assert raw_win._status_bar.retry.isVisibleTo(raw_win)
    assert raw_win._status_bar.save.toolTip().startswith(str(annotation))
    assert annotation.read_bytes() == original_bytes
    assert annotation.name in critical_messages[0]
    assert "read-only folder" in critical_messages[0]

    monkeypatch.setattr(os, "replace", replace)
    raw_win._status_bar.retry.click()
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)

    assert not has_unsaved_changes(raw_win)
    saved = json.loads(annotation.read_text(encoding="utf-8"))
    assert saved["imagePath"] == "located.jpg"
    assert [s["label"] for s in saved["shapes"]] == ["box"]

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


@pytest.mark.parametrize("recovery", ["retry", "save", "replaced-by-another-image"])
def test_failed_repair_write_recovers_beside_an_image_with_the_missing_name(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
    critical_messages: list[str],
    pause: bool,
    recovery: str,
) -> None:
    win = main_win(file_or_dir=str(data_path / "raw/2011_000003.jpg"))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    located_image = tmp_path / "moved" / "located.jpg"
    located_image.parent.mkdir()
    shutil.copy(data_path / "raw" / "2011_000003.jpg", located_image)
    shutil.copy(
        data_path / "raw" / "2011_000006.jpg", located_image.parent / "absent.jpg"
    )
    annotation = tmp_path / "annotation.json"
    _write_annotation_with_missing_image(path=annotation)

    replace = os.replace

    def fail_replace(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only folder")

    monkeypatch.setattr(os, "replace", fail_replace)
    _answer_dialog_and_file_chooser(
        monkeypatch=monkeypatch, locate=True, chosen_path=str(located_image)
    )
    assert win._load_file(image_or_label_path=str(annotation))
    assert has_unsaved_changes(win)
    monkeypatch.setattr(os, "replace", replace)

    if recovery == "replaced-by-another-image":
        other_image = tmp_path / "other.jpg"
        shutil.copy(data_path / "raw" / "2011_000006.jpg", other_image)
        data = json.loads(annotation.read_text(encoding="utf-8"))
        data["imagePath"] = other_image.name
        replaced = json.dumps(data)
        annotation.write_text(replaced, encoding="utf-8")

        win._status_bar.retry.click()
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)

        assert has_unsaved_changes(win)
        assert "another Image" in win._status_bar.save.toolTip()
        assert annotation.read_text(encoding="utf-8") == replaced
        win.mark_clean()
        close_or_pause(qtbot=qtbot, widget=win, pause=pause)
        return

    if recovery == "retry":
        win._status_bar.retry.click()
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    else:
        win._actions.save.trigger()

    assert not has_unsaved_changes(win), win._status_bar.save.toolTip()
    assert len(critical_messages) == 1
    saved = json.loads(annotation.read_text(encoding="utf-8"))
    assert (tmp_path / saved["imagePath"]).samefile(located_image)
    assert [s["label"] for s in saved["shapes"]] == ["box"]

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_located_image_is_not_written_when_annotation_is_invalid(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    raw_win: MainWindow,
    data_path: Path,
    tmp_path: Path,
    critical_messages: list[str],
    pause: bool,
) -> None:
    located_image = tmp_path / "located.jpg"
    shutil.copy(data_path / "raw" / "2011_000003.jpg", located_image)
    annotation = tmp_path / "annotation.json"
    original_bytes = _write_annotation_with_missing_image(
        path=annotation, points=((10.0, 10.0),)
    )
    session_before = _document.annotation(document=open_document(raw_win))

    _answer_dialog_and_file_chooser(
        monkeypatch=monkeypatch, locate=True, chosen_path=str(located_image)
    )
    assert not raw_win._load_file(image_or_label_path=str(annotation))

    assert _document.annotation(document=open_document(raw_win)) is session_before
    assert annotation.read_bytes() == original_bytes
    assert "shapes[0]" in critical_messages[0]

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def test_located_image_is_not_written_when_large_image_is_declined(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    raw_win: MainWindow,
    tmp_path: Path,
    set_allocation_limit: Callable[[int], None],
    pause: bool,
) -> None:
    size = (800, 600)
    located_image = tmp_path / "located.png"
    PIL.Image.new("RGB", size).save(located_image)
    annotation = tmp_path / "annotation.json"
    original_bytes = _write_annotation_with_missing_image(path=annotation, size=size)
    session_before = _document.annotation(document=open_document(raw_win))
    declined: list[object] = []

    def decline(**kwargs: object) -> bool:
        declined.append(kwargs["limit_mb"])
        return False

    set_allocation_limit(1)
    monkeypatch.setattr(raw_win, "_confirm_large_image_open", decline)
    _answer_dialog_and_file_chooser(
        monkeypatch=monkeypatch, locate=True, chosen_path=str(located_image)
    )
    assert not raw_win._load_file(image_or_label_path=str(annotation))

    assert declined == [1]
    assert _document.annotation(document=open_document(raw_win)) is session_before
    assert annotation.read_bytes() == original_bytes

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)
