from __future__ import annotations

import dataclasses
import json
import os
import shutil
from pathlib import Path

import pytest
from PySide6 import QtGui
from PySide6 import QtWidgets
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from labelme._app import ANNOTATION_FOLDERS_KEY
from labelme._app import MainWindow
from labelme._core import _label_path

from .conftest import MainWinFactory
from .conftest import draw_and_commit_polygon
from .conftest import mark_saved
from .conftest import open_document
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata


def _choose_folder(*, monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getExistingDirectory",
        lambda *_args, **_kwargs: str(folder),
    )


def test_annotation_folder_is_restored_for_opened_folder(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    images = data_path / "raw"
    annotation_folder = tmp_path / "annotations"
    annotation_folder.mkdir()
    _choose_folder(monkeypatch=monkeypatch, folder=annotation_folder)

    first = main_win(file_or_dir=images)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=first)
    first.prompt_output_dir()
    assert first._opened_folder.output_dir == annotation_folder
    first.close()

    reopened = main_win(file_or_dir=images)
    assert reopened._opened_folder.output_dir == annotation_folder
    reopened.close()

    # Opening an image opens its folder, so the same entry applies.
    image = main_win(file_or_dir=images / "2011_000003.jpg")
    assert image._opened_folder.output_dir == annotation_folder

    # A folder without an entry keeps annotation files next to its images.
    image._load_from_file_or_dir(file_or_dir=str(data_path / "annotated"))
    assert image._opened_folder.output_dir is None


def test_cli_output_wins_and_is_remembered(
    *,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
) -> None:
    images = data_path / "raw"
    remembered = tmp_path / "remembered"
    remembered.mkdir()
    cli = tmp_path / "cli"
    cli.mkdir()

    first = main_win(file_or_dir=images)
    first._window_state.setValue(ANNOTATION_FOLDERS_KEY, {str(images): str(remembered)})
    first.close()

    win = main_win(file_or_dir=images, output_dir=cli)
    assert win._opened_folder.output_dir == cli
    win.close()

    reopened = main_win(file_or_dir=images)
    assert reopened._opened_folder.output_dir == cli


def test_cli_output_that_does_not_exist_yet_is_used(
    *,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
) -> None:
    cli = tmp_path / "new" / "annotations"

    win = main_win(file_or_dir=data_path / "raw", output_dir=cli)
    assert win._opened_folder.output_dir == cli
    assert cli.is_dir()


def test_missing_annotation_folder_falls_back_next_to_images(
    *,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
) -> None:
    images = data_path / "raw"
    missing = tmp_path / "unmounted"

    first = main_win()
    first._window_state.setValue(ANNOTATION_FOLDERS_KEY, {str(images): str(missing)})
    first.close()

    win = main_win(file_or_dir=images)
    assert win._opened_folder.output_dir is None
    assert win.statusBar().currentMessage() == f"Annotation Folder not found: {missing}"
    # The entry stays so the folder is used again once it is back.
    assert win._window_state.value(ANNOTATION_FOLDERS_KEY) == {
        str(images): str(missing)
    }


def test_annotation_folder_menu_needs_an_opened_folder(
    *,
    main_win: MainWinFactory,
    data_path: Path,
) -> None:
    win = main_win()
    change = win._actions.change_output_dir
    footer = win._docks.annotation_folder_footer
    assert not change.isEnabled()
    assert not footer.isVisibleTo(win)

    win._load_from_file_or_dir(file_or_dir=str(data_path / "raw"))
    assert change.isEnabled()
    assert footer.isVisibleTo(win)

    # An opened annotation file has no folder to remember the choice for.
    annotation_file = next((data_path / "annotated").glob("*.json"))
    win._load_from_file_or_dir(file_or_dir=str(annotation_file))
    assert not change.isEnabled()
    assert not footer.isVisibleTo(win)


def test_opened_annotation_file_leaves_the_folders_annotation_folder(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> None:
    images = data_path / "raw"
    remembered = tmp_path / "remembered"
    remembered.mkdir()
    opened = data_path / "annotated" / "2011_000003.json"
    opened_before = opened.read_bytes()

    first = main_win()
    first._window_state.setValue(ANNOTATION_FOLDERS_KEY, {str(images): str(remembered)})
    first.close()

    win = main_win(file_or_dir=images, config_overrides=dict(auto_save=False))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    assert win._opened_folder.output_dir == remembered

    win._load_from_file_or_dir(file_or_dir=str(opened))
    canvas = win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)
    win._save_annotation_file(save_as=False)
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    mark_saved(win)

    assert not (remembered / opened.name).exists()
    assert opened.read_bytes() != opened_before


def test_cli_output_stays_with_its_folder(
    *,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
) -> None:
    cli = tmp_path / "cli"
    cli.mkdir()

    win = main_win(file_or_dir=data_path / "raw", output_dir=cli)
    assert win._opened_folder.output_dir == cli

    # Another folder opened in the same session uses its own entry.
    win._load_from_file_or_dir(file_or_dir=str(data_path / "annotated"))
    assert win._opened_folder.output_dir is None
    assert str(data_path / "annotated") not in win._remembered_output_dirs()


def test_failed_folder_open_keeps_each_image_on_its_own_annotation_folder(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    critical_messages: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_images = data_path / "raw"
    first_folder = tmp_path / "first-annotations"
    first_folder.mkdir()
    second_images = tmp_path / "second"
    second_images.mkdir()
    (second_images / "01-broken.jpg").write_bytes(b"not an image")
    shutil.copyfile(
        src=first_images / "2011_000006.jpg", dst=second_images / "02-valid.jpg"
    )
    second_folder = tmp_path / "second-annotations"
    second_folder.mkdir()

    win = main_win()
    win._window_state.setValue(
        ANNOTATION_FOLDERS_KEY,
        {str(first_images): str(first_folder), str(second_images): str(second_folder)},
    )
    win._load_from_file_or_dir(file_or_dir=str(first_images))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    first_image = open_document(win).image_path
    assert first_image is not None

    # The second folder's first image fails, so the first image stays open
    # while the second folder's Images are listed.
    win._load_from_file_or_dir(file_or_dir=str(second_images))
    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    assert open_document(win).image_path == first_image
    assert win._save_destination() == str(
        first_folder / f"{Path(first_image).stem}.json"
    )
    assert win._opened_folder.output_dir == second_folder
    # The first Save suggests the same file.
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getSaveFileName",
        lambda *_args, dir, **_kwargs: (dir, ""),
    )
    win._save_annotation_file(save_as=False)
    assert (first_folder / f"{Path(first_image).stem}.json").exists()

    win._load_from_file_or_dir(file_or_dir=str(second_images / "02-valid.jpg"))
    assert win.current_annotation_file_path() == str(second_folder / "02-valid.json")


def test_failed_folder_open_keeps_another_images_annotation_file(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    critical_messages: list[str],
) -> None:
    first_images = tmp_path / "first"
    first_images.mkdir()
    image = data_path / "raw" / "2011_000006.jpg"
    shutil.copyfile(src=image, dst=first_images / "a.jpg")
    shutil.copyfile(src=image, dst=first_images / "a.png")
    # Both of a.jpg's file names hold a.png's Annotation File.
    foreign = {"version": "5.0.0", "imagePath": "a.png", "shapes": [], "flags": {}}
    for name in ["a.json", "a.jpg.json"]:
        (first_images / name).write_text(json.dumps(foreign))
    second_images = tmp_path / "second"
    second_images.mkdir()
    (second_images / "broken.jpg").write_bytes(b"not an image")

    win = main_win(file_or_dir=first_images)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    assert open_document(win).image_path == str(first_images / "a.jpg")
    assert not win.has_annotation_file()

    win._load_from_file_or_dir(file_or_dir=str(second_images))
    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    assert open_document(win).image_path == str(first_images / "a.jpg")
    assert not win.has_annotation_file()

    draw_and_commit_polygon(
        qtbot=qtbot, win=win, label="cat", vertices=((0.2, 0.2), (0.6, 0.2), (0.6, 0.6))
    )
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    # A dirty window would block teardown on the Unsaved Changes dialog.
    mark_saved(win)
    for name in ["a.json", "a.jpg.json"]:
        assert json.loads((first_images / name).read_text()) == foreign


def test_failed_parent_folder_open_keeps_open_subfolder_image_destination(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    critical_messages: list[str],
) -> None:
    parent = tmp_path / "parent"
    sub = parent / "sub"
    sub.mkdir(parents=True)
    (parent / "01-broken.jpg").write_bytes(b"not an image")
    image = sub / "02-valid.jpg"
    shutil.copyfile(src=data_path / "raw" / "2011_000006.jpg", dst=image)
    sub_folder = tmp_path / "sub-annotations"
    sub_folder.mkdir()
    parent_folder = tmp_path / "parent-annotations"
    parent_folder.mkdir()

    win = main_win()
    win._window_state.setValue(
        ANNOTATION_FOLDERS_KEY,
        {str(sub): str(sub_folder), str(parent): str(parent_folder)},
    )
    win._load_from_file_or_dir(file_or_dir=str(image))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    # The open image is also listed under the parent, but the parent's first
    # image fails, so the open image keeps its own destination.
    win._load_from_file_or_dir(file_or_dir=str(parent))
    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    assert open_document(win).image_path == str(image)
    assert win._opened_folder.output_dir == parent_folder
    assert win._save_destination() == str(sub_folder / "02-valid.json")


def test_unsaved_changes_save_before_the_annotation_folder_switches(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    images = data_path / "raw"
    other = tmp_path / "other"
    shutil.copytree(data_path / "raw", other)
    remembered = tmp_path / "remembered"
    remembered.mkdir()

    win = main_win(file_or_dir=images, config_overrides={"auto_save": False})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    win._window_state.setValue(ANNOTATION_FOLDERS_KEY, {str(other): str(remembered)})
    draw_and_commit_polygon(
        qtbot=qtbot, win=win, label="cat", vertices=((0.2, 0.2), (0.6, 0.2), (0.6, 0.6))
    )

    choices = [
        QtWidgets.QMessageBox.StandardButton.Discard,
        QtWidgets.QMessageBox.StandardButton.Save,
    ]
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "question", lambda *_args, **_kwargs: choices.pop(0)
    )
    save_dirs: list[str] = []
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getSaveFileName",
        lambda *_args, **kwargs: (save_dirs.append(kwargs["dir"]), ("", ""))[1],
    )

    _choose_folder(monkeypatch=monkeypatch, folder=other)
    win._open_dir_with_dialog()

    # Asked once; the Discard is not followed by a second prompt whose Save
    # would default into the new folder's Annotation Folder.
    assert len(choices) == 1
    assert not save_dirs
    assert win._opened_folder.output_dir == remembered


def _footer_text(*, win: MainWindow) -> str:
    footer = win._docks.annotation_folder_footer
    labels = footer.findChildren(QtWidgets.QLabel)
    return " ".join(
        label.text() for label in labels if label.isVisibleTo(footer) and label.text()
    )


def _menu_action(*, win: MainWindow, text: str) -> QtGui.QAction:
    menu = win._docks.annotation_folder_footer.findChild(QtWidgets.QMenu)
    assert menu is not None
    for action in menu.actions():
        if action.text() == text:
            return action
    raise AssertionError(text)


def _check_states(*, win: MainWindow) -> list[Qt.CheckState]:
    file_list = win._docks.file_list
    return [file_list.item(i).checkState() for i in range(file_list.count())]


def test_annotation_folder_footer_follows_changes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    images = data_path / "annotated"
    annotation_folder = tmp_path / "annotations"
    annotation_folder.mkdir()
    _choose_folder(monkeypatch=monkeypatch, folder=annotation_folder)

    win = main_win(file_or_dir=images)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    assert _footer_text(win=win) == "3 of 3 annotated · next to images"
    assert set(_check_states(win=win)) == {Qt.CheckState.Checked}

    _menu_action(win=win, text="Change Annotation Folder…").trigger()
    assert win._opened_folder.output_dir == annotation_folder
    assert _footer_text(win=win) == "0 of 3 annotated in annotations"
    assert set(_check_states(win=win)) == {Qt.CheckState.Unchecked}

    _menu_action(win=win, text="Next to Images").trigger()
    assert win._opened_folder.output_dir is None
    assert _footer_text(win=win) == "3 of 3 annotated · next to images"
    assert set(_check_states(win=win)) == {Qt.CheckState.Checked}
    assert win._window_state.value(ANNOTATION_FOLDERS_KEY) == {}


def test_next_to_images_keeps_annotation_folder_when_unsaved_changes_are_kept(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(file_or_dir=data_path / "raw", output_dir=tmp_path)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    with monkeypatch.context() as patch:
        patch.setattr(win, "_settle_unsaved_changes", lambda: None)
        _menu_action(win=win, text="Next to Images").trigger()

    assert win._opened_folder.output_dir == tmp_path
    assert not _menu_action(win=win, text="Next to Images").isChecked()


def test_missing_annotation_folder_warns_in_footer_until_changed(
    *,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
) -> None:
    images = data_path / "raw"
    missing = tmp_path / "unmounted"

    win = main_win()
    win._window_state.setValue(ANNOTATION_FOLDERS_KEY, {str(images): str(missing)})
    win._load_from_file_or_dir(file_or_dir=str(images))
    assert _footer_text(win=win) == "Not found: unmounted · next to images"
    assert win._docks.annotation_folder_footer.toolTip() == str(missing)

    # Opening another folder replaces the warning.
    win._load_from_file_or_dir(file_or_dir=str(data_path / "annotated"))
    assert _footer_text(win=win) == "3 of 3 annotated · next to images"


def test_missing_folder_warning_survives_a_refused_folder(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    critical_messages: list[str],
) -> None:
    images = data_path / "raw"
    missing = tmp_path / "unmounted"
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "2011_000003.json").write_text("not json")
    _choose_folder(monkeypatch=monkeypatch, folder=broken)

    win = main_win()
    win._window_state.setValue(ANNOTATION_FOLDERS_KEY, {str(images): str(missing)})
    win._load_from_file_or_dir(file_or_dir=str(images))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    _menu_action(win=win, text="Change Annotation Folder…").trigger()

    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    assert win._opened_folder.output_dir is None
    assert _footer_text(win=win) == "Not found: unmounted · next to images"


def test_missing_folder_warning_survives_a_failed_open(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    critical_messages: list[str],
) -> None:
    images = data_path / "raw"
    missing = tmp_path / "unmounted"
    corrupt = tmp_path / "other" / "corrupt.jpg"
    corrupt.parent.mkdir()
    corrupt.write_bytes(b"not an image")

    win = main_win()
    win._window_state.setValue(ANNOTATION_FOLDERS_KEY, {str(images): str(missing)})
    win._load_from_file_or_dir(file_or_dir=str(images))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    win._load_from_file_or_dir(file_or_dir=str(corrupt))

    qtbot.waitUntil(lambda: len(critical_messages) == 1)
    assert _footer_text(win=win) == "Not found: unmounted · next to images"


def test_footer_counts_annotated_images(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    win = main_win(file_or_dir=data_path / "raw", output_dir=out)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    assert _footer_text(win=win) == "0 of 3 annotated in out"

    monkeypatch.setattr(
        win, "prompt_save_file_path", lambda: str(out / "2011_000003.json")
    )
    win._save_annotation_file(save_as=False)
    qtbot.waitUntil(lambda: _footer_text(win=win) == "1 of 3 annotated in out")

    # Images hidden by the search box still count.
    win._docks.file_search.setText(r"000025")
    assert _footer_text(win=win) == "1 of 3 annotated in out"


def test_footer_is_hidden_without_images(
    *, main_win: MainWinFactory, data_path: Path, tmp_path: Path
) -> None:
    win = main_win()
    footer = win._docks.annotation_folder_footer
    assert not footer.isVisibleTo(win)

    # Dropped images are listed without an opened folder to remember an
    # Annotation Folder for.
    win.import_dropped_image_files(
        image_files=[str(data_path / "raw" / "2011_000003.jpg")]
    )
    assert win.image_list
    assert not footer.isVisibleTo(win)

    empty = tmp_path / "empty"
    empty.mkdir()
    win._load_from_file_or_dir(file_or_dir=str(empty))
    assert not footer.isVisibleTo(win)


def test_footer_counts_saves_and_deletes_of_a_hidden_image(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    win = main_win(file_or_dir=data_path / "raw", output_dir=out)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    # The open image is 2011_000003.jpg; hide it from the list.
    win._docks.file_search.setText(r"000025")
    assert _footer_text(win=win) == "0 of 3 annotated in out"

    monkeypatch.setattr(
        win, "prompt_save_file_path", lambda: str(out / "2011_000003.json")
    )
    win._save_annotation_file(save_as=False)
    qtbot.waitUntil(lambda: (out / "2011_000003.json").exists())
    assert _footer_text(win=win) == "1 of 3 annotated in out"

    monkeypatch.setattr(win, "_confirm_deletion", lambda **_kwargs: True)
    win.delete_file()
    assert not (out / "2011_000003.json").exists()
    assert _footer_text(win=win) == "0 of 3 annotated in out"


def test_footer_recounts_once_per_save(
    *,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Images sharing a stem all match one Annotation File in a shared
    # Annotation Folder, so a save re-checks every one of them.
    images = tmp_path / "images"
    for name in ("a", "b", "c"):
        (images / name).mkdir(parents=True)
        shutil.copy(data_path / "raw" / "2011_000003.jpg", images / name / "frame.jpg")
    out = tmp_path / "out"
    out.mkdir()
    win = main_win(file_or_dir=images, output_dir=out)
    footer = win._docks.annotation_folder_footer
    counts: list[tuple[int, int]] = []
    set_count = footer.set_count
    monkeypatch.setattr(
        footer,
        "set_count",
        lambda *, annotated, total: (
            counts.append((annotated, total)),
            set_count(annotated=annotated, total=total),
        ),
    )

    (out / "frame.json").write_text("{}")
    win._refresh_image_list_checkmarks(label_path=str(out / "frame.json"))
    assert counts == [(3, 3)]


class _HashCountingPaths(tuple[str, ...]):
    hashes = 0

    def __hash__(self) -> int:
        type(self).hashes += 1
        return super().__hash__()


def test_save_rechecks_only_images_sharing_its_stem(
    *,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    images = tmp_path / "images"
    images.mkdir()
    for name in ("a", "b", "c", "d"):
        shutil.copy(data_path / "raw" / "2011_000003.jpg", images / f"{name}.jpg")
    win = main_win(file_or_dir=images)
    win._opened_folder = dataclasses.replace(
        win._opened_folder,
        image_paths=_HashCountingPaths(win._opened_folder.image_paths),
    )
    (images / "a.json").write_text("{}")
    win._refresh_image_list_checkmarks(label_path=str(images / "a.json"))
    _HashCountingPaths.hashes = 0
    stems: list[str] = []
    checked: list[str] = []
    comparable_stem = _label_path.comparable_stem
    has_annotation_file = _label_path.has_annotation_file
    monkeypatch.setattr(
        _label_path,
        "comparable_stem",
        lambda *, path: stems.append(path) or comparable_stem(path=path),
    )
    monkeypatch.setattr(
        _label_path,
        "has_annotation_file",
        lambda **kwargs: (
            checked.append(kwargs["image_path"]) or has_annotation_file(**kwargs)
        ),
    )

    (images / "b.json").write_text("{}")
    win._refresh_image_list_checkmarks(label_path=str(images / "b.json"))

    assert len(stems) == 2  # noqa: PLR2004
    assert checked == [str(images / "b.jpg")]
    assert _HashCountingPaths.hashes == 0


def test_images_sharing_a_stem_keep_their_own_annotation_files(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    critical_messages: list[str],
) -> None:
    images = tmp_path / "images"
    images.mkdir()
    for name in ("x.jpg", "x.png"):
        shutil.copy(data_path / "raw" / "2011_000003.jpg", images / name)
    win = main_win(file_or_dir=images)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    monkeypatch.setattr(win, "prompt_save_file_path", win.current_annotation_file_path)

    def open_x_png() -> None:
        win._docks.file_list.setCurrentRow(1)
        win._load_file(image_or_label_path=str(images / "x.png"))
        assert open_document(win).image_path == str(images / "x.png")

    def save() -> None:
        win._save_annotation_file(save_as=False)
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)

    save()
    assert (images / "x.json").exists()
    assert _check_states(win=win) == [Qt.CheckState.Checked, Qt.CheckState.Unchecked]

    # x.png opens on its own, not on x.jpg's Annotation File.
    open_x_png()
    assert open_document(win).annotation_file_path is None
    save()
    assert (images / "x.png.json").exists()
    assert _check_states(win=win) == [Qt.CheckState.Checked] * 2

    # With both names holding x.jpg's Annotation, x.png's save fails rather
    # than overwrite one.
    taken = (images / "x.json").read_text()
    (images / "x.png.json").write_text(taken)
    open_x_png()
    assert open_document(win).annotation_file_path is None
    # The default destination, as Auto Save and Retry use it; only a
    # destination confirmed in the Save dialog may replace another's file.
    assert not win.save_labels(label_path=win.current_annotation_file_path())
    assert len(critical_messages) == 1
    assert "another Image" in critical_messages[0]
    assert (images / "x.json").read_text() == taken
    assert (images / "x.png.json").read_text() == taken
    # Closing must not stop on the unsaved changes the failed save left.
    mark_saved(win)


def test_same_named_images_in_subfolders_keep_separate_annotations(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    images = tmp_path / "images"
    for name in ("a", "b"):
        (images / name).mkdir(parents=True)
        shutil.copy(data_path / "raw" / "2011_000003.jpg", images / name / "0001.jpg")
    out = tmp_path / "out"
    win = main_win(file_or_dir=images, output_dir=out)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    assert win._file_list_image_path == str(images / "a" / "0001.jpg")

    def save_file_name(*_args: object, dir: str, **_kwargs: object) -> tuple[str, str]:  # noqa: A002 -- Qt keyword
        # The dialog falls back to another folder if this one is missing.
        assert Path(dir).parent.is_dir()
        return dir, ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", save_file_name)
    win._save_annotation_file(save_as=False)
    qtbot.waitUntil(lambda: (out / "a" / "0001.json").exists())
    assert _check_states(win=win) == [Qt.CheckState.Checked, Qt.CheckState.Unchecked]

    win._docks.file_list.setCurrentRow(1)
    qtbot.waitUntil(
        lambda: open_document(win).image_path == str(images / "b" / "0001.jpg")
    )
    assert open_document(win).annotation_file_path is None
    win._save_annotation_file(save_as=False)
    qtbot.waitUntil(lambda: (out / "b" / "0001.json").exists())
    assert _check_states(win=win) == [Qt.CheckState.Checked] * 2


def test_opened_image_resolves_against_its_own_folder(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> None:
    images = tmp_path / "images"
    (images / "a").mkdir(parents=True)
    image = images / "a" / "0001.jpg"
    shutil.copy(data_path / "raw" / "2011_000003.jpg", image)
    out = tmp_path / "out"
    (out / "a").mkdir(parents=True)
    # The same Image annotated once from each opened folder.
    for label_path in (out / "0001.json", out / "a" / "0001.json"):
        label_path.write_text(
            json.dumps(
                {
                    "imagePath": os.path.relpath(image, label_path.parent),
                    "imageData": None,
                    "shapes": [],
                }
            )
        )
    win = main_win(file_or_dir=images, output_dir=out)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    assert open_document(win).annotation_file_path == str(out / "a" / "0001.json")

    win._window_state.setValue(ANNOTATION_FOLDERS_KEY, {str(images / "a"): str(out)})
    win._load_from_file_or_dir(file_or_dir=str(image))
    assert open_document(win).annotation_file_path == str(out / "0001.json")
