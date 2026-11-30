from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import osam
import pytest
from PySide6 import QtCore
from PySide6 import QtGui
from PySide6 import QtWidgets
from pytestqt.qtbot import QtBot

from labelme._core._shape import Shape
from labelme._core._yaml import safe_load
from labelme._widgets._models_widget import ModelsWidget

from ..conftest import DOWNLOAD_START_TIMEOUT_MS
from ..conftest import set_model_blobs
from .conftest import MainWinFactory


def test_recommended_models_are_explained_before_all_models(
    *, main_win: MainWinFactory
) -> None:
    win = main_win()
    win._open_models()
    dialog = win._models_dialog
    assert dialog is not None
    models = dialog.findChild(ModelsWidget)
    assert models is not None
    layout = models.layout()
    assert layout is not None

    headings = {
        label.text(): label
        for label in models.findChildren(QtWidgets.QLabel)
        if label.text() in {"Recommended", "All models"}
    }
    assert set(headings) == {"Recommended", "All models"}
    sam2_row = models._rows["sam2:latest"][0].parentWidget()
    sam3_row = models._rows["sam3:latest"][0].parentWidget()
    efficient_sam_row = models._rows["efficientsam:10m"][0].parentWidget()
    assert sam2_row is not None
    assert sam3_row is not None
    assert efficient_sam_row is not None
    assert (
        layout.indexOf(headings["Recommended"])
        < layout.indexOf(sam2_row)
        < layout.indexOf(sam3_row)
        < layout.indexOf(headings["All models"])
        < layout.indexOf(efficient_sam_row)
    )
    labels = {label.text() for label in models.findChildren(QtWidgets.QLabel)}
    assert "Best balance of speed and quality for point and box prompts." in labels
    assert "Best for text prompts and finding multiple objects." in labels


def test_download_does_not_select_and_delete_clears_both_sam3_choices(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    download_server: tuple[str, list[str], threading.Event],
) -> None:
    origin, requests, release = download_server
    name = "sam3:latest"
    blob = osam.types.Blob(
        url=origin + "/slow", hash="sha256:" + hashlib.sha256(b"weights").hexdigest()
    )
    set_model_blobs(monkeypatch=monkeypatch, name=name, blobs={"model": blob})
    config = tmp_path / "config.yaml"
    config.write_text("ai:\n  default: sam3:latest\n  text_model: sam3:latest\n")
    win = main_win(config_file=config)
    assist = win._ai_annotation._model_combo
    text = win._ai_text._model_combo
    for picker, display in ((assist, "SAM 3"), (text, "SAM 3")):
        assert picker.currentIndex() == -1
        assert picker.findData(name) >= 0
        assert picker.placeholderText() == display
        assert picker.toolTip() == f"Unavailable: {display}"
    assert not requests
    assert win._config["ai"]["text_model"] == name

    assist.setCurrentIndex(assist.findData("manage"))
    dialog = win._models_dialog
    assert dialog is not None
    models = dialog.findChild(ModelsWidget)
    assert models is not None
    models._rows[name][1].click()
    qtbot.waitUntil(lambda: requests == ["/slow"], timeout=DOWNLOAD_START_TIMEOUT_MS)
    dialog.close()
    assert win._model_manager.active == name
    release.set()
    qtbot.waitUntil(
        lambda: win._model_manager.get_state(model_name=name) == "downloaded"
    )
    # The remembered choice is restored without running inference.
    assert assist.currentData() == text.currentData() == name
    assert win._osam_worker._client is None
    assert win._canvas_widgets.canvas.get_ai_model_name() == name
    assert win._ai_text.get_model_name() == name

    monkeypatch.setattr(ModelsWidget, "_confirm_delete", lambda *_args, **_kwargs: True)
    canvas = win._canvas_widgets.canvas
    canvas.load_shapes(shapes=[Shape(label="cat")])
    # An open Settings dialog shows the cleared choices without reopening.
    win._open_settings()
    settings = win._settings_dialog
    assert settings is not None
    win._open_models()
    models._rows[name][2].click()
    qtbot.waitUntil(lambda: not Path(blob.path).exists())
    for key in ("default", "text_model"):
        editor = settings._editors[("ai", key)]
        assert isinstance(editor, QtWidgets.QComboBox)
        assert editor.currentData() is None
        assert editor.currentText() == "(none)"
    assert win._ai_text.get_model_name() == ""
    assert win._canvas_widgets.canvas.get_ai_model_name() == ""
    assert safe_load(stream=config.read_text())["ai"] == {
        "default": None,
        "text_model": None,
    }
    assert [shape.label for shape in canvas.shapes] == ["cat"]
    win.close()
    reopened = main_win(config_file=config)
    assert reopened._ai_text.get_model_name() == ""
    assert reopened._ai_annotation.current_model_id == ""
    assert requests == ["/slow"]


def test_delete_unloads_the_model_first(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    tmp_path: Path,
    session_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(session_home))
    monkeypatch.setenv("USERPROFILE", str(session_home))
    name = "sam3:latest"
    content = b"weights"
    blob = osam.types.Blob(
        url="https://example.invalid/local.onnx",
        hash="sha256:" + hashlib.sha256(content).hexdigest(),
    )
    Path(blob.path).parent.mkdir(parents=True, exist_ok=True)
    Path(blob.path).write_bytes(content)
    set_model_blobs(monkeypatch=monkeypatch, name=name, blobs={"model": blob})
    config = tmp_path / "config.yaml"
    config.write_text("ai:\n  default: sam3:latest\n  text_model: sam3:latest\n")
    win = main_win(config_file=config)
    canvas = win._canvas_widgets.canvas
    canvas.load_shapes(shapes=[Shape(label="cat")])

    # The worker's server holds the model's files open, so it unloads the
    # model before they go.
    unloaded: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        win._osam_worker,
        "_unload",
        lambda *, model_name: (
            unloaded.append((model_name, Path(blob.path).exists())),
            win._osam_worker.unloaded.emit(model_name),
        ),
    )

    monkeypatch.setattr(ModelsWidget, "_confirm_delete", lambda *_args, **_kwargs: True)
    win._open_models()
    dialog = win._models_dialog
    assert dialog is not None
    models = dialog.findChild(ModelsWidget)
    assert models is not None
    models._rows[name][2].click()

    qtbot.waitUntil(lambda: not Path(blob.path).exists())
    assert unloaded == [(name, True)]
    assert win._ai_text.get_model_name() == ""
    assert canvas.get_ai_model_name() == ""
    assert [shape.label for shape in canvas.shapes] == ["cat"]
    win.close()
    reopened = main_win(config_file=config)
    assert reopened._ai_text.get_model_name() == ""
    assert reopened._ai_annotation.current_model_id == ""
    assert not Path(blob.path).exists()


def test_file_menu_opens_models_outside_settings_and_tabs_into_controls(
    *, main_win: MainWinFactory, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    win = main_win()
    list_models = osam.Client.list
    catalog_reads = 0

    def count_catalog_reads(client: osam.Client) -> list[osam.types.ModelInfo]:
        nonlocal catalog_reads
        catalog_reads += 1
        return list_models(client)

    monkeypatch.setattr(osam.Client, "list", count_catalog_reads)
    action = next(
        action for action in win._menus.file.actions() if action.text() == "AI Models…"
    )
    action.trigger()
    assert catalog_reads == 1
    dialog = win._models_dialog
    assert dialog is not None
    assert win._settings_dialog is None
    qtbot.waitUntil(dialog.isActiveWindow)
    qtbot.keyClick(dialog, QtCore.Qt.Key.Key_Tab)
    models = dialog.findChild(ModelsWidget)
    assert models is not None
    focused = dialog.focusWidget()
    assert focused is not None and models.isAncestorOf(focused)
    viewport = dialog._scroll_area.viewport()
    assert viewport.rect().contains(focused.mapTo(viewport, focused.rect().center()))
    dialog.close()
    action.trigger()
    assert catalog_reads == 2


def test_failed_download_keeps_retry_visible_and_details_accessible(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    download_server: tuple[str, list[str], threading.Event],
) -> None:
    origin, _, _ = download_server
    name = "efficientsam:10m"
    blob = osam.types.Blob(
        url=origin + "/bad", hash="sha256:" + hashlib.sha256(b"weights").hexdigest()
    )
    set_model_blobs(monkeypatch=monkeypatch, name=name, blobs={"model": blob})
    win = main_win()
    win._open_models()
    dialog = win._models_dialog
    assert dialog is not None
    models = dialog.findChild(ModelsWidget)
    assert models is not None
    status, download, _, details = models._rows[name]
    # Large platform fonts can already require scrolling on the offscreen display.
    QtWidgets.QApplication.processEvents()
    initial_scroll_maximum = dialog._scroll_area.horizontalScrollBar().maximum()
    download.click()
    qtbot.waitUntil(
        lambda: win._model_manager.get_state(model_name=name) == "failed",
        timeout=20_000,
    )
    assert status.text() == "Failed"
    assert download.text() == "Retry"
    assert download.accessibleName() == "Retry EfficientSAM Tiny"
    QtWidgets.QApplication.processEvents()
    assert dialog._scroll_area.horizontalScrollBar().maximum() == initial_scroll_maximum
    assert details.isVisible()

    messages = []

    def inspect_details(message: QtWidgets.QMessageBox) -> int:
        messages.append(message.detailedText())
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", inspect_details)
    details.click()
    assert messages == [win._model_manager.errors[name]]
    download.click()
    assert download.text() == "Cancel"
    assert not details.isVisible()
    download.click()
    qtbot.waitUntil(lambda: win._model_manager._pull is None)


def test_model_links_follow_live_theme_contrast(
    *, main_win: MainWinFactory, qtbot: QtBot
) -> None:
    win = main_win()
    win._open_models()
    dialog = win._models_dialog
    assert dialog is not None
    models = dialog.findChild(ModelsWidget)
    assert models is not None
    link = next(
        label
        for label in models.findChildren(QtWidgets.QLabel)
        if label.openExternalLinks()
    )
    # Subpixel antialiasing adds colored fringes even to neutral text on Linux.
    font = link.font()
    font.setStyleStrategy(QtGui.QFont.StyleStrategy.NoSubpixelAntialias)
    link.setFont(font)
    qtbot.waitUntil(dialog.isActiveWindow)
    for foreground, background in (("white", "black"), ("black", "white")):
        palette = dialog.palette()
        palette.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor(foreground))
        palette.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(background))
        dialog.setPalette(palette)
        image = link.grab().toImage()
        for x in range(image.width()):
            for y in range(image.height()):
                color = image.pixelColor(x, y)
                assert color.red() == color.green() == color.blue()
        assert (
            link.textInteractionFlags()
            & QtCore.Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        )


def test_picker_downloads_and_selects_a_missing_model_in_place(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    download_server: tuple[str, list[str], threading.Event],
) -> None:
    origin, requests, release = download_server
    name = "sam2:small"
    blob = osam.types.Blob(
        url=origin + "/slow", hash="sha256:" + hashlib.sha256(b"weights").hexdigest()
    )
    set_model_blobs(monkeypatch=monkeypatch, name=name, blobs={"model": blob})
    config = tmp_path / "config.yaml"
    config.write_text("ai:\n  default: sam2:latest\n")
    win = main_win(config_file=config)
    picker = win._ai_annotation._model_combo
    header = picker.findText("Download and use")
    assert 0 <= header < picker.findData(name) < picker.findData("manage")

    picker.setCurrentIndex(picker.findData(name))
    assert safe_load(stream=config.read_text())["ai"]["default"] == name
    qtbot.waitUntil(lambda: requests == ["/slow"], timeout=DOWNLOAD_START_TIMEOUT_MS)
    assert picker.currentIndex() == -1
    assert picker.placeholderText() == "SAM 2 Small"
    assert picker.toolTip() == "Downloading: SAM 2 Small"
    assert win._models_dialog is None
    release.set()
    qtbot.waitUntil(lambda: picker.currentData() == name)
    assert win._canvas_widgets.canvas.get_ai_model_name() == name


def test_picker_asks_before_downloading_sam3_and_cancel_keeps_setting(
    *, main_win: MainWinFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    win = main_win()
    shown: list[str] = []

    def cancel(message: QtWidgets.QMessageBox) -> int:
        shown.append(message.text())
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", cancel)
    text_model = win._config["ai"]["text_model"]
    picker = win._ai_text._model_combo
    picker.setCurrentIndex(picker.findData("sam3:latest"))

    assert len(shown) == 1 and "SAM License" in shown[0]
    assert win._config["ai"]["text_model"] == text_model
    assert win._model_manager.get_state(model_name="sam3:latest") == "missing"
