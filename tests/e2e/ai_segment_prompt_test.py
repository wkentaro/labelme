from __future__ import annotations

import numpy as np
import osam
import pytest
from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._core._automation._scaling import UNSCALED
from labelme._osam_worker import InferenceRequest
from labelme._osam_worker import InferenceResult
from labelme._osam_worker import OsamWorker

from .conftest import image_to_widget_pos
from .conftest import submit_label_dialog


def _record_requests(*, monkeypatch: pytest.MonkeyPatch) -> list[InferenceRequest]:
    requests: list[InferenceRequest] = []

    def submit(
        self: OsamWorker, *, channel: object, job: object, request: InferenceRequest
    ) -> None:
        del channel
        requests.append(request)
        self.finished.emit(
            job,
            InferenceResult(
                annotations=[
                    osam.types.Annotation(
                        score=0.9,
                        bounding_box=osam.types.BoundingBox(
                            xmin=180, ymin=20, xmax=220, ymax=60
                        ),
                        mask=np.ones((41, 41), dtype=bool),
                    )
                ],
                scale_to_image=UNSCALED,
                sent_size=(request.image.width(), request.image.height()),
            ),
        )

    monkeypatch.setattr(OsamWorker, "submit", submit)
    return requests


def test_renaming_another_shape_keeps_the_ai_segment_result(
    *, qtbot: QtBot, annotated_win: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    requests = _record_requests(monkeypatch=monkeypatch)
    monkeypatch.setattr(canvas, "ensure_ai_model_ready", lambda _model_name: True)
    win._switch_canvas_mode(edit=False, create_mode="ai_segment")
    pos = image_to_widget_pos(canvas=canvas, image_pos=QPointF(200, 40))
    qtbot.mouseMove(canvas, pos=pos)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.waitUntil(lambda: len(requests) > 0)
    n_requests = len(requests)
    renamed_id = canvas.shapes[1].id
    label_list.select_item(item=label_list[1])

    submit_label_dialog(qtbot=qtbot, label_dialog=win._label_dialog, label="zebra")
    win._actions.edit.trigger()
    qtbot.waitUntil(lambda: not win._label_dialog.isVisible(), timeout=3000)

    assert [s.label for s in canvas.shapes if s.id == renamed_id] == ["zebra"]
    assert canvas.is_drawing
    qtbot.wait(100)
    assert len(requests) == n_requests
