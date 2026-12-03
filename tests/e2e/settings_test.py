from __future__ import annotations

import sys
from pathlib import Path

import pytest
from PySide6 import QtCore
from PySide6 import QtGui
from PySide6 import QtWidgets
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from labelme import _utils
from labelme._app import MainWindow
from labelme._config import _writer
from labelme._config import load_config
from labelme._core import _document
from labelme._core._yaml import safe_load
from labelme._locale import TRANSLATE_DIR
from labelme._widgets import SettingsDialog
from labelme._widgets._integer_slider import IntegerSlider
from labelme._widgets._label_list_widget import LABEL_COLOR_ROLE
from labelme._widgets._models_widget import ModelsWidget
from labelme._widgets._settings_dialog import _ColorSwatchButton
from labelme._widgets._settings_dialog import _PlainTextEdit

from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import has_unsaved_changes
from .conftest import open_document
from .conftest import show_window_and_wait_for_imagedata


def _set_flag_checked(*, win: MainWindow, name: str) -> None:
    flag_list = win._docks.flag_list
    flag_list.blockSignals(True)  # noqa: FBT003 -- Qt setter takes the flag positionally
    try:
        for i in range(flag_list.count()):
            item = flag_list.item(i)
            assert item is not None
            if item.text() == name:
                item.setCheckState(Qt.CheckState.Checked)
                return
        raise AssertionError(f"flag {name!r} not found in the dock")
    finally:
        flag_list.blockSignals(False)  # noqa: FBT003 -- Qt setter takes the flag positionally


def _open_settings_dialog(*, win: MainWindow) -> SettingsDialog:
    win._open_settings()
    dialog = win._settings_dialog
    assert dialog is not None
    return dialog


@pytest.fixture
def editable_config_file(*, tmp_path: Path) -> Path:
    config_file = tmp_path / "labelmerc.yaml"
    config_file.write_text("auto_save: true\n")
    return config_file


def test_settings_search_navigation_and_explicit_edits_persist_and_sync_menu(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path
) -> None:
    win = main_win(config_file=editable_config_file)
    dialog = _open_settings_dialog(win=win)
    qtbot.waitUntil(dialog.isActiveWindow)
    search = dialog._page._search
    assert search.hasFocus()
    qtbot.keyClick(search, Qt.Key.Key_Return)
    assert dialog.isVisible()
    qtbot.keyClicks(search, "autosave")
    qtbot.keyClick(search, Qt.Key.Key_Return)
    editor = dialog._editors[("auto_save",)]
    assert dialog._page._navigation.hasFocus()
    assert win._config["auto_save"] is True
    qtbot.mouseClick(editor, Qt.MouseButton.LeftButton)
    assert win._config["auto_save"] is False
    assert not win._actions.save_auto.isChecked()
    persisted = safe_load(stream=editable_config_file.read_text())
    assert persisted["auto_save"] is False
    qtbot.keySequence(editor, QtGui.QKeySequence.StandardKey.Find)
    assert search.selectedText() == "autosave"
    scroll_bar = dialog._page._scroll_area.verticalScrollBar()
    position = scroll_bar.value()
    search.setText("poly det")
    qtbot.keyClick(search, Qt.Key.Key_Down)
    assert scroll_bar.value() == position
    qtbot.keyClick(search, Qt.Key.Key_Return)
    slider = dialog._editors[("mask_polygonization", "detail")]
    assert dialog._page._navigation.hasFocus()
    assert win._config["mask_polygonization"]["detail"] == 60
    qtbot.mouseClick(
        slider.focusProxy(),
        Qt.MouseButton.LeftButton,
        pos=slider.focusProxy().rect().center(),
    )
    assert slider.focusProxy().hasFocus()
    detail = win._config["mask_polygonization"]["detail"]
    qtbot.keyClick(dialog.focusWidget(), Qt.Key.Key_Left)
    assert win._config["mask_polygonization"]["detail"] == detail - 1
    assert (
        safe_load(stream=editable_config_file.read_text())["mask_polygonization"][
            "detail"
        ]
        == detail - 1
    )
    dialog.close()
    reopened = _open_settings_dialog(win=win)
    assert reopened is dialog
    assert search.text() == ""


@pytest.fixture
def settings_with_label_history(
    *,
    main_win: MainWinFactory,
    editable_config_file: Path,
) -> tuple[MainWindow, SettingsDialog]:
    win = main_win(config_file=editable_config_file)
    win._label_dialog.add_label_history(label="bird")
    return win, _open_settings_dialog(win=win)


@pytest.mark.usefixtures("cached_ai_models")
def test_ai_text_model_persists_and_syncs_settings(
    *, main_win: MainWinFactory, editable_config_file: Path
) -> None:
    win = main_win(config_file=editable_config_file)
    dialog = _open_settings_dialog(win=win)
    editor = dialog._editors[("ai", "text_model")]
    assert isinstance(editor, QtWidgets.QComboBox)
    combo = win._ai_text._model_combo
    combo.setCurrentIndex(combo.findData("yoloworld:latest"))
    assert editor.currentData() == "yoloworld:latest"
    win.close()

    reopened = main_win(config_file=editable_config_file)
    assert reopened._ai_text.get_model_name() == "yoloworld:latest"
    reopened_dialog = _open_settings_dialog(win=reopened)
    reopened_editor = reopened_dialog._editors[("ai", "text_model")]
    assert isinstance(reopened_editor, QtWidgets.QComboBox)
    reopened_editor.setCurrentIndex(reopened_editor.findData("sam3:latest"))
    assert reopened._ai_text.get_model_name() == "sam3:latest"
    assert "text_model" not in safe_load(stream=editable_config_file.read_text()).get(
        "ai", {}
    )
    reopened.close()


@pytest.mark.usefixtures("cached_ai_models")
def test_startup_syncs_first_ai_model_without_rewriting_config(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    editable_config_file: Path,
    pause: bool,
) -> None:
    original_config = "ai:\n  default: EfficientSam (speed)\nauto_save: true\n"
    editable_config_file.write_text(original_config)

    win = main_win(config_file=editable_config_file)

    assert win._canvas_widgets.canvas.get_ai_model_name() == "efficientsam:10m"
    assert editable_config_file.read_text() == original_config

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_startup_applies_existing_shape_suppression_override(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    editable_config_file: Path,
    pause: bool,
) -> None:
    original_config = "ai:\n  suppress_existing_shape_matches: true\n"
    editable_config_file.write_text(original_config)

    win = main_win(config_file=editable_config_file)

    assert win._canvas_widgets.canvas._ai_suppress_existing_shape_matches is True
    assert editable_config_file.read_text() == original_config

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_settings_dialog_opens_when_editable(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path, pause: bool
) -> None:
    win = main_win(config_file=editable_config_file)

    assert win._settings_dialog is None
    win._open_settings()
    assert isinstance(win._settings_dialog, SettingsDialog)
    assert win._settings_dialog.isVisible()

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_setting_change_persists_and_applies(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path, pause: bool
) -> None:
    win = main_win(config_file=editable_config_file)

    label_dialog_before = win._label_dialog
    dialog = _open_settings_dialog(win=win)

    checkbox = dialog._editors[("display_label_popup",)]
    assert isinstance(checkbox, QtWidgets.QCheckBox)
    checkbox.setChecked(False)  # toggling applies immediately

    labels_editor = dialog._editors[("labels",)]
    assert isinstance(labels_editor, QtWidgets.QPlainTextEdit)
    labels_editor.setPlainText("cat\ndog\n\ncat\n")
    dialog.accept()  # flushes the pending label edit on close

    assert win._config["display_label_popup"] is False
    assert win._config["labels"] == ["cat", "dog"]
    assert win._label_dialog is label_dialog_before  # updated in place, not rebuilt
    unique_label_list = win._docks.unique_label_list
    assert unique_label_list.find_label_item(label="cat") is not None
    assert unique_label_list.find_label_item(label="dog") is not None

    persisted = safe_load(stream=editable_config_file.read_text())
    assert persisted["display_label_popup"] is False
    assert persisted["labels"] == ["cat", "dog"]

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_label_list_edit_opens_settings_and_follows_its_labels(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    editable_config_file: Path,
    pause: bool,
) -> None:
    win = main_win(
        file_or_dir=data_path / "annotated/2011_000003.json",
        config_file=editable_config_file,
    )
    unique_labels = win._docks.unique_label_list
    header = unique_labels.itemWidget(unique_labels.item(0))
    edit_button = header.findChild(QtWidgets.QToolButton)
    assert edit_button is not None

    qtbot.mouseClick(edit_button, Qt.MouseButton.LeftButton)

    dialog = win._settings_dialog
    assert dialog is not None and dialog.isVisible()
    labels_editor = dialog._editors[("labels",)]
    assert isinstance(labels_editor, QtWidgets.QPlainTextEdit)
    qtbot.waitUntil(labels_editor.hasFocus)
    labels_editor.setPlainText("red_triangle\ncat\n")
    dialog.accept()

    assert unique_labels.labels() == [
        "red_triangle",
        "cat",
        "amber_kite",
        "blue_block",
        "green_hexagon",
        "purple_diamond",
    ]
    color_resolver = win._canvas_widgets.canvas._color_resolver
    assert color_resolver is not None
    for label in unique_labels.labels():
        item = unique_labels.find_label_item(label=label)
        assert item is not None
        assert item.data(LABEL_COLOR_ROLE) == QtGui.QColor(*color_resolver(label))

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.usefixtures("use_widget_color_dialog")
def test_shape_color_picker_previews_and_persists_only_on_accept(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    editable_config_file: Path,
    data_path: Path,
    pause: bool,
) -> None:
    win = main_win(
        file_or_dir=data_path / "annotated/2011_000003.json",
        config_file=editable_config_file,
    )
    dialog = _open_settings_dialog(win=win)
    mode = dialog._editors[("shape_color", "mode")]
    assert isinstance(mode, QtWidgets.QComboBox)
    mode.setCurrentIndex(mode.findData("uniform"))

    swatch = dialog._editors[("shape_color", "uniform", "color")]
    assert isinstance(swatch, _ColorSwatchButton)
    expected = QtGui.QColor(12, 34, 56)
    unique_labels = win._docks.unique_label_list
    label = unique_labels.labels()[0]
    first_item = unique_labels.find_label_item(label=label)
    assert first_item is not None
    color_resolver = win._canvas_widgets.canvas._color_resolver
    assert isinstance(label, str)
    assert color_resolver is not None
    original = first_item.data(LABEL_COLOR_ROLE)
    persisted_before_pick = safe_load(stream=editable_config_file.read_text())
    preview_checks: list[tuple[bool, bool, bool, bool]] = []

    def preview_color(*, accept: bool) -> None:
        picker = next(
            widget
            for widget in QtWidgets.QApplication.topLevelWidgets()
            if isinstance(widget, QtWidgets.QColorDialog) and widget.isVisible()
        )
        picker.setCurrentColor(expected)
        QtWidgets.QApplication.processEvents()
        preview_checks.append(
            (
                all(
                    item.data(LABEL_COLOR_ROLE) == expected
                    for label in unique_labels.labels()
                    if (item := unique_labels.find_label_item(label=label))
                ),
                all(
                    item.data(LABEL_COLOR_ROLE) == expected
                    for item in win._docks.label_list
                ),
                color_resolver(label) == (12, 34, 56),
                safe_load(stream=editable_config_file.read_text())
                == persisted_before_pick,
            )
        )
        if accept:
            picker.accept()
        else:
            picker.reject()

    QtCore.QTimer.singleShot(50, lambda: preview_color(accept=False))
    swatch.click()

    assert preview_checks == [(True, True, True, True)]
    assert first_item.data(LABEL_COLOR_ROLE) == original
    assert safe_load(stream=editable_config_file.read_text()) == persisted_before_pick

    QtCore.QTimer.singleShot(50, lambda: preview_color(accept=True))
    swatch.click()

    assert preview_checks == [(True, True, True, True)] * 2
    persisted = safe_load(stream=editable_config_file.read_text())
    assert persisted["shape_color"] == {
        "mode": "uniform",
        "uniform": {"color": [12, 34, 56]},
    }

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_show_labels_toggle_applies_to_canvas(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path, pause: bool
) -> None:
    win = main_win(config_file=editable_config_file)
    canvas = win._canvas_widgets.canvas
    assert canvas._show_labels is False

    dialog = _open_settings_dialog(win=win)
    checkbox = dialog._editors[("shape", "show_labels")]
    assert isinstance(checkbox, QtWidgets.QCheckBox)
    checkbox.setChecked(True)  # toggling applies immediately, without restart
    dialog.accept()

    assert win._config["shape"]["show_labels"] is True
    assert canvas._show_labels is True
    assert (
        safe_load(stream=editable_config_file.read_text())["shape"]["show_labels"]
        is True
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_existing_shape_suppression_toggle_applies_to_canvas(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    editable_config_file: Path,
    pause: bool,
) -> None:
    win = main_win(config_file=editable_config_file)
    canvas = win._canvas_widgets.canvas
    assert canvas._ai_suppress_existing_shape_matches is False

    dialog = _open_settings_dialog(win=win)
    checkbox = dialog._editors[("ai", "suppress_existing_shape_matches")]
    assert isinstance(checkbox, QtWidgets.QCheckBox)
    checkbox.setChecked(True)

    assert win._config["ai"]["suppress_existing_shape_matches"] is True
    assert canvas._ai_suppress_existing_shape_matches is True
    assert (
        safe_load(stream=editable_config_file.read_text())["ai"][
            "suppress_existing_shape_matches"
        ]
        is True
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_label_edit_preserves_label_history(
    *,
    settings_with_label_history: tuple[MainWindow, SettingsDialog],
    qtbot: QtBot,
    pause: bool,
) -> None:
    win, dialog = settings_with_label_history
    old_label_dialog = win._label_dialog

    labels_editor = dialog._editors[("labels",)]
    assert isinstance(labels_editor, QtWidgets.QPlainTextEdit)
    labels_editor.setPlainText("cat\ndog")
    dialog.accept()

    assert win._label_dialog is old_label_dialog  # updated in place, not rebuilt
    label_list = win._label_dialog.label_list
    labels = {label_list.item(i).text() for i in range(label_list.count())}
    assert labels == {"bird", "cat", "dog"}  # history kept, new labels added

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_flags_setting_refreshes_flag_dock_live(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path, pause: bool
) -> None:
    win = main_win(config_file=editable_config_file)

    dialog = _open_settings_dialog(win=win)
    flags_editor = dialog._editors[("flags",)]
    assert isinstance(flags_editor, _PlainTextEdit)

    flags_editor.setPlainText("occluded\ntruncated")
    flags_editor.commit()

    # The flag dock reflects the edit immediately, without navigating images.
    assert win._config["flags"] == ["occluded", "truncated"]
    assert win._read_flag_dock_states() == {"occluded": False, "truncated": False}
    assert not has_unsaved_changes(win)

    _set_flag_checked(win=win, name="occluded")
    flags_editor.setPlainText("occluded\ntruncated\nblurry")
    flags_editor.commit()

    states = win._read_flag_dock_states()
    # The new "blurry" flag appears unchecked while "occluded" stays checked.
    assert states == {"occluded": True, "truncated": False, "blurry": False}

    flags_editor.setPlainText("blurry\ntruncated")
    flags_editor.commit()
    assert list(win._read_flag_dock_states().items()) == [
        ("blurry", False),
        ("truncated", False),
        ("occluded", True),
    ]
    assert not has_unsaved_changes(win)

    flags_editor.setPlainText("")
    flags_editor.commit()
    assert list(win._read_flag_dock_states().items()) == [
        ("blurry", False),
        ("truncated", False),
        ("occluded", True),
    ]
    assert not has_unsaved_changes(win)

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_a_flag_added_in_settings_joins_the_open_annotation(
    *, main_win: MainWinFactory, qtbot: QtBot, data_path: Path, tmp_path: Path
) -> None:
    config_file = tmp_path / "labelmerc.yaml"
    config_file.write_text("auto_save: false\nflags: [occluded]\n")
    label_file = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(label_file), config_file=config_file)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    flags_editor = _open_settings_dialog(win=win)._editors[("flags",)]
    assert isinstance(flags_editor, _PlainTextEdit)

    flags_editor.setPlainText("occluded\nblurry")
    flags_editor.commit()

    assert not has_unsaved_changes(win)
    assert (
        _document.annotation(document=open_document(win)).flags
        == win._read_flag_dock_states()
    )
    assert win._read_flag_dock_states() == {"occluded": False, "blurry": False}


def test_clearing_labels_is_rejected_when_validate_label_is_exact(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    editable_config_file: Path,
    pause: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editable_config_file.write_text("labels: [cat]\nvalidate_label: exact\n")
    win = main_win(config_file=editable_config_file)

    warned: list[str] = []
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "warning",
        lambda *args, **_kwargs: warned.append(args[2]),
    )

    dialog = _open_settings_dialog(win=win)

    labels_editor = dialog._editors[("labels",)]
    assert isinstance(labels_editor, QtWidgets.QPlainTextEdit)
    labels_editor.setPlainText("")
    dialog.accept()

    validate_combo = dialog._editors[("validate_label",)]
    assert isinstance(validate_combo, QtWidgets.QComboBox)
    assert warned == [
        (
            "Predefined labels cannot be empty while Label validation is set to "
            "exact. Disable exact validation first."
        )
    ]
    assert labels_editor.toPlainText() == "cat"
    assert validate_combo.currentData() == "exact"
    assert win._config["labels"] == ["cat"]
    assert win._config["validate_label"] == "exact"

    persisted = safe_load(stream=editable_config_file.read_text())
    assert persisted["labels"] == ["cat"]
    assert persisted["validate_label"] == "exact"

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.usefixtures("cached_ai_models")
def test_setting_controls_revert_when_write_fails(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    tmp_path: Path,
    pause: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "labelmerc.yaml"
    config_file.write_text("display_label_popup: true\n")
    win = main_win(config_file=config_file)

    warned: list[object] = []
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "warning",
        lambda *args, **_kwargs: warned.append(args[2]),
    )

    dialog = _open_settings_dialog(win=win)
    checkbox = dialog._editors[("display_label_popup",)]
    assert isinstance(checkbox, QtWidgets.QCheckBox)
    assert checkbox.isChecked()
    auto_save_editor = dialog._editors[("auto_save",)]
    assert isinstance(auto_save_editor, QtWidgets.QCheckBox)
    assert auto_save_editor.isChecked()
    ai_editor = dialog._editors[("ai", "default")]
    assert isinstance(ai_editor, QtWidgets.QComboBox)
    ai_dock = win._ai_annotation._model_combo
    assert ai_dock.currentText() == "SAM 2 Base+"

    # Refuse the save at the boundary a read-only config directory would;
    # injecting the failure keeps it reachable on Windows and as root, where
    # a read-only directory does not block writes.
    def _refuse_write(*, config_file: Path, **_kwargs: object) -> None:
        raise PermissionError(f"injected write failure: {config_file}")

    monkeypatch.setattr(_writer, "_atomic_write", _refuse_write)
    checkbox.setChecked(False)
    win._actions.save_auto.trigger()
    ai_dock.setCurrentIndex(ai_dock.findText("EfficientSAM Tiny"))

    assert len(warned) == 3
    assert checkbox.isChecked()  # editor reverted to the last-saved value
    assert win._actions.save_auto.isChecked()
    assert auto_save_editor.isChecked()
    assert ai_dock.currentText() == "SAM 2 Base+"
    assert ai_editor.currentData() == "sam2:latest"
    assert win._canvas_widgets.canvas.get_ai_model_name() == "sam2:latest"
    assert win._config["display_label_popup"] is True
    assert win._config["auto_save"] is True
    assert win._config["ai"]["default"] == "sam2:latest"
    assert safe_load(stream=config_file.read_text()) == {"display_label_popup": True}

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_settings_dialog_is_deleted_when_opening_text_editor(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    editable_config_file: Path,
    pause: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(config_file=editable_config_file)
    dialog = _open_settings_dialog(win=win)

    deleted: list[bool] = []
    dialog.destroyed.connect(lambda: deleted.append(True))
    monkeypatch.setattr("labelme._app.subprocess.Popen", lambda *_args, **_kwargs: None)

    win._open_config_file()

    assert win._settings_dialog is None
    qtbot.waitUntil(lambda: bool(deleted))

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_model_management_available_with_cli_overrides(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path, pause: bool
) -> None:
    win = main_win(
        config_file=editable_config_file, config_overrides={"labels": ["bird"]}
    )

    assert win._config_overrides
    win._open_settings()
    dialog = win._settings_dialog
    assert dialog is not None
    assert not dialog._editors[("auto_save",)].isEnabled()
    win._open_models()
    models_dialog = win._models_dialog
    assert models_dialog is not None
    models = models_dialog.findChild(ModelsWidget)
    assert models is not None and models.isEnabled()

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_keep_prev_dialog_toggle_checks_menu_action(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path, pause: bool
) -> None:
    win = main_win(config_file=editable_config_file)
    assert not win._actions.toggle_keep_prev_mode.isChecked()

    dialog = _open_settings_dialog(win=win)
    checkbox = dialog._editors[("keep_prev",)]
    assert isinstance(checkbox, QtWidgets.QCheckBox)
    checkbox.setChecked(True)

    assert win._actions.toggle_keep_prev_mode.isChecked()
    assert win._config["keep_prev"] is True
    assert safe_load(stream=editable_config_file.read_text())["keep_prev"] is True

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize(
    ("action_name", "key_path"),
    [
        ("save_auto", ("auto_save",)),
        ("save_with_image_data", ("with_image_data",)),
        ("toggle_keep_prev_mode", ("keep_prev",)),
        ("keep_prev_zoom", ("keep_prev_scale",)),
        (
            "toggle_keep_prev_brightness_contrast",
            ("keep_prev_brightness_contrast",),
        ),
        ("fill_drawing", ("canvas", "fill_drawing")),
    ],
)
def test_menu_toggle_persists_and_syncs_settings_dialog(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    editable_config_file: Path,
    pause: bool,
    action_name: str,
    key_path: tuple[str, ...],
) -> None:
    win = main_win(config_file=editable_config_file)
    dialog = _open_settings_dialog(win=win)
    editor = dialog._editors[key_path]
    assert isinstance(editor, QtWidgets.QCheckBox)

    action = getattr(win._actions, action_name)
    expected = not action.isChecked()
    action.trigger()

    config_value = win._config
    persisted_value = safe_load(stream=editable_config_file.read_text())
    for key in key_path:
        config_value = config_value[key]
        persisted_value = persisted_value[key]
    assert config_value is expected
    assert persisted_value is expected
    assert editor.isChecked() is expected

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize(
    ("action_name", "key"),
    [
        ("keep_prev_zoom", "keep_prev_scale"),
        ("toggle_keep_prev_brightness_contrast", "keep_prev_brightness_contrast"),
    ],
)
def test_keep_previous_menu_toggle_survives_restart(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    editable_config_file: Path,
    pause: bool,
    action_name: str,
    key: str,
) -> None:
    win = main_win(config_file=editable_config_file)
    assert win._config[key] is False
    assert not getattr(win._actions, action_name).isChecked()

    for expected in (True, False):
        getattr(win._actions, action_name).trigger()
        assert win._config[key] is expected
        persisted = safe_load(stream=editable_config_file.read_text())
        if expected:
            assert persisted[key] is True
        else:
            # Returning to the default removes the sparse Override; a new
            # window must then recover False from the Default Config.
            assert key not in persisted
        assert persisted["auto_save"] is True
        assert win.close()

        win = main_win(config_file=editable_config_file)
        assert win._config[key] is expected
        assert getattr(win._actions, action_name).isChecked() is expected
        dialog = _open_settings_dialog(win=win)
        editor = dialog._editors[(key,)]
        assert isinstance(editor, QtWidgets.QCheckBox)
        assert editor.isChecked() is expected
        dialog.close()

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_fill_drawing_dialog_toggle_applies_to_canvas(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path, pause: bool
) -> None:
    win = main_win(config_file=editable_config_file)
    canvas = win._canvas_widgets.canvas
    assert canvas._fill_drawing

    dialog = _open_settings_dialog(win=win)
    checkbox = dialog._editors[("canvas", "fill_drawing")]
    assert isinstance(checkbox, QtWidgets.QCheckBox)
    checkbox.setChecked(False)

    assert not canvas._fill_drawing
    assert not win._actions.fill_drawing.isChecked()
    assert (
        safe_load(stream=editable_config_file.read_text())["canvas"]["fill_drawing"]
        is False
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_fill_drawing_menu_toggle_applies_with_cli_overrides(
    *, main_win: MainWinFactory, qtbot: QtBot, pause: bool
) -> None:
    win = main_win(config_overrides={"canvas": {"fill_drawing": True}})
    canvas = win._canvas_widgets.canvas
    assert canvas._fill_drawing

    win._actions.fill_drawing.trigger()

    assert win._config["canvas"]["fill_drawing"] is False
    assert canvas._fill_drawing is False

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_sort_labels_dialog_toggle_rebuilds_label_dialog(
    *,
    settings_with_label_history: tuple[MainWindow, SettingsDialog],
    qtbot: QtBot,
    editable_config_file: Path,
    pause: bool,
) -> None:
    win, dialog = settings_with_label_history
    assert win._config["sort_labels"] is True
    old_label_dialog = win._label_dialog
    old_label_dialog.remember_label(label="bird")
    deleted: list[bool] = []
    old_label_dialog.destroyed.connect(lambda: deleted.append(True))

    checkbox = dialog._editors[("sort_labels",)]
    assert isinstance(checkbox, QtWidgets.QCheckBox)
    assert checkbox.isChecked()
    checkbox.setChecked(False)

    assert win._config["sort_labels"] is False
    # sort_labels is only read at LabelDialog construction, so the live-apply
    # rebuilds the dialog instead of updating it in place.
    assert win._label_dialog is not old_label_dialog
    assert win._label_dialog._sort_labels is False
    assert win._label_dialog.label_history == ["bird"]
    assert win._label_dialog.last_label == "bird"
    assert safe_load(stream=editable_config_file.read_text())["sort_labels"] is False
    qtbot.waitUntil(lambda: bool(deleted))

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_show_label_text_field_dialog_toggle_rebuilds_label_dialog(
    *,
    settings_with_label_history: tuple[MainWindow, SettingsDialog],
    qtbot: QtBot,
    editable_config_file: Path,
    pause: bool,
) -> None:
    win, dialog = settings_with_label_history
    assert win._label_dialog.edit.parent() is not None

    checkbox = dialog._editors[("show_label_text_field",)]
    assert isinstance(checkbox, QtWidgets.QCheckBox)
    assert checkbox.isChecked()
    checkbox.setChecked(False)

    assert win._config["show_label_text_field"] is False
    assert win._label_dialog.edit.parent() is None
    assert win._label_dialog.label_history == ["bird"]
    assert (
        safe_load(stream=editable_config_file.read_text())["show_label_text_field"]
        is False
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_label_completion_dialog_change_rebuilds_label_dialog(
    *,
    settings_with_label_history: tuple[MainWindow, SettingsDialog],
    qtbot: QtBot,
    editable_config_file: Path,
    pause: bool,
) -> None:
    win, dialog = settings_with_label_history
    assert win._config["label_completion"] == "startswith"

    combo = dialog._editors[("label_completion",)]
    assert isinstance(combo, QtWidgets.QComboBox)
    combo.setCurrentIndex(combo.findData("contains"))

    assert win._config["label_completion"] == "contains"
    completer = win._label_dialog.edit.completer()
    assert completer is not None
    assert completer.filterMode() == Qt.MatchFlag.MatchContains
    assert (
        completer.completionMode()
        == QtWidgets.QCompleter.CompletionMode.PopupCompletion
    )
    assert win._label_dialog.label_history == ["bird"]
    assert (
        safe_load(stream=editable_config_file.read_text())["label_completion"]
        == "contains"
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.usefixtures("cached_ai_models")
def test_ai_default_dialog_change_syncs_dock_combo(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path, pause: bool
) -> None:
    win = main_win(config_file=editable_config_file)
    assert win._config["ai"]["default"] == "sam2:latest"
    dock_combo = win._ai_annotation._model_combo
    assert dock_combo.currentText() == "SAM 2 Base+"

    dialog = _open_settings_dialog(win=win)
    combo = dialog._editors[("ai", "default")]
    assert isinstance(combo, QtWidgets.QComboBox)
    combo.setCurrentIndex(combo.findData("efficientsam:10m"))

    assert win._config["ai"]["default"] == "efficientsam:10m"
    assert dock_combo.currentText() == "EfficientSAM Tiny"
    assert win._canvas_widgets.canvas.get_ai_model_name() == "efficientsam:10m"
    assert (
        safe_load(stream=editable_config_file.read_text())["ai"]["default"]
        == "efficientsam:10m"
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.usefixtures("cached_ai_models")
def test_ai_dock_change_persists_and_syncs_settings_dialog(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path, pause: bool
) -> None:
    win = main_win(config_file=editable_config_file)
    dialog = _open_settings_dialog(win=win)
    settings_combo = dialog._editors[("ai", "default")]
    assert isinstance(settings_combo, QtWidgets.QComboBox)

    dock_combo = win._ai_annotation._model_combo
    dock_combo.setCurrentIndex(dock_combo.findText("EfficientSAM Tiny"))

    assert win._config["ai"]["default"] == "efficientsam:10m"
    assert settings_combo.currentData() == "efficientsam:10m"
    assert win._canvas_widgets.canvas.get_ai_model_name() == "efficientsam:10m"
    assert (
        safe_load(stream=editable_config_file.read_text())["ai"]["default"]
        == "efficientsam:10m"
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_polygon_detail_popover_and_settings_stay_in_sync(
    *, main_win: MainWinFactory, qtbot: QtBot, editable_config_file: Path, pause: bool
) -> None:
    win = main_win(config_file=editable_config_file)
    dialog = _open_settings_dialog(win=win)
    settings_slider = dialog._editors[("mask_polygonization", "detail")]
    assert isinstance(settings_slider, IntegerSlider)

    toolbar_slider = win._ai_annotation._polygon_detail_slider
    toolbar_slider.set_value(value=40)

    assert win._config["mask_polygonization"]["detail"] == 40
    assert settings_slider.value == 40
    assert win._canvas_widgets.canvas._ai_assist_session.polygon_detail == 40
    persisted = safe_load(stream=editable_config_file.read_text())
    assert persisted["mask_polygonization"]["detail"] == 40

    settings_slider.set_value(value=70)

    assert toolbar_slider.value == 70
    assert win._canvas_widgets.canvas._ai_assist_session.polygon_detail == 70

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_color_theme_setting_applies_live_and_persists(
    *,
    main_win: MainWinFactory,
    editable_config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(config_file=editable_config_file)
    dialog = _open_settings_dialog(win=win)
    combo = dialog._editors[("color_theme",)]
    assert isinstance(combo, QtWidgets.QComboBox)
    applied: list[str] = []

    def record_theme(*, theme: str) -> None:
        # The theme must already be persisted when it reaches the live app.
        persisted = safe_load(stream=editable_config_file.read_text())
        assert persisted["color_theme"] == theme
        applied.append(theme)

    # Offscreen Qt may ignore a color-scheme change, so record the call instead
    # of reading the palette back.
    monkeypatch.setattr(_utils, "apply_color_theme", record_theme)
    for theme in ("dark", "light"):
        combo.setCurrentIndex(combo.findData(theme))
    assert applied == ["dark", "light"]
    dialog.close()


def test_out_of_bounds_setting_applies_live_and_persists(
    *, main_win: MainWinFactory, editable_config_file: Path
) -> None:
    win = main_win(config_file=editable_config_file)
    canvas = win._canvas_widgets.canvas
    dialog = _open_settings_dialog(win=win)
    checkbox = dialog._editors[("canvas", "allow_out_of_bounds_points")]
    assert isinstance(checkbox, QtWidgets.QCheckBox)
    assert canvas._allow_out_of_bounds_points is False
    for enabled in (True, False):
        checkbox.setChecked(enabled)
        assert canvas._allow_out_of_bounds_points is enabled
        # Returning to the default prunes the override, so reload the file
        # instead of reading the raw YAML.
        persisted = load_config(config_file=editable_config_file, config_overrides={})
        assert persisted["canvas"]["allow_out_of_bounds_points"] is enabled
    dialog.close()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="offscreen Qt on Windows has no system font, so its text widths are a "
    "fallback font's",
)
@pytest.mark.parametrize(
    "language", sorted(path.stem for path in TRANSLATE_DIR.glob("*.qm"))
)
def test_settings_sections_fit_without_eliding(
    *, main_win: MainWinFactory, language: str
) -> None:
    win = main_win(config_overrides={"language": language})
    win._open_settings()
    dialog = win._settings_dialog
    assert dialog is not None
    navigation = dialog.findChild(QtWidgets.QListWidget)
    assert navigation is not None
    for row in range(navigation.count()):
        width = navigation.sizeHintForIndex(navigation.model().index(row, 0)).width()
        assert width <= navigation.viewport().width(), navigation.item(row).text()
    dialog.close()
