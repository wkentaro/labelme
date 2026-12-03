from __future__ import annotations

import functools

from PySide6 import QtCore

from ._core._save_request import SaveRequest
from ._core._save_request import write_save_request


def _write_and_notify(
    request: SaveRequest, completed: QtCore.SignalInstance, /
) -> None:
    try:
        write_save_request(request=request)
    except BaseException as error:
        # Every worker failure must release the GUI's save barrier.
        completed.emit(error)
    else:
        completed.emit(None)


class SaveWriter(QtCore.QObject):
    _pool: QtCore.QThreadPool
    _active: tuple[SaveRequest, int, int] | None
    _pending: tuple[SaveRequest, int, int] | None

    finished = QtCore.Signal(object, int, int, object)
    idle = QtCore.Signal()
    _completed = QtCore.Signal(object)

    def __init__(self, *, parent: QtCore.QObject) -> None:
        super().__init__(parent)
        self._pool = QtCore.QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._active = None
        self._pending = None
        # Save state belongs to the GUI thread, even if a write finishes immediately.
        self._completed.connect(
            self._on_finished, QtCore.Qt.ConnectionType.QueuedConnection
        )

    @property
    def is_busy(self) -> bool:
        return self._active is not None

    def get_latest_path(self) -> str | None:
        if self._pending is not None:
            return self._pending[0].filename
        return None if self._active is None else self._active[0].filename

    def submit(
        self, *, request: SaveRequest, revision: int, request_number: int
    ) -> None:
        if self._active is None:
            self._active = (request, revision, request_number)
            self._pool.start(
                functools.partial(_write_and_notify, request, self._completed)
            )
        else:
            self._pending = (request, revision, request_number)

    def discard_pending(self) -> None:
        self._pending = None

    @QtCore.Slot(object)
    def _on_finished(self, error: BaseException | None, /) -> None:
        assert self._active is not None
        request, revision, request_number = self._active
        self._active = None
        if self._pending is not None:
            pending, pending_revision, pending_number = self._pending
            self._pending = None
            self.submit(
                request=pending,
                revision=pending_revision,
                request_number=pending_number,
            )
        self.finished.emit(request, revision, request_number, error)
        if self._active is None:
            self.idle.emit()

    def shutdown(self) -> None:
        assert self._active is None and self._pending is None
        self._pool.waitForDone()
