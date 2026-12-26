from __future__ import annotations

import json
import shutil
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from PySide6 import QtCore
from PySide6 import QtGui
from PySide6 import QtWidgets
from pytestqt.qtbot import QtBot

import labelme._app
import labelme._core._save_request
import labelme._save_writer
from labelme._app import MainWindow
from labelme._core._save_request import SaveRequest
from labelme._core._save_state import SaveTarget
from labelme._core._shape import Shape

from .conftest import MainWinFactory
from .conftest import answer_unsaved_changes_prompt
from .conftest import has_unsaved_changes
from .conftest import mark_saved
from .conftest import nudge_shape_right
from .conftest import open_document
from .conftest import show_window_and_wait_for_imagedata


@pytest.fixture
def blocked_writer(
    *, raw_win: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[threading.Event, threading.Event, list[SaveRequest]]]:
    entered = threading.Event()
    release = threading.Event()
    writes: list[SaveRequest] = []
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        writes.append(request)
        if len(writes) == 1:
            entered.set()
            assert release.wait(5), "test did not release the writer"
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)

    monkeypatch.setattr(labelme._core._save_request, "write_save_request", write)
    raw_win._actions.save_auto.setChecked(True)
    yield entered, release, writes
    release.set()
    raw_win._wait_for_save()


def _edit(*, win: MainWindow, x: float) -> None:
    win._commit_shapes(
        shapes=[Shape(label="object", points=np.array([[x, 10], [20, 10], [20, 20]]))]
    )


@pytest.mark.parametrize(
    "failure", [None, PermissionError("read-only output"), SystemExit("writer stopped")]
)
def test_background_save_delivers_completion_on_gui_thread(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    failure: BaseException | None,
) -> None:
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "question",
        lambda *_a, **_k: QtWidgets.QMessageBox.StandardButton.Discard,
    )
    worker_on_gui_thread: list[bool] = []
    completions: list[tuple[bool, object]] = []
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        worker_on_gui_thread.append(QtCore.QThread.currentThread() == raw_win.thread())
        if failure is not None:
            raise failure
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    writer = raw_win._save_writer
    writer.finished.connect(
        lambda _request, _revision, _request_number, error: completions.append(
            (QtCore.QThread.currentThread() == raw_win.thread(), error)
        )
    )
    raw_win._actions.save_auto.setChecked(True)
    _edit(win=raw_win, x=1)
    assert writer._pool.waitForDone(5000)
    assert writer.is_busy
    assert not completions
    qtbot.waitUntil(lambda: not writer.is_busy)
    assert worker_on_gui_thread == [False]
    assert completions == [(True, failure)]
    assert has_unsaved_changes(raw_win) == (failure is not None)
    assert raw_win._status_bar.save.text() == (
        "Saved" if failure is None else "Save failed"
    )


def test_background_save_coalesces_and_keeps_newer_edits_dirty(
    *,
    raw_win: MainWindow,
    blocked_writer: tuple[threading.Event, threading.Event, list[SaveRequest]],
    qtbot: QtBot,
) -> None:
    entered, release, writes = blocked_writer
    _edit(win=raw_win, x=1)
    qtbot.waitUntil(entered.is_set)
    assert has_unsaved_changes(raw_win)
    assert raw_win._status_bar.save.text() == "Saving…"
    _edit(win=raw_win, x=2)
    _edit(win=raw_win, x=3)
    states: list[bool] = []
    raw_win._save_writer.finished.connect(
        lambda *_args: states.append(has_unsaved_changes(raw_win))
    )
    release.set()
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert states == [True, False]
    assert [s.annotation.shapes[0].points[0][0] for s in writes] == [1, 3]
    assert raw_win._status_bar.save.text() == "Saved"
    assert raw_win._actions.undo.isEnabled()
    with open(writes[-1].filename) as f:
        assert json.load(f)["shapes"][0]["points"][0][0] == 3


@pytest.mark.parametrize(
    "action", ["save_as", "delete", "close_file", "close", "output_dir"]
)
def test_transitions_wait_for_active_writer(
    *,
    raw_win: MainWindow,
    blocked_writer: tuple[threading.Event, threading.Event, list[SaveRequest]],
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    entered, release, writes = blocked_writer
    _edit(win=raw_win, x=1)
    qtbot.waitUntil(entered.is_set)
    _edit(win=raw_win, x=2)
    old_path = Path(writes[0].filename)
    new_path = tmp_path / "save-as.json"
    QtCore.QTimer.singleShot(50, release.set)
    if action == "save_as":
        monkeypatch.setattr(raw_win, "prompt_save_file_path", lambda: str(new_path))
        raw_win._save_annotation_file(save_as=True)
        _edit(win=raw_win, x=3)
        qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
        assert writes[-1].filename == str(new_path)
        assert json.loads(new_path.read_text())["shapes"][0]["points"][0][0] == 3
    elif action == "delete":
        monkeypatch.setattr(raw_win, "_confirm_deletion", lambda **_kwargs: True)
        raw_win.delete_file()
        assert not old_path.exists()
        assert not raw_win._canvas_widgets.canvas.shapes
        qtbot.wait(30)
        assert not old_path.exists()
    elif action == "close_file":
        raw_win.close_file()
        assert raw_win._document is None
        assert json.loads(old_path.read_text())["shapes"][0]["points"][0][0] == 2
    elif action == "close":
        raw_win.close()
        assert not raw_win.isVisible()
        assert json.loads(old_path.read_text())["shapes"][0]["points"][0][0] == 2
    else:
        output = tmp_path / "new-output"
        output.mkdir()
        monkeypatch.setattr(
            QtWidgets.QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(output)
        )
        raw_win.prompt_output_dir()
        assert raw_win._opened_folder.output_dir == output
        assert json.loads(old_path.read_text())["shapes"][0]["points"][0][0] == 2
    assert not raw_win._save_writer.is_busy


def test_failed_background_save_retries_only_on_request_or_edit(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[SaveRequest] = []

    def fail(*, request: SaveRequest) -> None:
        attempts.append(request)
        raise PermissionError("read-only output")

    monkeypatch.setattr(labelme._save_writer, "write_save_request", fail)

    monkeypatch.setattr(labelme._core._save_request, "write_save_request", fail)
    raw_win._actions.save_auto.setChecked(True)
    _edit(win=raw_win, x=1)
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert has_unsaved_changes(raw_win)
    assert raw_win._status_bar.save.text() == "Save failed"
    qtbot.wait(50)
    assert len(attempts) == 1
    raw_win._status_bar.retry.click()
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert len(attempts) == 2
    _edit(win=raw_win, x=2)
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert len(attempts) == 3
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "question",
        lambda *_a, **_k: QtWidgets.QMessageBox.StandardButton.Cancel,
    )
    assert not raw_win._can_continue()
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "question",
        lambda *_a, **_k: QtWidgets.QMessageBox.StandardButton.Discard,
    )
    assert raw_win._can_continue()


def test_retry_preserves_failed_save_as_destination(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_win._actions.save_auto.setChecked(True)
    _edit(win=raw_win, x=1)
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    old_path = Path(raw_win.current_annotation_file_path())
    destination = tmp_path / "renamed.json"
    original = labelme._save_writer.write_save_request

    def fail(**_: SaveRequest) -> None:
        raise PermissionError("read-only output")

    monkeypatch.setattr(raw_win, "prompt_save_file_path", lambda: str(destination))
    monkeypatch.setattr(raw_win, "show_error_message", lambda **_kwargs: 0)
    monkeypatch.setattr(labelme._save_writer, "write_save_request", fail)
    monkeypatch.setattr(labelme._core._save_request, "write_save_request", fail)
    raw_win._save_annotation_file(save_as=True)
    assert raw_win._status_bar.save.text() == "Save failed"
    monkeypatch.setattr(labelme._save_writer, "write_save_request", original)
    monkeypatch.setattr(labelme._core._save_request, "write_save_request", original)
    raw_win._status_bar.retry.click()
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    _edit(win=raw_win, x=2)
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert json.loads(destination.read_text())["shapes"][0]["points"][0][0] == 2
    assert json.loads(old_path.read_text())["shapes"][0]["points"][0][0] == 1


def test_edit_during_manual_retry_does_not_leave_saving_status(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    blocked_writer: tuple[threading.Event, threading.Event, list[SaveRequest]],
) -> None:
    entered, release, _writes = blocked_writer
    raw_win._actions.save_auto.setChecked(False)
    _edit(win=raw_win, x=1)
    raw_win._show_save_failure(
        label_path=raw_win.current_annotation_file_path(),
        error=PermissionError("read-only output"),
    )
    raw_win._status_bar.retry.click()
    qtbot.waitUntil(entered.is_set)
    _edit(win=raw_win, x=2)
    release.set()
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert has_unsaved_changes(raw_win)
    assert raw_win._status_bar.save.text() == "Unsaved changes"
    assert not raw_win._status_bar.retry.isVisible()
    raw_win._actions.save.trigger()
    assert not has_unsaved_changes(raw_win)


def test_output_directory_replaces_save_as_target_for_open_json(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_win._actions.save_auto.setChecked(True)
    _edit(win=raw_win, x=1)
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert raw_win._load_file(
        image_or_label_path=raw_win.current_annotation_file_path()
    )
    assert raw_win._file_list_image_path is None
    previous = tmp_path / "previous.json"
    monkeypatch.setattr(raw_win, "prompt_save_file_path", lambda: str(previous))
    raw_win._save_annotation_file(save_as=True)
    output = tmp_path / "other-output"
    output.mkdir()
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(output)
    )
    raw_win.prompt_output_dir()
    _edit(win=raw_win, x=2)
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert Path(raw_win.current_annotation_file_path()).parent == output
    assert json.loads(previous.read_text())["shapes"][0]["points"][0][0] == 1


def test_manual_save_supersedes_pending_edits_and_marks_clean(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    blocked_writer: tuple[threading.Event, threading.Event, list[SaveRequest]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered, release, _writes = blocked_writer
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "question",
        lambda *_a, **_k: QtWidgets.QMessageBox.StandardButton.Discard,
    )
    _edit(win=raw_win, x=1)
    qtbot.waitUntil(entered.is_set)
    _edit(win=raw_win, x=2)
    path = raw_win.current_annotation_file_path()
    QtCore.QTimer.singleShot(50, release.set)
    assert raw_win.save_labels(label_path=path)
    assert json.loads(Path(path).read_text())["shapes"][0]["points"][0][0] == 2
    assert not has_unsaved_changes(raw_win)
    assert not raw_win._save_writer.is_busy


def test_save_barrier_defers_completion_until_dialog_events_are_processed(
    *,
    raw_win: MainWindow,
    blocked_writer: tuple[threading.Event, threading.Event, list[SaveRequest]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered, release, _writes = blocked_writer
    _edit(win=raw_win, x=1)
    assert entered.wait(5)
    writer = raw_win._save_writer
    release.set()
    assert writer._pool.waitForDone(5000)

    class CompletingDialog(QtWidgets.QProgressDialog):
        def showEvent(self, event: QtGui.QShowEvent, /) -> None:
            super().showEvent(event)
            QtCore.QCoreApplication.sendPostedEvents(
                writer, QtCore.QEvent.Type.MetaCall
            )

        def exec(self) -> int:
            # Deliver completion while showing, before the nested event loop.
            # Inspect visibility instead of entering a loop that could hang.
            self.show()
            assert not writer.is_busy
            assert self.isVisible()
            QtCore.QCoreApplication.processEvents()
            assert not self.isVisible()
            return int(QtWidgets.QDialog.DialogCode.Accepted)

    monkeypatch.setattr(QtWidgets, "QProgressDialog", CompletingDialog)
    raw_win._wait_for_save()
    assert not has_unsaved_changes(raw_win)


def test_manual_save_uses_first_auto_save_destination(
    *,
    raw_win: MainWindow,
    blocked_writer: tuple[threading.Event, threading.Event, list[SaveRequest]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered, release, writes = blocked_writer
    _edit(win=raw_win, x=1)
    assert entered.wait(5)
    assert open_document(raw_win).annotation_file_path is None

    def reject_prompt() -> str:
        pytest.fail("The first auto-save already has a destination")

    monkeypatch.setattr(raw_win, "prompt_save_file_path", reject_prompt)
    QtCore.QTimer.singleShot(50, release.set)
    raw_win._save_annotation_file(save_as=False)
    assert open_document(raw_win).annotation_file_path == writes[0].filename
    assert (
        json.loads(Path(writes[0].filename).read_text())["shapes"][0]["points"][0][0]
        == 1
    )
    assert not has_unsaved_changes(raw_win)
    assert not raw_win._save_writer.is_busy


@pytest.mark.parametrize(
    "action", ["save", "save_as", "save_as_same_path", "cancel_save_as"]
)
def test_manual_save_action_supersedes_pending_edits_after_choosing_path(
    *,
    raw_win: MainWindow,
    blocked_writer: tuple[threading.Event, threading.Event, list[SaveRequest]],
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    entered, release, writes = blocked_writer
    _edit(win=raw_win, x=1)
    qtbot.waitUntil(entered.is_set)
    _edit(win=raw_win, x=2)
    _edit(win=raw_win, x=3)
    old_path = Path(writes[0].filename)
    new_path = old_path if action == "save_as_same_path" else tmp_path / "save-as.json"
    save_as = action in {"save_as", "save_as_same_path"}

    def choose_path() -> str:
        assert action != "save", "The first auto-save already has a destination"
        assert raw_win._save_writer.is_busy
        return str(new_path) if save_as else ""

    monkeypatch.setattr(raw_win, "prompt_save_file_path", choose_path)
    QtCore.QTimer.singleShot(50, release.set)
    raw_win._save_annotation_file(save_as=action != "save")
    if action == "cancel_save_as":
        assert raw_win._save_writer.is_busy
        assert has_unsaved_changes(raw_win)
        assert raw_win._save_state.target == SaveTarget(
            path=str(old_path), overwrite_confirmed=False
        )
        qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)

    destination = new_path if save_as else old_path
    assert [request.annotation.shapes[0].points[0][0] for request in writes] == [
        1,
        3,
    ]
    assert [request.filename for request in writes] == [
        str(old_path),
        str(destination),
    ]
    assert json.loads(destination.read_text())["shapes"][0]["points"][0][0] == 3
    if save_as:
        if new_path != old_path:
            assert json.loads(old_path.read_text())["shapes"][0]["points"][0][0] == 1
        assert writes[-1].owner_image_path is None
        assert raw_win._save_state.target == SaveTarget(
            path=str(new_path), overwrite_confirmed=False
        )
    else:
        assert not new_path.exists()
    assert open_document(raw_win).annotation_file_path == str(destination)
    assert not has_unsaved_changes(raw_win)
    assert not raw_win._save_writer.is_busy
    assert raw_win._status_bar.save.text() == "Saved"


def test_successful_save_as_retry_consumes_confirmation_after_a_later_edit(
    *,
    raw_win: MainWindow,
    blocked_writer: tuple[threading.Event, threading.Event, list[SaveRequest]],
    qtbot: QtBot,
    tmp_path: Path,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    critical_messages: list[str],
) -> None:
    entered, release, writes = blocked_writer
    chosen = tmp_path / "chosen.json"
    foreign = json.loads((data_path / "annotated/2011_000006.json").read_text())
    foreign["imagePath"] = str(data_path / "annotated/2011_000006.jpg")
    chosen.write_text(json.dumps(foreign))
    foreign_bytes = chosen.read_bytes()
    raw_win._actions.save_auto.setChecked(False)
    _edit(win=raw_win, x=1)
    monkeypatch.setattr(raw_win, "prompt_save_file_path", lambda: str(chosen))

    def fail(*, request: SaveRequest) -> None:
        raise PermissionError(f"read-only output: {request.filename}")

    with monkeypatch.context() as patch:
        patch.setattr(labelme._core._save_request, "write_save_request", fail)
        raw_win._actions.save_as.trigger()

    assert chosen.read_bytes() == foreign_bytes
    assert len(critical_messages) == 1
    assert raw_win._save_state.target == SaveTarget(
        path=str(chosen), overwrite_confirmed=True
    )
    raw_win._status_bar.retry.click()
    qtbot.waitUntil(entered.is_set)
    _edit(win=raw_win, x=2)
    release.set()
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)

    assert writes[0].owner_image_path is None
    assert chosen.read_bytes() != foreign_bytes
    assert has_unsaved_changes(raw_win)
    assert raw_win._save_state.target == SaveTarget(
        path=str(chosen), overwrite_confirmed=False
    )
    chosen.write_bytes(foreign_bytes)
    raw_win._actions.save.trigger()

    assert chosen.read_bytes() == foreign_bytes
    assert raw_win._status_bar.save.text() == "Save failed"
    assert "belongs to another Image" in critical_messages[-1]
    assert len(critical_messages) == 2
    mark_saved(raw_win)


def test_undo_while_an_auto_save_writes_saves_the_undone_shapes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    loaded_points = json.loads(label_file.read_text())["shapes"][0]["points"]
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": True})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    entered = threading.Event()
    release = threading.Event()
    original = labelme._save_writer.write_save_request
    written_points: list[list[list[float]]] = []

    def write(*, request: SaveRequest) -> None:
        if not entered.is_set():
            entered.set()
            assert release.wait(5), "test did not release the writer"
        original(request=request)
        written_points.append(json.loads(label_file.read_text())["shapes"][0]["points"])

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    nudge_shape_right(qtbot=qtbot, win=win)
    nudged_points = win._canvas_widgets.canvas.shapes[0].points.copy()
    qtbot.waitUntil(entered.is_set)

    win._actions.undo.trigger()
    release.set()

    qtbot.waitUntil(lambda: win._status_bar.save.text() == "Saved")
    assert len(written_points) == 2
    assert np.allclose(written_points[0], nudged_points)
    assert np.allclose(written_points[1], loaded_points)
    assert np.allclose(win._canvas_widgets.canvas.shapes[0].points, loaded_points)
    assert not has_unsaved_changes(win)


def test_undo_to_a_revision_still_writing_waits_for_its_second_write(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": True})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    releases = [threading.Event(), threading.Event()]
    entered: list[int] = []
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        index = len(entered)
        entered.append(index)
        if index < len(releases):
            assert releases[index].wait(5), "test did not release the writer"
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=0)
    qtbot.waitUntil(lambda: entered == [0])
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
    win._actions.undo.trigger()

    releases[0].set()
    qtbot.waitUntil(lambda: entered == [0, 1])
    qtbot.wait(50)

    assert has_unsaved_changes(win)
    assert win._status_bar.save.text() == "Saving…"
    releases[1].set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    assert not has_unsaved_changes(win)
    assert win._status_bar.save.text() == "Saved"


def test_undo_to_a_write_that_succeeded_before_a_queued_one_failed_stays_unsaved(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": True})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Cancel
    )
    release = threading.Event()
    entered: list[int] = []
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        entered.append(len(entered))
        if entered == [0]:
            assert release.wait(5), "test did not release the writer"
            original(request=request)
            return
        raise PermissionError("read-only output")

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=0)
    qtbot.waitUntil(lambda: entered == [0])
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
    release.set()
    qtbot.waitUntil(lambda: win._status_bar.save.text() == "Save failed")

    win._actions.undo.trigger()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)

    assert entered == [0, 1, 2]
    assert has_unsaved_changes(win)
    assert win._status_bar.save.text() == "Save failed"
    assert not win._can_continue()
    assert len(prompts) == 1


@pytest.mark.parametrize("undo_while_writing", [True, False])
def test_undo_after_delete_file_with_failing_writes_shows_save_failed(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    undo_while_writing: bool,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": True})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    monkeypatch.setattr(win, "_confirm_deletion", lambda **_kwargs: True)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Discard
    )
    win._actions.delete_file.trigger()
    assert not label_file.exists()
    release = threading.Event()
    if not undo_while_writing:
        release.set()
    attempts: list[str] = []

    def write(*, request: SaveRequest) -> None:
        attempts.append(request.filename)
        if len(attempts) == 1:
            assert release.wait(5), "test did not release the writer"
        raise PermissionError("read-only output")

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    _edit(win=win, x=10)
    if undo_while_writing:
        qtbot.waitUntil(lambda: len(attempts) == 1)
    else:
        qtbot.waitUntil(lambda: win._status_bar.save.text() == "Save failed")

    win._actions.undo.trigger()
    release.set()

    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    assert attempts == [str(label_file), str(label_file)]
    assert not label_file.exists()
    assert win._status_bar.save.text() == "Save failed"
    assert win._status_bar.retry.isVisible()
    assert has_unsaved_changes(win)
    assert not win._actions.delete_file.isEnabled()


def test_failed_rewrite_of_the_written_revision_shows_save_failed(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": True})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Discard
    )
    release = threading.Event()
    entered: list[int] = []
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        entered.append(len(entered))
        if entered == [0]:
            assert release.wait(5), "test did not release the writer"
            original(request=request)
            return
        raise PermissionError("read-only output")

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=0)
    qtbot.waitUntil(lambda: entered == [0])
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
    win._actions.undo.trigger()

    release.set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)

    assert entered == [0, 1]
    assert win._status_bar.save.text() == "Save failed"
    assert win._status_bar.retry.isVisible()
    assert has_unsaved_changes(win)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
def test_writes_failing_after_the_file_is_removed_elsewhere_show_save_failed(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": True})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Cancel
    )
    release = threading.Event()
    entered: list[int] = []
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        entered.append(len(entered))
        if entered == [0]:
            assert release.wait(5), "test did not release the writer"
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    nudge_shape_right(qtbot=qtbot, win=win)
    qtbot.waitUntil(lambda: entered == [0])
    label_file.unlink()
    folder_mode = label_file.parent.stat().st_mode
    label_file.parent.chmod(0o555)
    try:
        win._actions.undo.trigger()
        release.set()
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    finally:
        label_file.parent.chmod(folder_mode)

    assert entered == [0, 1]
    assert not label_file.exists()
    assert win._status_bar.save.text() == "Save failed"
    assert win._status_bar.retry.isVisible()
    assert has_unsaved_changes(win)
    assert not win._can_continue()
    assert len(prompts) == 1


def _open_copy_with_output_folder(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[MainWindow, Path, Path]:
    source = data_path / "annotated/source-custom.json"
    shutil.copy(data_path / "annotated/2011_000003.json", source)
    output = tmp_path / "output"
    output.mkdir()
    win = main_win(
        file_or_dir=str(source),
        output_dir=output,
        config_overrides={"auto_save": True},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Discard
    )
    return win, source, output / "2011_000003.json"


def test_delete_file_removes_the_file_its_confirmation_names(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, source, copy = _open_copy_with_output_folder(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    entered = threading.Event()
    release = threading.Event()
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        entered.set()
        assert release.wait(5), "test did not release the writer"
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    nudge_shape_right(qtbot=qtbot, win=win)
    qtbot.waitUntil(entered.is_set)
    win._actions.save_auto.setChecked(False)
    win._actions.undo.trigger()
    messages: list[str] = []

    def confirm(*, message: str) -> bool:
        messages.append(message)
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)
        return True

    monkeypatch.setattr(win, "_confirm_deletion", confirm)
    QtCore.QTimer.singleShot(50, release.set)
    win._actions.delete_file.trigger()

    assert messages == [f'Delete "{copy.name}"? You can\'t undo this.']
    assert not copy.exists()
    assert source.exists()


def test_delete_file_after_a_queued_save_fails_removes_the_file_written_before(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, source, copy = _open_copy_with_output_folder(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    release = threading.Event()
    entered: list[int] = []
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        entered.append(len(entered))
        if entered == [0]:
            assert release.wait(5), "test did not release the writer"
            original(request=request)
            return
        raise PermissionError("read-only output")

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=0)
    qtbot.waitUntil(lambda: entered == [0])
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
    release.set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    assert win._status_bar.save.text() == "Save failed"
    messages: list[str] = []

    def confirm(*, message: str) -> bool:
        messages.append(message)
        return True

    monkeypatch.setattr(win, "_confirm_deletion", confirm)
    win._actions.delete_file.trigger()

    assert messages == [f'Delete "{copy.name}"? You can\'t undo this.']
    assert not copy.exists()
    assert source.exists()


def test_an_older_write_that_succeeds_keeps_a_newer_capture_failure(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "output"
    output.mkdir()
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        output_dir=output,
        config_overrides={"auto_save": True},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Discard
    )
    entered = threading.Event()
    release = threading.Event()
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        entered.set()
        assert release.wait(5), "test did not release the writer"
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=0)
    qtbot.waitUntil(entered.is_set)

    def capture(*, label_path: str) -> SaveRequest:
        raise OSError(f"cannot read the Image for {label_path}")

    monkeypatch.setattr(win, "_capture_save_request", capture)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
    assert win._status_bar.save.text() == "Save failed"
    release.set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)

    assert win._status_bar.save.text() == "Save failed"
    assert win._status_bar.retry.isVisible()
    assert has_unsaved_changes(win)


def _canvas_points(*, win: MainWindow) -> list[list[list[float]]]:
    return [shape.points.tolist() for shape in win._canvas_widgets.canvas.shapes]


def test_an_older_write_that_succeeds_after_undo_to_its_content_is_saved(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "output"
    output.mkdir()
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        output_dir=output,
        config_overrides={"auto_save": True},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Cancel
    )
    entered = threading.Event()
    release = threading.Event()
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        entered.set()
        assert release.wait(5), "test did not release the writer"
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=0)
    qtbot.waitUntil(entered.is_set)
    shown_after_a = _canvas_points(win=win)

    def capture(*, label_path: str) -> SaveRequest:
        raise OSError(f"cannot read the Image for {label_path}")

    monkeypatch.setattr(win, "_capture_save_request", capture)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
    win._actions.undo.trigger()
    assert win._status_bar.save.text() == "Save failed"
    monkeypatch.delattr(win, "_capture_save_request")
    release.set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)

    assert _canvas_points(win=win) == shown_after_a
    written = json.loads((output / "2011_000003.json").read_text())
    assert [shape["points"] for shape in written["shapes"]] == shown_after_a
    assert win._status_bar.save.text() == "Saved"
    assert not win._status_bar.retry.isVisible()
    assert not has_unsaved_changes(win)
    assert win._can_continue()
    assert prompts == []


def test_cancelled_delete_file_keeps_the_queued_write(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, _source, copy = _open_copy_with_output_folder(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    release = threading.Event()
    entered: list[int] = []
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        entered.append(len(entered))
        if entered == [0]:
            assert release.wait(5), "test did not release the writer"
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=0)
    qtbot.waitUntil(lambda: entered == [0])
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
    messages: list[str] = []

    def confirm(*, message: str) -> bool:
        messages.append(message)
        return False

    monkeypatch.setattr(win, "_confirm_deletion", confirm)
    QtCore.QTimer.singleShot(50, release.set)
    win._actions.delete_file.trigger()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)

    assert messages == [f'Delete "{copy.name}"? You can\'t undo this.']
    assert entered == [0, 1]
    written = json.loads(copy.read_text())
    assert [shape["points"] for shape in written["shapes"]] == _canvas_points(win=win)
    assert win._status_bar.save.text() == "Saved"
    assert not has_unsaved_changes(win)
