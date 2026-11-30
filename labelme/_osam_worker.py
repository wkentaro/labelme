from __future__ import annotations

import dataclasses
import functools
import itertools
import queue
import threading
import time
from collections.abc import Callable
from fractions import Fraction
from typing import TYPE_CHECKING
from typing import Any
from typing import Final
from typing import Literal
from typing import cast

import numpy as np
import PIL.Image
from loguru import logger
from numpy.typing import NDArray
from PySide6 import QtCore
from PySide6 import QtGui
from PySide6 import QtWidgets

from ._ai_models import Device
from ._ai_models import model_info
from ._ai_models import osam_client
from ._core._automation._scaling import Scale

if TYPE_CHECKING:
    import osam

WorkerStage = Literal["starting", "loading", "generating"]
# Called as each stage starts, with the model's device once it has loaded.
ProgressCallback = Callable[[WorkerStage, str | None], None]


@dataclasses.dataclass(frozen=True)
class InferenceRequest:
    model_name: str
    image: QtGui.QImage
    points: NDArray[np.floating] | None = None
    point_labels: NDArray[np.intp] | None = None
    texts: list[str] | None = None


@dataclasses.dataclass(frozen=True)
class InferenceResult:
    annotations: list[osam.types.Annotation]
    scale_to_image: Scale
    sent_size: tuple[int, int]


def _model_image(*, image: QtGui.QImage, size: tuple[int, int]) -> NDArray[np.uint8]:
    image = image.convertToFormat(QtGui.QImage.Format.Format_RGB32)
    bgrx = PIL.Image.frombuffer(
        "RGBX",
        (image.width(), image.height()),
        image.constBits(),  # ty: ignore[invalid-argument-type]
        "raw",
        "RGBX",
        image.bytesPerLine(),
        1,
    )
    if bgrx.size != size:
        bgrx = bgrx.resize(size, PIL.Image.Resampling.BILINEAR)
    return np.ascontiguousarray(np.asarray(bgrx)[:, :, 2::-1])


def _segment_kwargs(*, request: InferenceRequest) -> dict[str, Any]:
    # The canvas's prompt as osam takes it: labels 0 and 1 are points and 2
    # and 3 a box's corners, or, with texts, 2 and 3 an example box's and 4
    # and 5 a counter-example's.
    points = request.points
    labels = request.point_labels
    if request.texts is not None:
        examples: dict[str, NDArray] = {}
        if points is not None and labels is not None and len(points):
            # Corners come in pairs; SAM3 reads the boxes by their edges, as
            # drawn.
            is_example = labels[::2] == 2  # noqa: PLR2004
            examples = {
                "example_boxes": points.reshape(-1, 4),
                "example_box_labels": is_example.astype(int),
            }
        return {
            "texts": request.texts,
            **examples,
            # Every candidate; the user's Score and IoU filter later.
            "iou_threshold": 1.0,
            "score_threshold": 0.01,
            "max_annotations": 1000,
        }
    assert points is not None and labels is not None
    # The canvas spans pixel c from c to c + 1, and SAM decoders read an
    # integer as a pixel center.
    points = points - 0.5
    is_point = labels < 2  # noqa: PLR2004
    return {
        "points": points[is_point] if is_point.any() else None,
        "point_labels": labels[is_point] if is_point.any() else None,
        "box": points[~is_point].ravel() if (~is_point).any() else None,
    }


def _run(
    *,
    client: osam.Client,
    request: InferenceRequest,
    progress: ProgressCallback,
    cache: dict[tuple[int, tuple[int, int]], NDArray[np.uint8]],
) -> InferenceResult:
    model = request.model_name
    device = next((r.device for r in client.ps() if r.name == model), None)
    if device is None:
        progress("loading", None)
        t_start = time.perf_counter()
        running = client.load(model, keep_alive=-1)
        logger.info(
            "Loaded {!r} in {:.0f} ms", model, (time.perf_counter() - t_start) * 1000
        )
        device = None if running is None else running.device
    progress("generating", device)
    t_start = time.perf_counter()
    info = model_info(client=client, name=model)
    width, height = request.image.width(), request.image.height()
    input_height, input_width = info.input_shape(height=height, width=width)
    sent_size = (
        (width, height)
        if width <= input_width and height <= input_height
        else (input_width, input_height)
    )
    if request.points is not None:
        request = dataclasses.replace(
            request,
            points=request.points * [sent_size[0] / width, sent_size[1] / height],
        )
    key = (request.image.cacheKey(), sent_size)
    if key not in cache:
        cache.clear()
        cache[key] = _model_image(image=request.image, size=sent_size)
    annotations = client.segment(
        model,
        cache[key],
        keep_alive=-1,
        include_mask_logits=sent_size != (width, height),
        **_segment_kwargs(request=request),
    )
    logger.info(
        "Segmented with {!r} in {:.0f} ms",
        model,
        (time.perf_counter() - t_start) * 1000,
    )
    return InferenceResult(
        annotations=annotations,
        scale_to_image=(Fraction(width, sent_size[0]), Fraction(height, sent_size[1])),
        sent_size=sent_size,
    )


@dataclasses.dataclass
class _Active:
    request_id: int
    job: object
    model_name: str
    device: str | None = None  # None until the model loads
    stage: WorkerStage | None = None


class OsamWorker(QtCore.QObject):
    """Runs OSAM on its private server from one thread, so a slow, hung or
    crashed model never blocks or takes down the UI.

    Each submit names a channel; a newer submit on a channel replaces its
    request that has not started. A job that a caller replaced or abandoned
    still finishes; callers drop results for jobs they no longer expect.
    """

    _device: Device
    _pending: dict[object, tuple[object, InferenceRequest]]
    _active: _Active | None
    _request_ids: itertools.count[int]
    # A request, a model name to unload, or None to stop.
    _inbox: queue.SimpleQueue[tuple[int, Device, InferenceRequest] | str | None]
    _client: tuple[Device, osam.Client] | None  # the thread's only
    _sent_images: dict[tuple[int, tuple[int, int]], NDArray[np.uint8]]
    _removing: set[str]  # unloading until unloaded's slots delete the files
    _shut_down: bool
    _report_lock: threading.Lock

    finished = QtCore.Signal(object, InferenceResult)
    failed = QtCore.Signal(object, str)  # job, message
    # Before failing the job: the model's files for the device, None for the
    # one osam picks, aren't on disk, such as the CPU's after a fall back.
    not_pulled = QtCore.Signal(object)  # device
    # The worker's server no longer holds the model's files; a slot deletes
    # them, and requests for the model fail until it returns.
    unloaded = QtCore.Signal(str)  # model name
    activity_changed = QtCore.Signal()  # job, queued, stage or device changed
    # From the thread, so queued: request id, kind, payload.
    _reported = QtCore.Signal(int, str, object)
    _unloaded = QtCore.Signal(str)

    def __init__(self, *, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._device = "auto"
        self._pending = {}
        self._active = None
        self._request_ids = itertools.count()
        self._inbox = queue.SimpleQueue()
        self._client = None
        self._sent_images = {}
        self._removing = set()
        self._shut_down = False
        self._report_lock = threading.Lock()
        self._reported.connect(self._on_reported)
        self._unloaded.connect(self._on_unloaded)
        threading.Thread(target=self._serve, name="osam-worker", daemon=True).start()

    def submit(
        self, *, channel: object, job: object, request: InferenceRequest
    ) -> None:
        self._pending.pop(channel, None)
        if request.model_name in self._removing:
            self.failed.emit(job, "AI model removed")
            return
        self._pending[channel] = (job, request)
        self._start_next()
        if channel in self._pending:
            self.activity_changed.emit()  # queued behind the running job

    def cancel(self, *, channel: object) -> None:
        # Drops the channel's request that has not started; a running one
        # still finishes.
        self._pending.pop(channel, None)

    @property
    def job(self) -> object:
        # The running job; None while idle.
        return None if self._active is None else self._active.job

    @property
    def device(self) -> str | None:
        # Where the running job's model loaded; None while idle or loading.
        return None if self._active is None else self._active.device

    @property
    def stage(self) -> WorkerStage | None:
        return None if self._active is None else self._active.stage

    @property
    def model_name(self) -> str | None:
        return None if self._active is None else self._active.model_name

    def set_device(self, *, device: Device) -> None:
        # The running job finishes where it is; the next one starts a server
        # on this device.
        self._device = device

    def unload(self, *, model_name: str) -> None:
        # Unloads the model once the running request ends, keeping the server
        # and its other models, then emits unloaded. Its requests that have
        # not started fail.
        for channel, (job, request) in list(self._pending.items()):
            if request.model_name == model_name:
                del self._pending[channel]
                self.failed.emit(job, "AI model removed")
        self._removing.add(model_name)
        self._inbox.put(model_name)

    def shutdown(self) -> None:
        # Returns at once: the thread closes the server, which also exits
        # with this process, so quitting never waits on a running request.
        with self._report_lock:
            self._shut_down = True
        self._pending.clear()
        if self._active is not None:
            self._set_active(active=None)  # its result goes unreported
        self._inbox.put(None)
        # A delete still waiting on the running request goes now, as the
        # thread's report would come too late. ponytail: Windows can refuse
        # to delete files the server holds open; the error then shows.
        for model_name in list(self._removing):
            self._on_unloaded(model_name)

    def _set_active(self, *, active: _Active | None) -> None:
        self._active = active
        self.activity_changed.emit()

    def _start_next(self) -> None:
        if self._active is not None or not self._pending:
            return
        channel = next(iter(self._pending))
        job, request = self._pending.pop(channel)
        request_id = next(self._request_ids)
        self._inbox.put((request_id, self._device, request))
        self._set_active(
            active=_Active(
                request_id=request_id, job=job, model_name=request.model_name
            )
        )

    def _serve(self) -> None:
        from osam import ResponseError  # noqa: PLC0415 -- deferred

        while (item := self._inbox.get()) is not None:
            if isinstance(item, str):
                self._unload(model_name=item)
                continue
            request_id, device, request = item
            progress = functools.partial(self._report_stage, request_id)
            try:
                client = self._client_for(device=device, progress=progress)
                result = _run(
                    client=client,
                    request=request,
                    progress=progress,
                    cache=self._sent_images,
                )
            except Exception as error:
                with self._report_lock:
                    if self._shut_down:
                        continue
                    if (
                        isinstance(error, ResponseError)
                        and error.code == "model_not_pulled"
                    ):
                        logger.warning("AI inference failed: {}", error)
                        self._reported.emit(
                            request_id, "not_pulled", (str(error), error.device)
                        )
                        continue
                    logger.opt(exception=error).error("AI inference failed")
                    self._reported.emit(
                        request_id, "error", f"{type(error).__name__}: {error}"
                    )
            else:
                self._report(request_id=request_id, kind="done", payload=result)
        if self._client is not None:
            self._client[1].close()

    def _unload(self, *, model_name: str) -> None:
        try:
            if self._client is not None:
                self._client[1].load(model_name, keep_alive=0)
        except Exception:
            # A server that failed holds no files either.
            logger.exception("Failed to unload {!r}", model_name)
        with self._report_lock:
            if not self._shut_down:
                self._unloaded.emit(model_name)

    def _on_unloaded(self, model_name: str, /) -> None:
        if model_name not in self._removing:
            return  # deleted at shutdown
        self.unloaded.emit(model_name)
        self._removing.discard(model_name)

    def _report_stage(
        self, request_id: int, stage: WorkerStage, device: str | None, /
    ) -> None:
        self._report(request_id=request_id, kind="stage", payload=(stage, device))

    def _report(self, *, request_id: int, kind: str, payload: object) -> None:
        with self._report_lock:
            if not self._shut_down:
                self._reported.emit(request_id, kind, payload)

    def _client_for(self, *, device: Device, progress: ProgressCallback) -> osam.Client:
        # ponytail: one timeout covers each of loading and running, so a
        # first run that compiles a model counts as slow, not hung. Split it
        # per stage if a real hang needs faster detection.
        TIMEOUT_S: Final = 600.0

        if self._client is not None:
            if self._client[0] == device:
                return self._client[1]
            self._client[1].close()
            self._client = None
        progress("starting", None)
        # A private server: a crash or a 500 restarts it and retries once, and
        # a timeout restarts it. Loading downloads nothing; downloads go
        # through ModelManager, which asks first and shows progress.
        client = osam_client(
            device=device,
            in_process=False,
            max_loaded_models=2,
            timeout=TIMEOUT_S,
            auto_pull=False,
        )
        self._client = (device, client)
        return client

    def _on_reported(self, request_id: int, kind: str, payload: object, /) -> None:
        active = self._active
        if active is None or active.request_id != request_id:
            return  # shut down
        if kind == "stage":
            active.stage, active.device = cast(tuple[WorkerStage, str | None], payload)
            self.activity_changed.emit()
            return
        # A result changes what the user edits. A modal dialog, such as a
        # label edit, runs its own event loop, so the result waits it out.
        if QtWidgets.QApplication.activeModalWidget() is not None:
            QtCore.QTimer.singleShot(
                100, self, lambda: self._on_reported(request_id, kind, payload)
            )
            return
        self._set_active(active=None)
        if kind == "done":
            self.finished.emit(active.job, payload)
        elif kind == "not_pulled":
            message, device = cast(tuple[str, str | None], payload)
            self.not_pulled.emit(device)
            self.failed.emit(active.job, message)
        else:
            self.failed.emit(active.job, cast(str, payload))
        self._start_next()
