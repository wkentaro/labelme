from __future__ import annotations

import dataclasses
import itertools
import math
import weakref
from collections.abc import Callable
from collections.abc import Sequence
from pathlib import Path
from typing import Final
from unittest.mock import Mock

import numpy as np
import osam
import pytest
from PySide6 import QtCore
from PySide6 import QtGui
from PySide6 import QtWidgets
from PySide6.QtCore import QPointF
from PySide6.QtCore import QSize
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

import labelme
from labelme._config import load_config
from labelme._core import _shape
from labelme._core._automation._ai_assist import AiAssistProposal
from labelme._core._automation._ai_assist import AiAssistSession
from labelme._core._automation._scaling import UNSCALED
from labelme._core._shape import Shape
from labelme._core._shape import ShapeType
from labelme._osam_worker import InferenceRequest
from labelme._osam_worker import InferenceResult
from labelme._widgets import _shape_render
from labelme._widgets._canvas import _CREATE_MODE_TO_SHAPE_TYPE
from labelme._widgets._canvas import Canvas
from labelme._widgets._canvas import _AiFindAllDraft
from labelme._widgets._canvas import _AiSegmentPress
from labelme._widgets._canvas import _compute_intersection_edges_image
from labelme._widgets._canvas import _compute_shapes_bounds
from labelme._widgets._canvas import _draft_to_shape
from labelme._widgets._canvas import _DraftShape
from labelme._widgets._canvas import _Hover
from labelme._widgets._canvas import _is_degenerate_draft
from labelme._widgets._canvas import _is_out_of_image
from labelme._widgets._canvas import _normalize_bbox_points
from labelme._widgets._canvas import _open_draft_of
from labelme._widgets._canvas import _opposite_corner_in_parallelogram
from labelme._widgets._canvas import _project_oriented_rectangle_corners
from labelme._widgets._canvas import _reproject_oriented_rectangle_corners
from labelme._widgets._canvas import _snap_cursor_pos_for_square
from labelme._widgets._canvas import _with_draft_outline
from labelme._widgets._shape_render import Palette
from labelme._widgets._shape_render import ShapeRenderContext

_WIDTH: Final[int] = 100
_HEIGHT: Final[int] = 50


class _InlineOsamWorker(QtCore.QObject):
    # Answers each submit before returning, as a worker that fails to start does.
    _held: list[tuple[object, object]]

    finished = QtCore.Signal(object, object)
    failed = QtCore.Signal(object, str)
    requests: list[InferenceRequest]
    annotations: list[osam.types.Annotation]
    paused: bool

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[InferenceRequest] = []
        self.annotations: list[osam.types.Annotation] = []
        self.paused = False
        self._held = []

    def submit(
        self, *, channel: object, job: object, request: InferenceRequest
    ) -> None:
        self.requests.append(request)
        if self.paused:
            self._held.append((channel, job))
        else:
            self.finished.emit(job, self._result())

    def _result(self) -> InferenceResult:
        image = self.requests[-1].image
        return InferenceResult(
            annotations=self.annotations,
            scale_to_image=UNSCALED,
            sent_size=(image.width(), image.height()),
        )

    def resume(self) -> None:
        self.paused = False
        held, self._held = self._held, []
        for _, job in held:
            self.finished.emit(job, self._result())

    def cancel(self, *, channel: object) -> None:
        self._held = [(c, j) for c, j in self._held if c != channel]


@pytest.fixture()
def canvas(*, qtbot: QtBot) -> Canvas:
    canvas = Canvas()
    canvas.pixmap = QtGui.QPixmap(_WIDTH, _HEIGHT)
    canvas.set_osam_worker(worker=_InlineOsamWorker())  # ty: ignore[invalid-argument-type]
    qtbot.addWidget(canvas)
    return canvas


def _latest(*, canvas: Canvas, shape: Shape) -> Shape:
    (latest,) = [s for s in canvas.shapes if s.id == shape.id]
    return latest


def _worker(*, canvas: Canvas) -> _InlineOsamWorker:
    worker = canvas._osam_worker
    assert isinstance(worker, _InlineOsamWorker)
    return worker


def test_setting_scale_resizes_canvas(*, canvas: Canvas) -> None:
    canvas.scale = 2.0
    assert canvas.size() == QSize(2 * _WIDTH, 2 * _HEIGHT)


def test_setting_unchanged_scale_still_resizes_canvas(*, canvas: Canvas) -> None:
    # A new image changes the size hint while the zoom stays put; assigning
    # the same scale is how the canvas is told to take the new size.
    canvas.scale = 1.0
    canvas.pixmap = QtGui.QPixmap(2 * _WIDTH, 2 * _HEIGHT)
    canvas.scale = 1.0
    assert canvas.size() == QSize(2 * _WIDTH, 2 * _HEIGHT)


@pytest.mark.parametrize(
    ("scale", "area", "pan", "widget_point", "image_point"),
    [
        (2.0, QSize(500, 300), QPointF(17, -11), QPointF(207, 149), QPointF(20, 30)),
        (2.0, QSize(80, 40), QPointF(-7, 3), QPointF(33, 63), QPointF(20, 30)),
        (1.25, QSize(160, 70), QPointF(5.5, -2.25), QPointF(48, 39), QPointF(20, 30)),
        (0.5, QSize(100, 50), QPointF(), QPointF(-20, -30), QPointF(-90, -85)),
    ],
)
def test_transform_widget_point_to_image(
    *,
    canvas: Canvas,
    scale: float,
    area: QSize,
    pan: QPointF,
    widget_point: QPointF,
    image_point: QPointF,
) -> None:
    canvas.scale = scale
    canvas.resize(area)
    canvas._view_offset = pan

    actual = canvas.transform_widget_point_to_image(point=widget_point)

    assert actual.x() == pytest.approx(image_point.x())
    assert actual.y() == pytest.approx(image_point.y())


def test_ai_job_passes_the_shown_image_to_model(*, canvas: Canvas) -> None:
    canvas.pixmap.fill(QtGui.QColor(10, 20, 30))

    for _ in range(2):
        canvas._submit_ai_job(
            channel="preview", prompt_kind="points", points=[], point_labels=[]
        )

    first, second = _worker(canvas=canvas).requests
    assert first.image.pixelColor(0, 0) == QtGui.QColor(10, 20, 30)
    assert first.image.cacheKey() == second.image.cacheKey()


def _make_oriented_rectangle(*, corners: list[tuple[float, float]]) -> Shape:
    return Shape(
        shape_type="oriented_rectangle",
        points=np.array(corners, dtype=np.float64),
    )


def test_drag_hovered_rotation_point_does_not_drift_on_repeated_drags(
    *,
    canvas: Canvas,
) -> None:
    # Rotate a shape through many small steps, then back to the start. Without
    # snapshot-based rotation (re-deriving each frame from captured anchors),
    # accumulated FP error from composed rotation matrices would leave residual
    # offset on the corners.
    original: list[tuple[float, float]] = [
        (30, 10),
        (70, 10),
        (70, 40),
        (30, 40),
    ]
    shape = _make_oriented_rectangle(corners=original)
    canvas.load_shapes(shapes=[shape])

    canvas._refresh_hover_state(
        pointer=canvas.transform_image_point_to_widget(point=QPointF(50, 10))
    )
    assert canvas._hover.rotation == 1
    canvas._capture_rotation_anchors()

    center_x, center_y = 50.0, 25.0
    radius = 15.0
    steps = 200
    for step in range(1, steps + 1):
        theta = -math.pi / 2 + 2 * math.pi * step / steps
        pos = QPointF(
            center_x + radius * math.cos(theta), center_y + radius * math.sin(theta)
        )
        canvas._drag_hovered_rotation_point(pos=pos)

    for i, (x, y) in enumerate(original):
        assert canvas.shapes[0].points[i][0] == pytest.approx(x)
        assert canvas.shapes[0].points[i][1] == pytest.approx(y)


_OPEN_BOX: Final = [(20.0, 10.0), (54.0, 10.0), (54.0, 40.0), (20.0, 40.0)]
_FLAT_BOX: Final = [(20.0, 25.0), (54.0, 25.0), (54.0, 25.0), (20.0, 25.0)]


@pytest.mark.parametrize(
    ("corners", "point_size", "path", "grabbed"),
    [
        pytest.param(
            _OPEN_BOX, 24, [QtCore.QPoint(31, 8)], "rotation", id="open_handle"
        ),
        pytest.param(
            _OPEN_BOX,
            24,
            [QtCore.QPoint(20, 10), QtCore.QPoint(27, 8)],
            "corner",
            id="open_corner",
        ),
        pytest.param(
            _FLAT_BOX, 24, [QtCore.QPoint(30, 22)], "rotation", id="flat_handle"
        ),
        pytest.param(_FLAT_BOX, 8, [QtCore.QPoint(19, 23)], "corner", id="flat_corner"),
    ],
)
def test_marker_under_the_pointer_is_the_one_a_drag_grabs(
    *,
    canvas: Canvas,
    qtbot: QtBot,
    corners: list[tuple[float, float]],
    point_size: int,
    path: list[QtCore.QPoint],
    grabbed: str,
) -> None:
    pixmap = QtGui.QPixmap(_WIDTH, _HEIGHT)
    pixmap.fill(QtGui.QColor("black"))
    canvas.pixmap = pixmap
    canvas.set_point_size(point_size=point_size)
    canvas.load_shapes(shapes=[_make_oriented_rectangle(corners=corners)])

    for step in path:
        canvas._refresh_hover_state(
            pointer=canvas.transform_image_point_to_widget(point=QPointF(step))
        )
    pointer = path[-1]
    drawn = canvas.grab().toImage().pixelColor(pointer)
    _drag(qtbot=qtbot, canvas=canvas, start=pointer, end=pointer + QtCore.QPoint(8, 8))

    assert drawn == canvas._resolve_palette(label=None).hvertex_fill
    side = np.linalg.norm(canvas.shapes[0].points[1] - canvas.shapes[0].points[0])
    assert (side == pytest.approx(34.0)) == (grabbed == "rotation")
    assert not np.allclose(canvas.shapes[0].points, corners)


def _start_rotation_near_right_edge(*, canvas: Canvas) -> None:
    shape = _make_oriented_rectangle(corners=[(70, 5), (100, 5), (100, 45), (70, 45)])
    canvas.load_shapes(shapes=[shape])
    canvas._refresh_hover_state(
        pointer=canvas.transform_image_point_to_widget(point=QPointF(85, 5))
    )
    assert canvas._hover.rotation is not None
    canvas._capture_rotation_anchors()


def test_rotation_stops_at_the_image_edge(*, canvas: Canvas) -> None:
    _start_rotation_near_right_edge(canvas=canvas)

    canvas._drag_hovered_rotation_point(pos=QPointF(105, 25))

    points = canvas.shapes[0].points
    assert points[:, 0].max() <= _WIDTH
    assert points[:, 0].min() >= 0
    assert points[:, 1].max() <= _HEIGHT
    assert points[:, 1].min() >= 0


def test_rotation_leaves_the_image_when_out_of_bounds_is_allowed(
    *, canvas: Canvas
) -> None:
    canvas.set_allow_out_of_bounds_points(value=True)
    _start_rotation_near_right_edge(canvas=canvas)

    canvas._drag_hovered_rotation_point(pos=QPointF(105, 25))

    assert canvas.shapes[0].points[:, 0].max() > _WIDTH


def test_bounded_move_oriented_rectangle_vertex_clips_when_perpendicular_corner_outside(
    *,
    canvas: Canvas,
) -> None:
    # Tilted parallelogram chosen so dragging vertex 2 to (95, 5) keeps the
    # moving corner inside the pixmap but pushes the perpendicular adjacent
    # corner above y=0, isolating the perpendicular-clip branch.
    shape = _make_oriented_rectangle(corners=[(50, 30), (60, 35), (65, 25), (55, 20)])

    shape = canvas._bounded_move_oriented_rectangle_vertex(
        shape=shape, vertex_index=2, pos=QPointF(95, 5)
    )

    expected = [(50, 30), (76, 43), (91, 13), (65, 0)]
    for i, (x, y) in enumerate(expected):
        assert (shape.points[i][0], shape.points[i][1]) == pytest.approx((x, y))


def test_bounded_move_oriented_rectangle_vertex_clips_when_parallel_corner_outside(
    *,
    canvas: Canvas,
) -> None:
    # Same tilted shape; dragging vertex 2 to (95, 45) keeps the moving and
    # perpendicular adjacent inside but pushes the parallel adjacent corner
    # below y=50, isolating the parallel-clip branch.
    shape = _make_oriented_rectangle(corners=[(50, 30), (60, 35), (65, 25), (55, 20)])

    shape = canvas._bounded_move_oriented_rectangle_vertex(
        shape=shape, vertex_index=2, pos=QPointF(95, 45)
    )

    expected = [(50, 30), (90, 50), (93, 44), (53, 24)]
    for i, (x, y) in enumerate(expected):
        assert (shape.points[i][0], shape.points[i][1]) == pytest.approx((x, y))


def test_bounded_move_vertex_clamps_to_image_by_default(*, canvas: Canvas) -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(10, 10), (50, 40)], dtype=np.float64),
    )

    shape = canvas._bounded_move_vertex(
        shape=shape, vertex_index=2, pos=QPointF(150, 80), is_shift_pressed=False
    )

    x, y = shape.points[1]
    assert (x, y) == pytest.approx((75, 50))


def test_bounded_move_vertex_keeps_out_of_bounds_when_enabled(
    *, canvas: Canvas
) -> None:
    canvas.set_allow_out_of_bounds_points(value=True)
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(10, 10), (50, 40)], dtype=np.float64),
    )

    shape = canvas._bounded_move_vertex(
        shape=shape, vertex_index=2, pos=QPointF(150, 80), is_shift_pressed=False
    )

    assert (shape.points[1][0], shape.points[1][1]) == pytest.approx((150, 80))


def test_reproject_oriented_rectangle_skips_clip_when_out_of_bounds_allowed() -> None:
    # Same tilted shape and drag as the perpendicular-clip test above; with the
    # flag on, the moving corner stays at the raw cursor instead of being clipped.
    corners = tuple(
        QPointF(*point) for point in [(50, 30), (60, 35), (65, 25), (55, 20)]
    )

    new_corners = _reproject_oriented_rectangle_corners(
        corners=corners,
        vertex_index=2,
        pos=QPointF(95, 5),
        image_size=QSize(_WIDTH, _HEIGHT),
        allow_out_of_bounds=True,
    )

    # The moving corner lands on the raw cursor, the anchor is fixed, and the
    # shape stays a parallelogram (opposite corners share a midpoint) -- i.e. no
    # corner was pulled back to the image edge.
    assert (new_corners[2].x(), new_corners[2].y()) == pytest.approx((95, 5))
    assert (new_corners[0].x(), new_corners[0].y()) == pytest.approx((50, 30))
    assert new_corners[0].x() + new_corners[2].x() == pytest.approx(
        new_corners[1].x() + new_corners[3].x()
    )
    assert new_corners[0].y() + new_corners[2].y() == pytest.approx(
        new_corners[1].y() + new_corners[3].y()
    )


@pytest.mark.parametrize("point_first", [True, False])
@pytest.mark.parametrize(
    ("position", "expected"),
    [
        ((10, 10), QtCore.QRectF(10, 10, 60, 60)),
        ((90, 90), QtCore.QRectF(50, 50, 40, 40)),
    ],
)
def test_compute_shapes_bounds_includes_point(
    *, point_first: bool, position: tuple[int, int], expected: QtCore.QRectF
) -> None:
    point = Shape(shape_type="point", points=np.array([position], dtype=np.float64))
    rectangle = Shape(
        shape_type="rectangle",
        points=np.array([(50, 50), (70, 70)], dtype=np.float64),
    )
    shapes = [point, rectangle] if point_first else [rectangle, point]

    assert _compute_shapes_bounds(shapes=shapes) == expected


def test_drag_shapes_keeps_point_in_group_inside_image(*, canvas: Canvas) -> None:
    point = Shape(shape_type="point", points=np.array([(10, 10)], dtype=np.float64))
    rectangle = Shape(
        shape_type="rectangle",
        points=np.array([(50, 20), (70, 40)], dtype=np.float64),
    )
    canvas.load_shapes(shapes=[point, rectangle])
    canvas._prev_point = QPointF(60, 30)
    canvas._record_drag_anchor(shapes=canvas.shapes, click=canvas._prev_point)

    canvas._drag_shapes(
        shapes=canvas.shapes, cursor=QPointF(0, 30), constrain_cursor=True
    )

    assert canvas._prev_point == QPointF(50, 30)
    np.testing.assert_allclose(canvas.shapes[0].points, [(0, 10)])
    np.testing.assert_allclose(canvas.shapes[1].points, [(40, 20), (60, 40)])


def test_drag_shapes_blocked_off_image_by_default(*, canvas: Canvas) -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(40, 20), (60, 30)], dtype=np.float64),
    )
    canvas.load_shapes(shapes=[shape])
    canvas._prev_point = QPointF(50, 25)
    canvas._record_drag_anchor(shapes=[shape], click=canvas._prev_point)

    canvas._drag_shapes(shapes=[shape], cursor=QPointF(150, 80), constrain_cursor=True)

    assert canvas._prev_point == QPointF(50, 25)
    assert canvas.shapes[0] is shape
    assert (shape.points[0][0], shape.points[0][1]) == pytest.approx((40, 20))
    assert (shape.points[1][0], shape.points[1][1]) == pytest.approx((60, 30))


def test_drag_shapes_keeps_out_of_bounds_when_enabled(*, canvas: Canvas) -> None:
    canvas.set_allow_out_of_bounds_points(value=True)
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(40, 20), (60, 30)], dtype=np.float64),
    )
    canvas.load_shapes(shapes=[shape])
    canvas._prev_point = QPointF(50, 25)
    canvas._record_drag_anchor(shapes=[shape], click=canvas._prev_point)

    canvas._drag_shapes(shapes=[shape], cursor=QPointF(150, 80), constrain_cursor=True)

    assert canvas._prev_point == QPointF(150, 80)
    shape = canvas.shapes[0]
    assert (shape.points[0][0], shape.points[0][1]) == pytest.approx((140, 75))
    assert (shape.points[1][0], shape.points[1][1]) == pytest.approx((160, 85))


def test_drag_shapes_preserves_fractional_noop_and_round_trip(
    *, canvas: Canvas
) -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array(
            [
                (8.44414798007001, 2.8813233909973786),
                (12.795045643540696, 7.5153405275769956),
            ]
        ),
    )
    original = shape.points
    canvas.load_shapes(shapes=[shape])
    click = QPointF(10.619596811805353, 5.198331959287187)
    canvas._prev_point = QPointF(click)
    canvas._record_drag_anchor(shapes=canvas.shapes, click=click)
    cursor = QPointF(48.87823985103782, 6.985739658056511)

    canvas._drag_shapes(shapes=canvas.shapes, cursor=cursor, constrain_cursor=True)
    placed = canvas.shapes[0]
    previous_cursor = QPointF(canvas._prev_point)
    canvas._drag_shapes(shapes=canvas.shapes, cursor=cursor, constrain_cursor=True)

    assert canvas.shapes[0] is placed
    assert canvas._prev_point == previous_cursor
    canvas._drag_shapes(shapes=canvas.shapes, cursor=click, constrain_cursor=True)
    np.testing.assert_array_equal(canvas.shapes[0].points, original)


@pytest.mark.parametrize("change", ["policy", "image_size"])
def test_drag_shapes_retries_clamped_request_after_limits_change(
    *, canvas: Canvas, change: str
) -> None:
    canvas.load_shapes(
        shapes=[Shape(shape_type="rectangle", points=np.array([(20, 20), (40, 40)]))]
    )
    canvas._prev_point = QPointF(30, 30)
    canvas._record_drag_anchor(shapes=canvas.shapes, click=canvas._prev_point)
    canvas._drag_shapes(
        shapes=canvas.shapes, cursor=QPointF(200, 30), constrain_cursor=False
    )
    np.testing.assert_array_equal(canvas.shapes[0].points, [(80, 20), (100, 40)])

    if change == "policy":
        canvas.set_allow_out_of_bounds_points(value=True)
    else:
        canvas.pixmap = QtGui.QPixmap(300, 50)
    canvas._drag_shapes(
        shapes=canvas.shapes, cursor=QPointF(200, 30), constrain_cursor=False
    )

    np.testing.assert_array_equal(canvas.shapes[0].points, [(190, 20), (210, 40)])


def test_drag_shapes_rebases_after_edit_preview_and_cursor_reset(
    *, canvas: Canvas
) -> None:
    canvas.load_shapes(
        shapes=[Shape(points=np.array([(20, 20), (40, 20), (30, 30), (20, 40)]))]
    )
    canvas._prev_point = QPointF(30, 30)
    canvas._record_drag_anchor(shapes=canvas.shapes, click=canvas._prev_point)
    canvas._drag_shapes(
        shapes=canvas.shapes, cursor=QPointF(40, 30), constrain_cursor=True
    )

    canvas.replace_shapes(
        shapes=[_shape.with_vertex_moved(shape=canvas.shapes[0], i=2, pos=(46, 36))]
    )
    edited = canvas.shapes[0]
    canvas._drag_shapes(
        shapes=canvas.shapes, cursor=QPointF(40, 30), constrain_cursor=True
    )
    assert canvas.shapes[0] is edited
    canvas.selected_shapes = [_shape.duplicate(shape=edited)]
    canvas._drag_shapes(
        shapes=canvas.selected_shapes, cursor=QPointF(45, 30), constrain_cursor=True
    )
    np.testing.assert_array_equal(
        canvas.shapes[0].points, [(30, 20), (50, 20), (46, 36), (30, 40)]
    )
    np.testing.assert_array_equal(
        canvas.selected_shapes[0].points, [(35, 20), (55, 20), (51, 36), (35, 40)]
    )
    canvas._prev_point = QPointF(60, 60)

    canvas._move_by_keyboard(offset=QPointF(0, 5))

    np.testing.assert_array_equal(
        canvas.selected_shapes[0].points, [(35, 25), (55, 25), (51, 41), (35, 45)]
    )
    assert canvas._prev_point == QPointF(60, 65)


@pytest.mark.parametrize(
    "reset", ["image", "shapes", "empty_capture", "canvas", "focus"]
)
def test_drag_anchor_releases_captured_shapes_on_reset(
    *, canvas: Canvas, reset: str
) -> None:
    shape = Shape(shape_type="rectangle", points=np.array([(20, 20), (40, 40)]))
    reference = weakref.ref(shape)
    canvas._record_drag_anchor(shapes=[shape], click=QPointF(30, 30))
    del shape

    if reset == "image":
        canvas.load_pixmap(pixmap=QtGui.QPixmap(100, 50), clear_shapes=False)
    elif reset == "shapes":
        canvas.load_shapes(shapes=[])
    elif reset == "empty_capture":
        canvas._record_drag_anchor(shapes=[], click=QPointF())
    elif reset == "focus":
        canvas.focusOutEvent(QtGui.QFocusEvent(QtCore.QEvent.Type.FocusOut))
    else:
        canvas.reset_state()

    assert reference() is None


@pytest.mark.parametrize(
    ("offset", "expected"),
    [
        pytest.param(QPointF(-5, 0), [(35, 20), (55, 30)], id="left"),
        pytest.param(QPointF(0, -5), [(40, 15), (60, 25)], id="up"),
    ],
)
def test_move_by_keyboard_moves_clickless_selection(
    *, canvas: Canvas, offset: QPointF, expected: list[tuple[float, float]]
) -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(40, 20), (60, 30)], dtype=np.float64),
    )
    canvas.shapes = [shape]
    canvas.selected_shapes = [shape]

    canvas._move_by_keyboard(offset=offset)

    np.testing.assert_allclose(canvas.shapes[0].points, expected)
    assert canvas.selected_shapes == [canvas.shapes[0]]


def test_move_by_keyboard_clamps_clickless_selection_to_image(
    *, canvas: Canvas
) -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(85, 20), (95, 30)], dtype=np.float64),
    )
    canvas.shapes = [shape]
    canvas.selected_shapes = [shape]

    for _ in range(3):
        canvas._move_by_keyboard(offset=QPointF(5, 0))

    np.testing.assert_allclose(canvas.shapes[0].points, [(90, 20), (100, 30)])


def test_move_by_keyboard_ignores_stale_mouse_position(*, canvas: Canvas) -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(40, 20), (60, 30)], dtype=np.float64),
    )
    canvas.load_pixmap(pixmap=QtGui.QPixmap(200, 100))
    canvas._prev_point = QPointF(150, 80)
    canvas.load_pixmap(pixmap=QtGui.QPixmap(_WIDTH, _HEIGHT))
    canvas.shapes = [shape]
    canvas.selected_shapes = [shape]

    canvas._move_by_keyboard(offset=QPointF(5, 0))

    np.testing.assert_allclose(canvas.shapes[0].points, [(45, 20), (65, 30)])


def test_move_by_keyboard_rebuilds_mismatched_drag_anchor(*, canvas: Canvas) -> None:
    old_shape = Shape(
        shape_type="rectangle",
        points=np.array([(40, 20), (60, 30)], dtype=np.float64),
    )
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(90, 20), (100, 30)], dtype=np.float64),
    )
    canvas._prev_point = QPointF(50, 25)
    canvas.selected_shapes = [old_shape]
    canvas._record_drag_anchor(shapes=[old_shape], click=canvas._prev_point)
    canvas.shapes = [shape]
    canvas.selected_shapes = [shape]

    canvas._move_by_keyboard(offset=QPointF(5, 0))

    np.testing.assert_allclose(canvas.shapes[0].points, [(90, 20), (100, 30)])


@pytest.mark.parametrize(
    ("points", "click", "offset", "expected"),
    [
        pytest.param(
            [(-30, 20), (130, 30)],
            QPointF(50, 25),
            QPointF(5, 0),
            [(-25, 20), (135, 30)],
            id="too_wide_dragged_right",
        ),
        pytest.param(
            [(-30, 20), (130, 30)],
            QPointF(50, 25),
            QPointF(-5, 0),
            [(-35, 20), (125, 30)],
            id="too_wide_dragged_left",
        ),
        pytest.param(
            [(40, -15), (60, 65)],
            QPointF(50, 25),
            QPointF(0, 5),
            [(40, -10), (60, 70)],
            id="too_tall_dragged_down",
        ),
        pytest.param(
            [(40, -15), (60, 65)],
            QPointF(50, 25),
            QPointF(0, -5),
            [(40, -20), (60, 60)],
            id="too_tall_dragged_up",
        ),
        pytest.param(
            [(10, 20), (170, 30)],
            QPointF(50, 25),
            QPointF(-5, 0),
            [(5, 20), (165, 30)],
            id="beyond_right_bound_dragged_left",
        ),
        pytest.param(
            [(-70, 20), (90, 30)],
            QPointF(50, 25),
            QPointF(5, 0),
            [(-65, 20), (95, 30)],
            id="beyond_left_bound_dragged_right",
        ),
    ],
)
def test_drag_shapes_moves_oversized_shape_in_requested_direction(
    *,
    canvas: Canvas,
    points: list[tuple[float, float]],
    click: QPointF,
    offset: QPointF,
    expected: list[tuple[float, float]],
) -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array(points, dtype=np.float64),
    )
    canvas.selected_shapes = [shape]
    canvas._prev_point = click
    canvas._record_drag_anchor(shapes=[shape], click=canvas._prev_point)

    canvas._drag_shapes(shapes=[shape], cursor=click + offset, constrain_cursor=True)

    np.testing.assert_allclose(canvas.selected_shapes[0].points, expected)


@pytest.mark.parametrize(
    ("points", "offset"),
    [
        pytest.param([(-60, 20), (100, 30)], QPointF(-5, 0), id="left"),
        pytest.param([(0, 20), (160, 30)], QPointF(5, 0), id="right"),
        pytest.param([(40, -30), (60, 50)], QPointF(0, -5), id="top"),
        pytest.param([(40, 0), (60, 80)], QPointF(0, 5), id="bottom"),
        pytest.param([(10, 20), (170, 30)], QPointF(5, 0), id="beyond_right"),
        pytest.param([(-70, 20), (90, 30)], QPointF(-5, 0), id="beyond_left"),
    ],
)
def test_drag_shapes_stops_oversized_shape_at_symmetric_bound(
    *, canvas: Canvas, points: list[tuple[float, float]], offset: QPointF
) -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array(points, dtype=np.float64),
    )
    original = shape.points
    canvas.selected_shapes = [shape]
    canvas._prev_point = QPointF(50, 25)
    canvas._record_drag_anchor(shapes=[shape], click=canvas._prev_point)

    canvas._drag_shapes(
        shapes=[shape],
        cursor=canvas._prev_point + offset,
        constrain_cursor=True,
    )

    assert canvas._prev_point == QPointF(50, 25)
    np.testing.assert_allclose(canvas.selected_shapes[0].points, original)


def test_drag_shapes_preserves_orthogonal_out_of_bounds_position(
    *,
    canvas: Canvas,
) -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(40, 60), (60, 70)], dtype=np.float64),
    )
    canvas.selected_shapes = [shape]
    canvas._prev_point = QPointF(50, 65)
    canvas._record_drag_anchor(shapes=[shape], click=canvas._prev_point)

    canvas._drag_shapes(
        shapes=[shape],
        cursor=canvas._prev_point + QPointF(5, 0),
        constrain_cursor=False,
    )

    np.testing.assert_allclose(canvas.selected_shapes[0].points, [(45, 60), (65, 70)])


def test_should_draw_crosshair_off_image_when_out_of_bounds_allowed(
    *,
    canvas: Canvas,
) -> None:
    canvas.set_allow_out_of_bounds_points(value=True)
    canvas._crosshair[canvas._create_mode] = True
    canvas.set_editing(value=False)

    assert canvas._should_draw_crosshair(cursor=QPointF(_WIDTH + 20, _HEIGHT + 20))


def test_set_hidden_shape_ids_toggles_visibility(*, canvas: Canvas) -> None:
    shape = Shape(
        label="a",
        shape_type="rectangle",
        points=np.array([(0, 0), (10, 10)], dtype=np.float64),
    )
    canvas.load_shapes(shapes=[shape])

    assert canvas._is_visible(shape=canvas.shapes[0]) is True

    canvas.set_hidden_shape_ids(shape_ids=frozenset({shape.id}))
    assert canvas._is_visible(shape=canvas.shapes[0]) is False

    canvas.set_hidden_shape_ids(shape_ids=frozenset())
    assert canvas._is_visible(shape=canvas.shapes[0]) is True


def test_shape_visibility_survives_a_reload_of_its_copy(*, canvas: Canvas) -> None:
    shape = Shape(
        label="a",
        shape_type="rectangle",
        points=np.array([(0, 0), (10, 10)], dtype=np.float64),
    )
    canvas.load_shapes(shapes=[shape])

    canvas.set_hidden_shape_ids(shape_ids=frozenset({canvas.shapes[0].id}))
    canvas.load_shapes(shapes=[dataclasses.replace(shape)])

    assert canvas._is_visible(shape=canvas.shapes[0]) is False


def _make_rectangle(*, label: str | None) -> Shape:
    return Shape(
        label=label,
        shape_type="rectangle",
        points=np.array([(0, 0), (10, 10)], dtype=np.float64),
    )


def test_finalize_with_empty_inference_resets_state_and_notifies(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        canvas,
        "_propose_ai_shapes",
        lambda **_: AiAssistProposal(
            new_shapes=[],
            matching_existing_shapes=[],
        ),
    )
    canvas.create_mode = "ai_segment"
    canvas._current = _DraftShape(
        shape_type="points",
        points=(QPointF(0, 0), QPointF(10, 10)),
        point_labels=(2, 3),
    )
    busy_emissions: list[bool] = []
    inference_no_shapes_emissions: list[None] = []
    canvas.busy_changed.connect(lambda: busy_emissions.append(canvas.is_busy))
    canvas.inference_produced_no_shapes.connect(
        lambda: inference_no_shapes_emissions.append(None)
    )

    canvas._finalize()

    assert busy_emissions[-1:] == [False]
    assert len(inference_no_shapes_emissions) == 1
    assert canvas._current is None
    assert canvas.shapes == []


def test_existing_shape_suppression_is_disabled_by_default(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = _make_rectangle(label="existing")
    inferred = Shape(
        shape_type="rectangle",
        points=np.array([(20, 20), (30, 30)], dtype=np.float64),
    )
    canvas.load_shapes(shapes=[existing])

    def propose_shapes(
        *, existing_shapes: list[Shape], **_: object
    ) -> AiAssistProposal:
        if existing_shapes:
            return AiAssistProposal(
                new_shapes=[],
                matching_existing_shapes=[existing],
            )
        return AiAssistProposal(
            new_shapes=[inferred],
            matching_existing_shapes=[],
        )

    monkeypatch.setattr(canvas._ai_assist_session, "propose_shapes", propose_shapes)
    canvas.create_mode = "ai_segment"
    canvas._current = _DraftShape(
        shape_type="points",
        points=(QPointF(0, 0), QPointF(10, 10)),
        point_labels=(2, 3),
    )

    canvas._finalize()

    assert canvas.shapes == [existing, inferred]


def test_ai_existing_match_highlight_follows_a_rename(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = _make_rectangle(label="existing")
    canvas.load_shapes(shapes=[existing])
    monkeypatch.setattr(
        canvas._ai_assist_session,
        "propose_shapes",
        Mock(
            return_value=AiAssistProposal(
                new_shapes=[], matching_existing_shapes=[existing]
            )
        ),
    )
    canvas.create_mode = "ai_segment"
    canvas._current = _DraftShape(
        shape_type="points",
        points=(QPointF(0, 0), QPointF(10, 10)),
        point_labels=(2, 3),
    )
    canvas._finalize()

    renamed = dataclasses.replace(existing, label="renamed")
    canvas.replace_shapes(shapes=[renamed])

    assert [s.label for s in canvas._ai_existing_shape_highlights] == ["renamed"]


@pytest.mark.parametrize(
    ("allow_out_of_bounds", "expected_image_size"),
    [(False, (_WIDTH, _HEIGHT)), (True, None)],
)
def test_ai_proposal_uses_out_of_bounds_setting(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
    allow_out_of_bounds: bool,
    expected_image_size: tuple[int, int] | None,
) -> None:
    propose_shapes = Mock(
        return_value=AiAssistProposal(new_shapes=[], matching_existing_shapes=[])
    )
    monkeypatch.setattr(canvas._ai_assist_session, "propose_shapes", propose_shapes)
    canvas.set_allow_out_of_bounds_points(value=allow_out_of_bounds)

    canvas._submit_ai_job(
        channel="preview",
        prompt_kind="points",
        points=[QPointF(1, 1)],
        point_labels=[1],
    )

    assert propose_shapes.call_args.kwargs["image_size"] == expected_image_size


@pytest.mark.parametrize(
    "change_setting",
    [
        pytest.param(
            lambda canvas: canvas.set_ai_model_name(model_name="efficientsam:10m"),
            id="model",
        ),
        pytest.param(
            lambda canvas: canvas.set_ai_output_format(output_format="rectangle"),
            id="output-format",
        ),
        pytest.param(
            lambda canvas: canvas.set_ai_existing_shape_suppression(enabled=True),
            id="existing-shape-suppression",
        ),
    ],
)
def test_changing_ai_assist_setting_clears_highlights(
    *,
    canvas: Canvas,
    change_setting: Callable[[Canvas], None],
) -> None:
    existing = _make_rectangle(label="existing")
    canvas._set_ai_existing_shape_highlights(shapes=[existing])

    change_setting(canvas)

    assert canvas._ai_existing_shape_highlights == []


def test_changing_polygon_detail_requests_preview_repaint(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    update = Mock()
    monkeypatch.setattr(canvas, "update", update)

    canvas.set_ai_polygon_detail(detail=40)

    update.assert_called_once_with()


def test_delete_selected_clears_highlights(*, canvas: Canvas) -> None:
    existing = _make_rectangle(label="existing")
    canvas.load_shapes(shapes=[existing])
    canvas.selected_shapes.append(existing)
    canvas._set_ai_existing_shape_highlights(shapes=[existing])

    canvas.delete_selected()

    assert canvas._ai_existing_shape_highlights == []


def _hover_first_vertex(*, canvas: Canvas, shape: Shape) -> None:
    canvas._set_highlight(hover=_Hover(shape=shape, vertex=0))


def _assert_no_hover(*, canvas: Canvas) -> None:
    assert canvas._hover == _Hover()
    assert canvas._last_hover == _Hover()


def test_movable_selected_shapes_skip_hidden(*, canvas: Canvas) -> None:
    shown = _make_rectangle(label="shown")
    hidden = _make_rectangle(label="hidden")
    canvas.load_shapes(shapes=[shown, hidden])
    canvas.set_hidden_shape_ids(shape_ids=frozenset({hidden.id}))
    canvas.selected_shapes = [shown, hidden]

    assert canvas._movable_selected_shapes() == [shown]


def test_delete_selected_keeps_hidden_shape(*, canvas: Canvas) -> None:
    shown = _make_rectangle(label="shown")
    hidden = _make_rectangle(label="hidden")
    canvas.load_shapes(shapes=[shown, hidden])
    canvas.set_hidden_shape_ids(shape_ids=frozenset({hidden.id}))
    canvas.selected_shapes = [shown, hidden]

    canvas.delete_selected()

    assert canvas.shapes == [hidden]
    assert canvas.selected_shapes == [hidden]


def test_delete_selected_forgets_its_hover(*, canvas: Canvas) -> None:
    shape = _make_rectangle(label="a")
    canvas.load_shapes(shapes=[shape])
    canvas.selected_shapes.append(shape)
    _hover_first_vertex(canvas=canvas, shape=shape)

    canvas.delete_selected()

    _assert_no_hover(canvas=canvas)


def test_hiding_a_shape_forgets_its_hover(*, canvas: Canvas) -> None:
    shape = _make_rectangle(label="a")
    canvas.load_shapes(shapes=[shape])
    _hover_first_vertex(canvas=canvas, shape=shape)

    canvas.set_hidden_shape_ids(shape_ids=frozenset({shape.id}))

    _assert_no_hover(canvas=canvas)


def test_deleting_another_shape_keeps_the_hover(*, canvas: Canvas) -> None:
    hovered = _make_rectangle(label="a")
    other = _make_rectangle(label="b")
    canvas.load_shapes(shapes=[hovered, other])
    _hover_first_vertex(canvas=canvas, shape=hovered)
    canvas.selected_shapes = [other]

    canvas.delete_selected()

    assert canvas._hover.shape is hovered
    assert canvas._hover.vertex == 0


@dataclasses.dataclass
class _AiExistingShapeHighlightHarness:
    canvas: Canvas
    existing: Shape
    new_shape_emissions: list[None]
    no_shapes_emissions: list[None]


@pytest.fixture()
def ai_existing_shape_highlight_harness(
    *,
    canvas: Canvas,
    qtbot: QtBot,
) -> _AiExistingShapeHighlightHarness:
    canvas.pixmap.fill(Qt.GlobalColor.black)
    existing = Shape(
        label="existing",
        shape_type="rectangle",
        points=np.array([[20, 10], [60, 40]], dtype=np.float64),
    )
    canvas.load_shapes(shapes=[existing])
    canvas.set_hidden_shape_ids(shape_ids=frozenset({existing.id}))
    canvas.set_ai_existing_shape_suppression(enabled=True)
    canvas.create_mode = "ai_segment"
    canvas.set_editing(value=False)
    canvas._ai_prompt_hint_due = False  # The prompts below skip the press.
    canvas._current = _DraftShape(
        shape_type="points",
        points=(QPointF(0, 0), QPointF(10, 10)),
        point_labels=(2, 3),
    )
    new_shape_emissions: list[None] = []
    no_shapes_emissions: list[None] = []
    canvas.edited.connect(lambda _shapes: new_shape_emissions.append(None))
    canvas.inference_produced_no_shapes.connect(
        lambda: no_shapes_emissions.append(None)
    )
    canvas.resize(_WIDTH, _HEIGHT)
    with qtbot.waitExposed(canvas):
        canvas.show()
    return _AiExistingShapeHighlightHarness(
        canvas=canvas,
        existing=existing,
        new_shape_emissions=new_shape_emissions,
        no_shapes_emissions=no_shapes_emissions,
    )


@pytest.mark.parametrize("clear_action", ["edit", "pointer", "wheel", "key"])
def test_finalize_existing_only_inference_highlights_hidden_shape(
    *,
    ai_existing_shape_highlight_harness: _AiExistingShapeHighlightHarness,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    clear_action: str,
) -> None:
    harness = ai_existing_shape_highlight_harness
    canvas = harness.canvas

    def propose_shapes(
        *, existing_shapes: list[Shape], **_: object
    ) -> AiAssistProposal:
        assert existing_shapes == [harness.existing]
        return AiAssistProposal(
            new_shapes=[],
            matching_existing_shapes=[harness.existing],
        )

    monkeypatch.setattr(
        canvas._ai_assist_session,
        "propose_shapes",
        propose_shapes,
    )

    canvas._finalize()

    assert canvas.shapes == [harness.existing]
    assert canvas._current is None
    assert harness.new_shape_emissions == []
    assert harness.no_shapes_emissions == []
    highlight = canvas.grab().toImage().pixelColor(30, 20)
    assert highlight.red() > highlight.green() > highlight.blue()

    if clear_action == "edit":
        canvas.set_editing()
    elif clear_action == "pointer":
        qtbot.mouseClick(
            canvas,
            Qt.MouseButton.RightButton,
            pos=QtCore.QPoint(80, 20),
        )
    elif clear_action == "key":
        qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    else:
        canvas.wheelEvent(
            QtGui.QWheelEvent(
                QPointF(80, 20),
                QPointF(80, 20),
                QtCore.QPoint(),
                QtCore.QPoint(0, 120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,  # noqa: FBT003 -- QWheelEvent takes inverted positionally
            )
        )

    cleared = canvas.grab().toImage().pixelColor(30, 20)
    assert cleared == QtGui.QColor(Qt.GlobalColor.black)


def test_finalize_mixed_inference_adds_new_and_highlights_existing(
    *,
    ai_existing_shape_highlight_harness: _AiExistingShapeHighlightHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = ai_existing_shape_highlight_harness
    canvas = harness.canvas
    inferred = Shape(
        shape_type="rectangle",
        points=np.array([[70, 20], [80, 30]], dtype=np.float64),
    )
    monkeypatch.setattr(
        canvas,
        "_propose_ai_shapes",
        lambda **_: AiAssistProposal(
            new_shapes=[inferred],
            matching_existing_shapes=[harness.existing],
        ),
    )

    canvas._finalize()

    assert canvas.shapes == [harness.existing, inferred]
    assert harness.new_shape_emissions == [None]
    assert harness.no_shapes_emissions == []
    highlight = canvas.grab().toImage().pixelColor(30, 20)
    assert highlight.red() > highlight.green() > highlight.blue()


@pytest.mark.parametrize("create_mode", ["point", "ai_segment"])
def test_finalize_paints_new_shape_before_notifying(
    *,
    canvas: Canvas,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    create_mode: str,
) -> None:
    inferred = Shape(
        shape_type="polygon",
        points=np.array([(1, 1), (9, 1), (9, 9)], dtype=np.float64),
    )
    monkeypatch.setattr(
        canvas,
        "_propose_ai_shapes",
        lambda **_: AiAssistProposal(
            new_shapes=[inferred],
            matching_existing_shapes=[],
        ),
    )
    with qtbot.waitExposed(canvas):
        canvas.show()

    painted_shape_counts: list[int] = []
    render_canvas = canvas._render_canvas

    def record_then_render() -> None:
        painted_shape_counts.append(len(canvas.shapes))
        render_canvas()

    monkeypatch.setattr(canvas, "_render_canvas", record_then_render)
    counts_when_notified: list[int] = []

    def label(shapes: list[Shape]) -> list[Shape]:
        counts_when_notified.extend(painted_shape_counts)
        return shapes

    canvas.label_new_shapes = label

    canvas.create_mode = create_mode
    if create_mode == "point":
        canvas._current = _DraftShape(
            shape_type="point",
            points=(QPointF(5, 5),),
            point_labels=(1,),
        )
    else:
        canvas._current = _DraftShape(
            shape_type="points",
            points=(QPointF(0, 0), QPointF(10, 10)),
            point_labels=(2, 3),
        )
    canvas._finalize()

    assert counts_when_notified == [1]


def test_finalize_reports_inference_error_and_cancels(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A model error while committing an AI shape must not crash _finalize: it
    # surfaces a non-fatal inference_failed signal, cancels the in-progress
    # shape, and does not masquerade as an empty-inference result.
    def _raise(**_: object) -> list[Shape]:
        raise RuntimeError("boom")

    monkeypatch.setattr(canvas, "_propose_ai_shapes", _raise)
    canvas.create_mode = "ai_segment"
    canvas._current = _DraftShape(
        shape_type="points",
        points=(QPointF(0, 0), QPointF(10, 10)),
        point_labels=(2, 3),
    )
    failed: list[str] = []
    no_shapes: list[None] = []
    canvas.inference_failed.connect(failed.append)
    canvas.inference_produced_no_shapes.connect(lambda: no_shapes.append(None))

    canvas._finalize()

    assert failed == ["RuntimeError: boom"]
    assert no_shapes == []
    assert canvas._current is None
    assert canvas.shapes == []


def test_slow_finalize_rings_last_point_and_esc_drops_its_result(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    worker = _worker(canvas=canvas)
    worker.annotations = [
        osam.types.Annotation(
            bounding_box=osam.types.BoundingBox(xmin=0, ymin=0, xmax=10, ymax=10),
            mask=np.ones((11, 11), dtype=bool),
        )
    ]
    worker.paused = True
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points",
        points=(QPointF(0, 0), QPointF(30, 20)),
        point_labels=(2, 3),
    )

    canvas._finalize()

    assert canvas.is_ai_finalizing
    assert canvas._ai_progress_rect() is None  # a fast answer shows no ring
    qtbot.waitUntil(lambda: canvas._ai_progress_rect() is not None, timeout=1000)
    rect = canvas._ai_progress_rect()
    assert rect is not None
    assert rect.contains(
        canvas.transform_image_point_to_widget(point=QPointF(30, 20)).toPoint()
    )

    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    worker.resume()

    assert canvas._ai_progress_rect() is None
    assert canvas._current is None
    assert canvas.shapes == []


@pytest.mark.parametrize(
    ("change", "n_new_requests"),
    [
        pytest.param(
            {"label": "renamed", "group_id": 7, "locked": True}, 0, id="label"
        ),
        pytest.param({"points": np.array([[1.0, 1.0], [9.0, 9.0]])}, 2, id="points"),
        pytest.param({"shape_type": "rectangle"}, 2, id="shape_type"),
        pytest.param({"mask": np.eye(9, dtype=bool)}, 2, id="mask"),
    ],
)
def test_ai_segment_prompt_runs_again_only_when_shape_geometry_changes(
    *, canvas: Canvas, change: dict[str, object], n_new_requests: int
) -> None:
    shape = Shape(
        label="a",
        shape_type="mask",
        points=np.array([[0.0, 0.0], [8.0, 8.0]]),
        mask=np.ones((9, 9), dtype=bool),
    )
    canvas.load_shapes(shapes=[shape])
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(5, 5),), point_labels=(1,)
    )
    canvas._line = _DraftShape(
        shape_type="points", points=(QPointF(6, 6),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()
    requests = _worker(canvas=canvas).requests
    n_requests = len(requests)

    canvas.replace_shapes(shapes=[dataclasses.replace(shape, **change)])
    canvas._refresh_ai_segment_preview()

    assert len(requests) == n_requests + n_new_requests


def test_ai_segment_prompt_runs_again_when_shapes_are_reordered(
    *, canvas: Canvas
) -> None:
    shapes = [
        Shape(
            label=label,
            shape_type="rectangle",
            points=np.array([[0.0, 0.0], [x, x]]),
        )
        for label, x in (("a", 8.0), ("b", 9.0))
    ]
    prompt = _DraftShape(
        shape_type="points", points=(QPointF(5, 5),), point_labels=(1,)
    )
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas.load_shapes(shapes=shapes)
    canvas._current = prompt
    canvas._line = _DraftShape(
        shape_type="points", points=(QPointF(6, 6),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()
    requests = _worker(canvas=canvas).requests
    n_requests = len(requests)

    canvas.load_shapes(shapes=shapes[::-1])
    canvas._current = prompt
    canvas._refresh_ai_segment_preview()

    assert len(requests) == n_requests + 2


def test_slow_ai_segment_result_rings_last_placed_point(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    worker = _worker(canvas=canvas)
    worker.paused = True
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(30, 20),), point_labels=(1,)
    )

    canvas._refresh_ai_segment_preview()

    assert canvas._ai_progress_rect() is None  # a fast answer shows no ring
    qtbot.waitUntil(lambda: canvas._ai_progress_rect() is not None, timeout=1000)
    # A guess for the moved cursor leaves the ring on the click it waits for.
    canvas._line = _DraftShape(
        shape_type="points", points=(QPointF(5, 5),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()
    rect = canvas._ai_progress_rect()
    assert rect is not None
    assert rect.contains(
        canvas.transform_image_point_to_widget(point=QPointF(30, 20)).toPoint()
    )

    worker.resume()

    assert canvas._ai_progress_rect() is None

    # A slow guess alone never rings: the next one replaces it.
    worker.paused = True
    canvas._line = _DraftShape(
        shape_type="points", points=(QPointF(6, 6),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()
    assert canvas._ai_preview_job is not None
    qtbot.wait(500)
    assert canvas._ai_progress_rect() is None

    # Esc leaves a stale result in flight; the next click still rings.
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(35, 20),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()
    assert canvas._ai_result_job is not None
    canvas._current = None
    canvas._refresh_ai_segment_preview()
    qtbot.waitUntil(lambda: not canvas._ai_progress_timer.isActive(), timeout=1000)
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(40, 10),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()
    assert canvas._ai_progress_timer.isActive()
    assert canvas._ai_progress_rect() is None  # the delay starts over
    qtbot.waitUntil(lambda: canvas._ai_progress_rect() is not None, timeout=1000)


@pytest.mark.parametrize(
    "leave", [{"value": False, "create_mode": "polygon"}, {"value": True}]
)
def test_slow_ai_segment_preview_ring_ends_on_leaving_ai_segment(
    *, canvas: Canvas, qtbot: QtBot, leave: dict[str, object]
) -> None:
    _worker(canvas=canvas).paused = True
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(30, 20),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()
    qtbot.waitUntil(lambda: canvas._ai_progress_rect() is not None, timeout=1000)

    canvas.set_editing(**leave)  # ty: ignore[invalid-argument-type]

    assert canvas._ai_progress_rect() is None
    qtbot.waitUntil(lambda: not canvas._ai_progress_timer.isActive(), timeout=1000)


def _ai_find_all_draft(
    *, shapes: list[Shape], points: list[list[float]], point_labels: list[int]
) -> _AiFindAllDraft:
    return _AiFindAllDraft(
        points=np.array(points),
        point_labels=np.array(point_labels),
        shapes=shapes,
        query="",
        propose=Mock(),
        output_format="polygon",
    )


def test_ai_find_all_results_have_white_edge_and_examples_keep_line_color(
    *, canvas: Canvas
) -> None:
    canvas.set_editing(value=False, create_mode="ai_find_all")
    # The chips would cover the probes.
    canvas._ai_suggestion_hint = lambda: None  # ty: ignore[invalid-assignment]
    canvas._ai_prompt_hint = lambda: None  # ty: ignore[invalid-assignment]
    canvas._ai_find_all_draft = _ai_find_all_draft(
        shapes=[
            Shape(shape_type="rectangle", points=np.array([[10.0, 10.0], [40.0, 40.0]]))
        ],
        points=[[60.0, 10.0], [90.0, 40.0]],
        point_labels=[2, 3],
    )

    image = canvas.grab().toImage()

    result_edge = image.pixelColor(25, 9)  # outside the fill
    assert min(result_edge.red(), result_edge.green(), result_edge.blue()) > 200
    example_edge = image.pixelColor(75, 9)
    # The shipped line colour is half-transparent green, so its blend with the
    # background varies; it only has to stay green, not turn white.
    assert example_edge.green() > max(example_edge.red(), example_edge.blue())


@pytest.mark.parametrize(
    ("create_mode", "draft", "color"),
    [
        (
            "ai_segment",
            _DraftShape(
                shape_type="points",
                points=(QPointF(10, 10), QPointF(40, 40)),
                point_labels=(2, 3),
            ),
            (0, 255, 0),
        ),
        (
            "ai_find_all",
            _DraftShape(
                shape_type="rectangle",
                points=(QPointF(10, 10), QPointF(40, 40)),
                point_labels=(1, 1),
            ),
            (0, 255, 0),
        ),
        (
            "ai_find_all",
            _DraftShape(
                shape_type="rectangle",
                points=(QPointF(10, 10), QPointF(40, 40)),
                point_labels=(0, 0),
            ),
            (255, 0, 0),
        ),
    ],
)
def test_prompt_box_being_drawn_is_a_dashed_guide(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
    create_mode: str,
    draft: _DraftShape,
    color: tuple[int, int, int],
) -> None:
    drawn: list[tuple[str, Qt.PenStyle, tuple[int, int, int]]] = []

    def record(*, shape: Shape, context: ShapeRenderContext, **_: object) -> None:
        line = context.palette.line
        drawn.append(
            (
                shape.shape_type,
                context.line_style,
                (line.red(), line.green(), line.blue()),
            )
        )

    monkeypatch.setattr("labelme._widgets._canvas.render_shape", record)
    canvas.set_editing(value=False, create_mode=create_mode)
    canvas._current = draft

    canvas.grab()

    assert ("rectangle", Qt.PenStyle.DashLine, color) in drawn


@pytest.mark.parametrize(("label", "color"), [(2, (0, 255, 0)), (4, (255, 0, 0))])
def test_ai_find_all_example_boxes_are_dashed_and_counter_ones_red(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
    label: int,
    color: tuple[int, int, int],
) -> None:
    drawn: list[tuple[Qt.PenStyle, tuple[int, int, int]]] = []

    def record(*, context: ShapeRenderContext, **_: object) -> None:
        line = context.palette.line
        if not context.fill:
            drawn.append((context.line_style, (line.red(), line.green(), line.blue())))

    monkeypatch.setattr("labelme._widgets._canvas.render_shape", record)
    canvas.set_editing(value=False, create_mode="ai_find_all")
    canvas._ai_find_all_draft = _ai_find_all_draft(
        shapes=[], points=[[60.0, 10.0], [90.0, 40.0]], point_labels=[label, label + 1]
    )

    canvas.grab()

    assert drawn == [(Qt.PenStyle.DashLine, color)]


def test_points_preview_hides_failed_and_empty_predictions(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Repeated failed prompts report once; a successful prompt re-arms errors.
    behavior = {"fail": True}

    def _maybe_raise(**_: object) -> AiAssistProposal:
        if behavior["fail"]:
            raise RuntimeError("boom")
        return AiAssistProposal(new_shapes=[], matching_existing_shapes=[])

    monkeypatch.setattr(canvas, "_propose_ai_shapes", _maybe_raise)
    canvas.create_mode = "ai_segment"
    canvas._line = _DraftShape(
        shape_type="points", points=(QPointF(5, 5),), point_labels=(1,)
    )
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(0, 0),), point_labels=(1,)
    )
    failed: list[str] = []
    canvas.inference_failed.connect(failed.append)

    canvas._refresh_ai_segment_preview()
    assert canvas._ai_segment_preview == []
    canvas._line = dataclasses.replace(canvas._line, points=(QPointF(5, 6),))
    canvas._refresh_ai_segment_preview()
    assert canvas._ai_segment_preview == []
    assert failed == ["RuntimeError: boom"]

    behavior["fail"] = False
    canvas._line = dataclasses.replace(canvas._line, points=(QPointF(6, 6),))
    canvas._refresh_ai_segment_preview()
    assert canvas._ai_segment_preview == []
    behavior["fail"] = True
    canvas._line = dataclasses.replace(canvas._line, points=(QPointF(7, 7),))
    canvas._refresh_ai_segment_preview()
    assert canvas._ai_segment_preview == []
    assert failed == ["RuntimeError: boom", "RuntimeError: boom"]


def test_ai_segment_fills_the_guess_and_edges_the_result(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def triangle(x: int) -> Shape:
        return Shape(
            shape_type="polygon",
            points=np.array([(x, 10), (x + 20, 10), (x + 20, 30)], dtype=np.float64),
        )

    # The clicks' result on the left, the cursor's guess on the right.
    monkeypatch.setattr(
        canvas,
        "_propose_ai_shapes",
        lambda *, job, **_: AiAssistProposal(
            new_shapes=[triangle(10 if job.channel == "result" else 60)],
            matching_existing_shapes=[],
        ),
    )
    canvas.create_mode = "ai_segment"
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(5, 5),), point_labels=(1,)
    )
    canvas._line = _DraftShape(
        shape_type="points", points=(QPointF(6, 6),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()

    def draw() -> QtGui.QImage:
        image = QtGui.QImage(_WIDTH, _HEIGHT, QtGui.QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.black)
        painter = QtGui.QPainter(image)
        canvas._draw_preview_overlay_layer(painter)
        painter.end()
        return image

    image = draw()
    guess_fill = image.pixelColor(74, 16)
    assert guess_fill.green() > guess_fill.red() and guess_fill.green() > 0
    assert image.pixelColor(65, 9) == QtGui.QColor(Qt.GlobalColor.black)  # no edge
    result_edge = image.pixelColor(15, 9)
    assert min(result_edge.red(), result_edge.green(), result_edge.blue()) > 200
    assert image.pixelColor(30, 30) != QtGui.QColor(Qt.GlobalColor.black)  # vertex
    assert image.pixelColor(24, 16) == QtGui.QColor(Qt.GlobalColor.black)

    # With no guess, the result fills.
    canvas._ai_segment_preview = None
    fill = draw().pixelColor(24, 16)
    assert fill.green() > fill.red() and fill.green() > fill.blue()


def test_ai_segment_mask_result_fills_only_without_a_guess(*, canvas: Canvas) -> None:
    canvas.create_mode = "ai_segment"
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(5, 5),), point_labels=(1,)
    )
    canvas._ai_segment_result = [
        Shape(
            shape_type="mask",
            points=np.array([(10, 10), (29, 29)], dtype=np.float64),
            mask=np.ones((20, 20), dtype=bool),
        )
    ]
    guess = Shape(
        shape_type="mask",
        points=np.array([(60, 10), (79, 29)], dtype=np.float64),
        mask=np.ones((20, 20), dtype=bool),
    )

    def draw(*, guesses: list[Shape] | None) -> QtGui.QImage:
        canvas._ai_segment_preview = guesses
        image = QtGui.QImage(_WIDTH, _HEIGHT, QtGui.QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.black)
        painter = QtGui.QPainter(image)
        canvas._draw_ai_segment_proposals(painter=painter)
        painter.end()
        return image

    image = draw(guesses=[guess])
    assert image.pixelColor(20, 20) == QtGui.QColor(Qt.GlobalColor.black)
    assert image.pixelColor(70, 20).green() > 0  # the guess, in the draft colour
    assert draw(guesses=None).pixelColor(20, 20).green() > 0
    # An empty guess is a click there giving nothing, so it still hides the fill.
    assert draw(guesses=[]).pixelColor(20, 20) == QtGui.QColor(Qt.GlobalColor.black)


def test_ai_segment_guess_skips_polygons_and_polygon_detail(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    formats: list[str] = []

    def propose_shapes(
        self: AiAssistSession, *, shown_as_mask: bool, **_: object
    ) -> AiAssistProposal:
        formats.append("mask" if shown_as_mask else self.output_format)
        return AiAssistProposal(new_shapes=[], matching_existing_shapes=[])

    monkeypatch.setattr(AiAssistSession, "propose_shapes", propose_shapes)
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(5, 5),), point_labels=(1,)
    )
    canvas._line = _DraftShape(
        shape_type="points", points=(QPointF(6, 6),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()
    assert sorted(formats) == ["mask", "polygon"]

    formats.clear()
    canvas.set_ai_polygon_detail(detail=10)
    canvas._refresh_ai_segment_preview()
    assert formats == ["polygon"]

    formats.clear()
    canvas.set_ai_output_format(output_format="rectangle")
    canvas._refresh_ai_segment_preview()
    assert formats == ["rectangle"]


def test_ai_segment_guess_is_made_again_when_the_output_becomes_a_mask(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    proposals: list[tuple[str, bool]] = []

    def propose_shapes(
        self: AiAssistSession, *, shown_as_mask: bool, **_: object
    ) -> AiAssistProposal:
        proposals.append((self.output_format, shown_as_mask))
        return AiAssistProposal(new_shapes=[], matching_existing_shapes=[])

    monkeypatch.setattr(AiAssistSession, "propose_shapes", propose_shapes)
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(5, 5),), point_labels=(1,)
    )
    canvas._line = _DraftShape(
        shape_type="points", points=(QPointF(6, 6),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()

    proposals.clear()
    canvas.set_ai_output_format(output_format="mask")
    canvas._refresh_ai_segment_preview()

    assert sorted(proposals) == [("mask", False), ("mask", True)]


def test_ai_segment_enter_adds_the_filled_result_not_the_guess(
    *, canvas: Canvas
) -> None:
    worker = _worker(canvas=canvas)
    worker.paused = True
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(30, 20),), point_labels=(1,)
    )
    canvas._line = _DraftShape(
        shape_type="points", points=(QPointF(80, 40),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()
    canvas._finalize()

    result, guess, enter = (np.asarray(r.points).tolist() for r in worker.requests)
    assert result == [[30, 20]]
    assert guess == [[30, 20], [80, 40]]
    assert enter == result


def test_ai_segment_click_withdraws_a_queued_guess(*, canvas: Canvas) -> None:
    worker = _worker(canvas=canvas)
    worker.paused = True
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(30, 20),), point_labels=(1,)
    )
    canvas._line = _DraftShape(
        shape_type="points", points=(QPointF(80, 40),), point_labels=(1,)
    )
    canvas._refresh_ai_segment_preview()
    assert [channel for channel, _ in worker._held] == ["result", "preview"]

    # A click places the cursor's point and clears the cursor input.
    canvas._current = canvas._current.add_point(point=QPointF(80, 40), label=1)
    canvas._line = _DraftShape(shape_type="points")
    canvas._refresh_ai_segment_preview()

    assert [channel for channel, _ in worker._held] == ["result", "result"]
    assert canvas._ai_preview_job is None


def test_load_pixmap_rearms_inference_failure_report(*, canvas: Canvas) -> None:
    # A new image is a fresh inference context: a previous image's latched
    # failure must not mute the first failure report on the new image.
    canvas._ai_inference_failed = True
    canvas.load_pixmap(pixmap=QtGui.QPixmap(_WIDTH, _HEIGHT))
    assert canvas._ai_inference_failed is False


def test_create_mode_switch_retypes_one_point_partial(*, canvas: Canvas) -> None:
    # Retype must update _current.shape_type and _line.shape_type, but must
    # NOT re-seed _line.points (which would alias both slots and break the
    # next extend click).
    canvas.create_mode = "rectangle"
    canvas._current = _DraftShape(
        shape_type="rectangle", points=(QPointF(10, 10),), point_labels=(1,)
    )
    canvas._line = _DraftShape(
        shape_type="rectangle",
        points=(QPointF(10, 10), QPointF(50, 30)),
        point_labels=(1, 1),
        closed=True,
    )

    canvas.create_mode = "polygon"

    assert canvas._current is not None
    assert canvas._current.shape_type == "polygon"
    assert canvas._current.points == (QPointF(10, 10),)
    assert canvas._line.shape_type == "polygon"
    assert canvas._line.points == (QPointF(10, 10), QPointF(50, 30))
    assert canvas._line.point_labels == (1, 1)


def test_create_mode_switch_cancels_multi_point_partial_with_new_mode_observable(
    *,
    canvas: Canvas,
) -> None:
    # Multi-point partial cancels, and listeners on busy_changed must
    # observe the new create_mode synchronously.
    canvas.create_mode = "polygon"
    canvas._current = _DraftShape(
        shape_type="polygon",
        points=(QPointF(10, 10), QPointF(20, 20)),
        point_labels=(1, 1),
    )
    emissions: list[bool] = []
    observed_modes: list[str] = []

    def listener() -> None:
        emissions.append(canvas.is_busy)
        observed_modes.append(canvas.create_mode)

    canvas.busy_changed.connect(listener)

    canvas.create_mode = "rectangle"

    assert canvas._current is None
    assert emissions == [False]
    assert observed_modes == ["rectangle"]


def test_create_mode_switch_to_ai_target_cancels_one_point_partial(
    *,
    canvas: Canvas,
) -> None:
    # AI modes carry per-point labels, so a non-AI seed can't be
    # reinterpreted as an AI seed even with only 1 point.
    canvas.create_mode = "rectangle"
    canvas._current = _DraftShape(
        shape_type="rectangle", points=(QPointF(10, 10),), point_labels=(1,)
    )
    emissions: list[bool] = []
    canvas.busy_changed.connect(lambda: emissions.append(canvas.is_busy))

    canvas.create_mode = "ai_segment"

    assert canvas._current is None
    assert emissions == [False]


def test_create_mode_switch_preserves_seed_point_label(*, canvas: Canvas) -> None:
    # Retype must preserve _current.point_labels (a shift-click sets label=0).
    canvas.create_mode = "polygon"
    canvas._current = _DraftShape(
        shape_type="polygon", points=(QPointF(10, 10),), point_labels=(0,)
    )

    canvas.create_mode = "rectangle"

    assert canvas._current is not None
    assert canvas._current.point_labels == (0,)


@pytest.mark.parametrize("to_mode", ["rectangle", "circle", "line"])
def test_extend_after_mode_switch_finalizes_at_last_cursor(
    *, canvas: Canvas, to_mode: str
) -> None:
    # After mode switch, the preserved [seed, last_cursor] _line drives
    # extend so finalize commits a non-degenerate shape.
    canvas.create_mode = "rectangle"
    canvas._current = _DraftShape(
        shape_type="rectangle", points=(QPointF(10, 10),), point_labels=(1,)
    )
    canvas._line = _DraftShape(
        shape_type="rectangle",
        points=(QPointF(10, 10), QPointF(50, 30)),
        point_labels=(1, 1),
    )

    canvas.create_mode = to_mode

    event = QtGui.QMouseEvent(
        QtCore.QEvent.Type.MouseButtonPress,
        QPointF(50, 30),
        QPointF(50, 30),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas._extend_current_shape(current=canvas._current, event=event)

    assert canvas._current is None
    assert len(canvas.shapes) == 1
    assert canvas.shapes[0].shape_type == to_mode
    assert canvas.shapes[0].points[0][0] == pytest.approx(10)
    assert canvas.shapes[0].points[0][1] == pytest.approx(10)
    assert canvas.shapes[0].points[1][0] == pytest.approx(50)
    assert canvas.shapes[0].points[1][1] == pytest.approx(30)
    assert canvas.shapes[0].points.shape == (2, 2)


@pytest.mark.parametrize("to_mode", ["polygon", "linestrip", "oriented_rectangle"])
def test_extend_after_mode_switch_grows_partial_at_last_cursor(
    *, canvas: Canvas, to_mode: str
) -> None:
    # Non-finalizing modes grow at last_cursor; for oriented_rectangle the
    # locked first edge has non-zero length.
    canvas.create_mode = "rectangle"
    canvas._current = _DraftShape(
        shape_type="rectangle", points=(QPointF(10, 10),), point_labels=(1,)
    )
    canvas._line = _DraftShape(
        shape_type="rectangle",
        points=(QPointF(10, 10), QPointF(50, 30)),
        point_labels=(1, 1),
    )

    canvas.create_mode = to_mode

    event = QtGui.QMouseEvent(
        QtCore.QEvent.Type.MouseButtonPress,
        QPointF(50, 30),
        QPointF(50, 30),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas._extend_current_shape(current=canvas._current, event=event)

    assert canvas.shapes == []
    assert canvas._current is not None
    if to_mode == "oriented_rectangle":
        assert canvas._current.points[0] == QPointF(10, 10)
        assert canvas._current.points[1] == QPointF(50, 30)
        assert canvas._current.points[0] != canvas._current.points[1]
    else:
        assert canvas._current.points == (QPointF(10, 10), QPointF(50, 30))


def _left_press(*, pos: QPointF, modifiers: Qt.KeyboardModifier) -> QtGui.QMouseEvent:
    return QtGui.QMouseEvent(
        QtCore.QEvent.Type.MouseButtonPress,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        modifiers,
    )


def _start_open_path(*, canvas: Canvas, mode: str, cursor: QPointF) -> _DraftShape:
    canvas.create_mode = mode
    shape_type = _CREATE_MODE_TO_SHAPE_TYPE[canvas.create_mode]
    canvas._current = _DraftShape(
        shape_type=shape_type, points=(QPointF(10, 10),), point_labels=(1,)
    )
    canvas._line = _DraftShape(
        shape_type=shape_type, points=(QPointF(10, 10), cursor), point_labels=(1, 1)
    )
    return canvas._current


def _send_drag_move(
    *,
    canvas: Canvas,
    x: float,
    y: float,
    buttons: Qt.MouseButton = Qt.MouseButton.LeftButton,
) -> None:
    pos = QPointF(x, y)
    QtCore.QCoreApplication.sendEvent(
        canvas,
        QtGui.QMouseEvent(
            QtCore.QEvent.Type.MouseMove,
            pos,
            pos,
            Qt.MouseButton.NoButton,
            buttons,
            Qt.KeyboardModifier.NoModifier,
        ),
    )


@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_drag_keeps_only_corner_vertices_in_existing_shape_type(
    *, canvas: Canvas, qtbot: QtBot, mode: str
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode=mode)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(2, 2))
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(5, 5))
    for x, y in [
        (10, 5),
        (15, 5),
        (20, 6),
        (25, 5),
        (30, 5),
        (30, 10),
        (30, 15),
        (30, 20),
        (31, 25),
        (30, 30),
    ]:
        _send_drag_move(canvas=canvas, x=x, y=y)
    assert canvas._current is not None
    assert len(canvas._current.points) == 12  # The live stroke follows the mouse.
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(30, 35))

    assert canvas._current is not None
    assert canvas._current.points == (
        QPointF(2, 2),
        QPointF(5, 5),
        QPointF(30, 5),
        QPointF(30, 35),
    )
    assert canvas.shapes == []

    qtbot.mouseMove(canvas, pos=QtCore.QPoint(40, 40))
    assert canvas._current is not None
    assert len(canvas._current.points) == 4
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 40))
    qtbot.keyPress(canvas, Qt.Key.Key_Return)
    assert len(canvas.shapes) == 1
    assert canvas.shapes[0].shape_type == mode
    np.testing.assert_array_equal(
        canvas.shapes[0].points,
        [[2, 2], [5, 5], [30, 5], [30, 35], [40, 40]],
    )


@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_undo_during_a_press_ends_the_stroke(
    *, canvas: Canvas, qtbot: QtBot, mode: str
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode=mode)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(30, 10))

    canvas.undo_last_point()
    _send_drag_move(canvas=canvas, x=40, y=20)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(50, 30))

    assert canvas._current is not None
    assert canvas._current.points == (QPointF(10, 10),)


def test_drag_closing_onto_the_origin_keeps_a_corner_inside_the_snap_radius(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="polygon")
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    for x, y in [(28, 20), (28, 28), (20, 28)]:
        _send_drag_move(canvas=canvas, x=x, y=y)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))

    assert len(canvas.shapes) == 1
    np.testing.assert_array_equal(
        canvas.shapes[0].points, [[20, 20], [28, 20], [28, 28], [20, 28]]
    )


@pytest.mark.parametrize("xs", [[25, 29], [22, 25, 27, 29], list(range(21, 30))])
def test_drag_too_short_to_close_keeps_its_release_point(
    *, canvas: Canvas, qtbot: QtBot, xs: list[int]
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="polygon")
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    for x in xs:
        _send_drag_move(canvas=canvas, x=x, y=20)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(29, 20))

    assert canvas.shapes == []
    assert canvas._current is not None
    assert canvas._current.points == (QPointF(20, 20), QPointF(29, 20))


@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_drag_resumed_on_the_last_vertex_shares_it(
    *, canvas: Canvas, qtbot: QtBot, mode: str
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode=mode)
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    _send_drag_move(canvas=canvas, x=40, y=20)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 20))
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 20))
    _send_drag_move(canvas=canvas, x=40, y=30)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 40))

    assert canvas._current is not None
    assert canvas._current.points == (
        QPointF(20, 20),
        QPointF(40, 20),
        QPointF(40, 40),
    )


def test_drag_retracing_onto_the_origin_keeps_the_draft_open(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="polygon")
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    _send_drag_move(canvas=canvas, x=40, y=20)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 20))
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 20))
    for x in [30, 21]:
        _send_drag_move(canvas=canvas, x=x, y=20)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))

    assert canvas.shapes == []
    assert canvas._current is not None
    assert canvas._current.points[-1] == QPointF(20, 20)


def test_densely_sampled_drag_closing_onto_the_origin_keeps_every_corner(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="polygon")
    corners = [(20, 20), (60, 20), (60, 40), (20, 40), (20, 20)]
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    for (x0, y0), (x1, y1) in itertools.pairwise(corners):
        steps = max(abs(x1 - x0), abs(y1 - y0))
        for k in range(1, steps + 1):
            _send_drag_move(
                canvas=canvas,
                x=x0 + (x1 - x0) * k / steps,
                y=y0 + (y1 - y0) * k / steps,
            )
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))

    assert len(canvas.shapes) == 1
    np.testing.assert_array_equal(canvas.shapes[0].points, corners[:-1])


def test_drag_closing_onto_the_origin_keeps_only_the_drawn_corners(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="polygon")
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    for x, y in [(30, 20), (45, 20), (45, 30), (45, 45), (23, 23)]:
        _send_drag_move(canvas=canvas, x=x, y=y)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(21, 21))

    assert len(canvas.shapes) == 1
    np.testing.assert_array_equal(
        canvas.shapes[0].points, [[20, 20], [45, 20], [45, 45]]
    )


@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_click_jitter_does_not_add_vertices_but_drag_does(
    *, canvas: Canvas, qtbot: QtBot, mode: str
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode=mode)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    assert canvas._current is not None
    assert canvas._current.points == (QPointF(10, 10),)

    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 10))
    for x, y in [(21, 10), (20, 11)]:
        _send_drag_move(canvas=canvas, x=x, y=y)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(21, 11))
    assert canvas._current is not None
    assert canvas._current.points == (
        QPointF(10, 10),
        QPointF(20, 10),
    )

    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(30, 10))
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(35, 10))
    assert canvas._current is not None
    assert canvas._current.points == (
        QPointF(10, 10),
        QPointF(20, 10),
        QPointF(30, 10),
        QPointF(35, 10),
    )


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space])
@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_finishing_a_held_stroke_by_key_simplifies_it(
    *, canvas: Canvas, qtbot: QtBot, mode: str, key: Qt.Key
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode=mode)
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 10))
    for x, y in [(30, 10), (40, 10), (40, 20), (40, 30)]:
        _send_drag_move(canvas=canvas, x=x, y=y)
    qtbot.keyPress(canvas, key)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 30))

    assert len(canvas.shapes) == 1
    np.testing.assert_array_equal(
        canvas.shapes[0].points, [[20, 10], [40, 10], [40, 30]]
    )


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space])
def test_cancelled_label_after_a_key_closes_a_held_stroke_prompts_once(
    *, canvas: Canvas, qtbot: QtBot, key: Qt.Key
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="polygon")
    label_prompts: list[None] = []

    def cancel_label(_shapes: list[Shape]) -> None:
        label_prompts.append(None)

    canvas.label_new_shapes = cancel_label
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    for x, y in [(60, 20), (60, 40), (21, 21)]:
        _send_drag_move(canvas=canvas, x=x, y=y)
    qtbot.keyPress(canvas, key)

    assert label_prompts == [None]
    assert canvas._current is not None
    assert canvas.shapes == []


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space])
def test_finish_key_leaves_incomplete_polygon_open(
    *, canvas: Canvas, qtbot: QtBot, key: Qt.Key
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="polygon")
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(60, 20))

    qtbot.keyClick(canvas, key)

    assert canvas.shapes == []
    assert canvas._current is not None
    assert canvas._current.points == (QPointF(20, 20), QPointF(60, 20))


@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_drag_released_outside_the_image_keeps_its_clamped_end(
    *, canvas: Canvas, qtbot: QtBot, mode: str
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode=mode)
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    _send_drag_move(canvas=canvas, x=_WIDTH + 40, y=45)
    qtbot.mouseRelease(
        canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(_WIDTH + 40, 45)
    )

    assert canvas._current is not None
    assert canvas._current.points == (QPointF(20, 20), QPointF(_WIDTH - 1, 45))


@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_lost_release_ends_the_stroke_on_the_next_move(
    *, canvas: Canvas, qtbot: QtBot, mode: str
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode=mode)
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 10))
    for x, y in [(30, 10), (40, 10), (40, 20), (40, 30)]:
        _send_drag_move(canvas=canvas, x=x, y=y)
    _send_drag_move(canvas=canvas, x=50, y=30, buttons=Qt.MouseButton.NoButton)

    assert canvas._stroke_press is None
    assert canvas._current is not None
    assert canvas._current.points == (
        QPointF(20, 10),
        QPointF(40, 10),
        QPointF(40, 30),
    )


@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_click_outside_the_image_adds_one_vertex(
    *, canvas: Canvas, qtbot: QtBot, mode: str
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode=mode)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    outside = QtCore.QPoint(_WIDTH + 20, _HEIGHT - 5)
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=outside)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=outside)

    assert canvas._current is not None
    assert len(canvas._current.points) == 2


@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_live_drag_draws_a_line_without_vertex_markers(
    *, canvas: Canvas, qtbot: QtBot, mode: str
) -> None:
    canvas.pixmap.fill(QtGui.QColor("white"))
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode=mode)
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    _send_drag_move(canvas=canvas, x=20, y=10)
    image = canvas.grab().toImage()
    assert image.pixelColor(20, 6) == QtGui.QColor("white")
    assert image.pixelColor(15, 10) != QtGui.QColor("white")
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 10))


@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_click_release_repaints_the_vertex_markers(
    *, canvas: Canvas, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    canvas.set_editing(value=False, create_mode=mode)
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    updates: list[None] = []
    monkeypatch.setattr(canvas, "update", lambda: updates.append(None))
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))

    assert canvas._draft_render_context(
        selected=False, fill=False, highlight=None, rotation_highlight=None
    ).show_vertices
    assert updates


def test_polygon_drag_shows_origin_close_target_and_release_closes(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.pixmap.fill(QtGui.QColor("black"))
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="polygon")
    origin = QtCore.QPoint(20, 20)
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=origin)
    for x, y in [(60, 20), (60, 40), (21, 21)]:
        _send_drag_move(canvas=canvas, x=x, y=y)

    assert canvas._highlight is not None
    assert canvas._highlight.index == 0
    assert canvas._line.points[1] == QPointF(origin)
    assert canvas.grab().toImage().pixelColor(20, 12) == QtGui.QColor("white")

    new_shape_emissions: list[None] = []
    canvas.edited.connect(lambda _shapes: new_shape_emissions.append(None))
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(21, 21))
    assert canvas._current is None
    assert len(canvas.shapes) == 1
    assert canvas.shapes[0].shape_type == "polygon"
    np.testing.assert_array_equal(
        canvas.shapes[0].points, [[20, 20], [60, 20], [60, 40]]
    )
    assert new_shape_emissions == [None]


def test_polygon_origin_close_target_requires_three_points(*, canvas: Canvas) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="polygon")
    canvas._current = _DraftShape(
        shape_type="polygon",
        points=(QPointF(20, 20), QPointF(60, 20)),
        point_labels=(1, 1),
    )
    assert not canvas._cursor_should_snap_to_polygon_origin(pos=QPointF(21, 21))


def test_cancelled_polygon_label_does_not_finalize_again_on_click_release(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="polygon")
    canvas._current = _DraftShape(
        shape_type="polygon",
        points=(QPointF(20, 20), QPointF(60, 20), QPointF(60, 40)),
        point_labels=(1, 1, 1),
    )
    canvas._line = _DraftShape(
        shape_type="polygon",
        points=(QPointF(60, 40), QPointF(20, 20)),
        point_labels=(1, 1),
    )
    label_prompts: list[None] = []

    def cancel_label(_shapes: list[Shape]) -> None:
        label_prompts.append(None)

    canvas.label_new_shapes = cancel_label
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))

    assert label_prompts == [None]
    assert canvas._current is not None
    assert canvas.shapes == []


@pytest.mark.parametrize("mode", ["polygon", "linestrip"])
def test_extend_open_path_commits_cursor_and_previews_from_it(
    *, canvas: Canvas, mode: str
) -> None:
    current = _start_open_path(canvas=canvas, mode=mode, cursor=QPointF(50, 30))

    canvas._extend_current_shape(
        current=current,
        event=_left_press(
            pos=QPointF(50, 30), modifiers=Qt.KeyboardModifier.NoModifier
        ),
    )

    assert canvas.shapes == []
    assert canvas._current is not None
    assert canvas._current.points == (QPointF(10, 10), QPointF(50, 30))
    assert canvas._line.points[0] == QPointF(50, 30)


@pytest.mark.parametrize(
    "modifiers",
    [
        Qt.KeyboardModifier.ControlModifier,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    ],
    ids=["control", "control-shift"],
)
def test_extend_linestrip_with_control_click_finishes_at_cursor(
    *, canvas: Canvas, modifiers: Qt.KeyboardModifier
) -> None:
    current = _start_open_path(canvas=canvas, mode="linestrip", cursor=QPointF(50, 30))

    canvas._extend_current_shape(
        current=current, event=_left_press(pos=QPointF(50, 30), modifiers=modifiers)
    )

    assert canvas._current is None
    assert len(canvas.shapes) == 1
    assert canvas.shapes[0].shape_type == "linestrip"
    np.testing.assert_array_equal(canvas.shapes[0].points, [[10, 10], [50, 30]])


def test_extend_polygon_on_first_vertex_closes_it(*, canvas: Canvas) -> None:
    canvas.create_mode = "polygon"
    points = (QPointF(10, 10), QPointF(50, 30), QPointF(30, 60))
    canvas._current = _DraftShape(
        shape_type="polygon", points=points, point_labels=(1, 1, 1)
    )
    canvas._line = _DraftShape(
        shape_type="polygon", points=(points[-1], points[0]), point_labels=(1, 1)
    )

    canvas._extend_current_shape(
        current=canvas._current,
        event=_left_press(pos=points[0], modifiers=Qt.KeyboardModifier.NoModifier),
    )

    assert canvas._current is None
    assert len(canvas.shapes) == 1
    np.testing.assert_array_equal(
        canvas.shapes[0].points, [[10, 10], [50, 30], [30, 60]]
    )


def test_undo_last_line_on_point_reports_not_drawing(*, canvas: Canvas) -> None:
    canvas.create_mode = "point"
    canvas.shapes.append(
        Shape(shape_type="point", points=np.array([[10, 10]], dtype=np.float64))
    )
    emissions: list[bool] = []
    canvas.busy_changed.connect(lambda: emissions.append(canvas.is_busy))

    canvas.undo_last_line()

    assert not canvas.shapes
    assert emissions == [False]


def test_undo_last_line_then_click_without_moving_recloses_polygon(
    *, canvas: Canvas
) -> None:
    canvas.create_mode = "polygon"
    canvas.shapes.append(
        Shape(
            shape_type="polygon",
            points=np.array([[10, 10], [50, 30], [30, 60]], dtype=np.float64),
        )
    )

    canvas.undo_last_line()
    assert canvas._current is not None
    # The reopened preview runs back to the first vertex, so a click there
    # closes the polygon again.
    canvas._extend_current_shape(
        current=canvas._current,
        event=_left_press(
            pos=QPointF(10, 10), modifiers=Qt.KeyboardModifier.NoModifier
        ),
    )

    assert canvas._current is None
    assert len(canvas.shapes) == 1
    np.testing.assert_array_equal(
        canvas.shapes[0].points, [[10, 10], [50, 30], [30, 60]]
    )


def test_extend_polygon_with_control_click_keeps_drawing(*, canvas: Canvas) -> None:
    current = _start_open_path(canvas=canvas, mode="polygon", cursor=QPointF(50, 30))

    canvas._extend_current_shape(
        current=current,
        event=_left_press(
            pos=QPointF(50, 30), modifiers=Qt.KeyboardModifier.ControlModifier
        ),
    )

    assert canvas.shapes == []
    assert canvas._current is not None
    assert canvas._current.points == (QPointF(10, 10), QPointF(50, 30))


@pytest.mark.parametrize(
    ("shape_type", "points", "expected"),
    [
        pytest.param("polygon", [(0, 0), (1, 0), (2, 0)], False, id="polygon_valid"),
        pytest.param("polygon", [(0, 0), (1, 0)], True, id="polygon_two_points"),
        pytest.param("polygon", [(0, 0), (0, 0), (0, 0)], True, id="polygon_collapsed"),
        pytest.param("linestrip", [(0, 0), (1, 0)], False, id="linestrip_valid"),
        pytest.param("linestrip", [(0, 0)], True, id="linestrip_one_point"),
        pytest.param("linestrip", [(0, 0), (0, 0)], True, id="linestrip_collapsed"),
        pytest.param("rectangle", [(0, 0), (1, 1)], False, id="rectangle_valid"),
        pytest.param("rectangle", [(0, 0), (0, 1)], True, id="rectangle_zero_width"),
        pytest.param("rectangle", [(0, 0), (1, 0)], True, id="rectangle_zero_height"),
        pytest.param("rectangle", [(0, 0)], True, id="rectangle_one_point"),
        pytest.param("circle", [(0, 0), (1, 0)], False, id="circle_valid"),
        pytest.param("circle", [(0, 0), (0, 0)], True, id="circle_zero_radius"),
        pytest.param("line", [(0, 0), (1, 0)], False, id="line_valid"),
        pytest.param("line", [(0, 0), (0, 0)], True, id="line_zero_length"),
        pytest.param(
            "oriented_rectangle",
            [(0, 0), (1, 0), (1, 1), (0, 1)],
            False,
            id="oriented_rectangle_valid",
        ),
        pytest.param(
            "oriented_rectangle",
            [(0, 0), (0, 0), (0, 0), (0, 0)],
            True,
            id="oriented_rectangle_zero_first_edge",
        ),
        pytest.param(
            "oriented_rectangle",
            [(0, 0), (1, 0), (1, 0), (0, 0)],
            True,
            id="oriented_rectangle_zero_width",
        ),
    ],
)
def test_is_degenerate_draft(
    *, shape_type: ShapeType, points: list[tuple[float, float]], expected: bool
) -> None:
    draft = _DraftShape(
        shape_type=shape_type,
        points=tuple(QPointF(x, y) for x, y in points),
        point_labels=tuple(1 for _ in points),
    )
    assert _is_degenerate_draft(draft=draft) is expected


@pytest.mark.parametrize(
    "point, expected",
    [
        pytest.param((0, 0), False, id="top_left_corner_inside"),
        pytest.param((_WIDTH, _HEIGHT), False, id="bottom_right_corner_inside"),
        pytest.param((_WIDTH / 2, _HEIGHT / 2), False, id="interior_inside"),
        pytest.param((-0.1, _HEIGHT / 2), True, id="left_of_image"),
        pytest.param((_WIDTH / 2, -0.1), True, id="above_image"),
        pytest.param((_WIDTH + 0.1, _HEIGHT / 2), True, id="right_of_image"),
        pytest.param((_WIDTH / 2, _HEIGHT + 0.1), True, id="below_image"),
    ],
)
def test_is_out_of_image(*, point: tuple[float, float], expected: bool) -> None:
    # The image rect is inclusive at both edges: a point exactly on the far
    # width/height boundary counts as inside, since the clamping callers treat
    # the pixmap size as a reachable coordinate rather than an exclusive extent.
    assert (
        _is_out_of_image(point=QPointF(*point), image_size=QSize(_WIDTH, _HEIGHT))
        is expected
    )


@pytest.mark.parametrize("shape_type", ["rectangle", "circle", "line"])
def test_finalize_rejects_degenerate_shape(
    *, canvas: Canvas, shape_type: ShapeType
) -> None:
    # Zero-area / zero-length shapes never enter canvas.shapes; the user gets
    # a clean cancel instead of a silent malformed annotation, and the rejection
    # is announced so the app can surface a status message.
    canvas.create_mode = shape_type
    canvas._current = _DraftShape(
        shape_type=shape_type,
        points=(QPointF(10, 10), QPointF(10, 10)),
        point_labels=(1, 1),
    )
    rejection_emissions: list[None] = []
    canvas.degenerate_shape_rejected.connect(lambda: rejection_emissions.append(None))

    canvas._finalize()

    assert canvas.shapes == []
    assert canvas._current is None
    assert len(rejection_emissions) == 1


def test_finalize_rejects_polygon_with_fewer_than_three_distinct_points(
    *,
    canvas: Canvas,
) -> None:
    canvas.create_mode = "polygon"
    canvas._current = _DraftShape(
        shape_type="polygon",
        points=(QPointF(10, 10), QPointF(20, 20)),
        point_labels=(1, 1),
    )

    canvas._finalize()

    assert canvas.shapes == []
    assert canvas._current is None


def test_retype_draft_into_fresh_shape_type() -> None:
    # dataclasses.replace carries the points over to a distinct draft with the
    # new shape_type; _DraftShape is frozen, so the two share no mutable state.
    original = _DraftShape(
        shape_type="polygon",
        points=(QPointF(10, 10), QPointF(20, 20)),
        point_labels=(1, 1),
    )

    rebuilt = dataclasses.replace(original, shape_type="rectangle")

    assert rebuilt is not original
    assert rebuilt.shape_type == "rectangle"
    assert rebuilt.points == (QPointF(10, 10), QPointF(20, 20))
    assert rebuilt.point_labels == (1, 1)


def test_add_point_appends_point_with_default_label() -> None:
    draft = _DraftShape(shape_type="polygon").add_point(point=QPointF(1, 2))

    assert draft.points == (QPointF(1, 2),)
    assert draft.point_labels == (1,)
    assert draft.closed is False


def test_add_point_appends_with_explicit_label() -> None:
    draft = _DraftShape(shape_type="points").add_point(point=QPointF(3, 4), label=0)

    assert draft.points == (QPointF(3, 4),)
    assert draft.point_labels == (0,)


def test_add_point_autoclose_closes_when_new_point_matches_first() -> None:
    start = _DraftShape(
        shape_type="polygon",
        points=(QPointF(0, 0), QPointF(10, 0), QPointF(10, 10)),
        point_labels=(1, 1, 1),
    )

    closed = start.add_point(point=QPointF(0, 0), autoclose=True)

    assert closed.closed is True
    assert closed.points == start.points  # first point is not re-appended
    assert closed.point_labels == start.point_labels


def test_add_point_autoclose_appends_when_new_point_differs_from_first() -> None:
    start = _DraftShape(
        shape_type="polygon",
        points=(QPointF(0, 0), QPointF(10, 0)),
        point_labels=(1, 1),
    )

    grown = start.add_point(point=QPointF(10, 10), autoclose=True)

    assert grown.closed is False
    assert grown.points == (QPointF(0, 0), QPointF(10, 0), QPointF(10, 10))


def test_add_point_autoclose_on_empty_draft_appends_seed_point() -> None:
    # No first point to match against, so autoclose falls through to a normal append.
    draft = _DraftShape(shape_type="polygon").add_point(
        point=QPointF(5, 5), autoclose=True
    )

    assert draft.closed is False
    assert draft.points == (QPointF(5, 5),)


def test_add_point_without_autoclose_appends_even_when_matching_first() -> None:
    start = _DraftShape(
        shape_type="polygon",
        points=(QPointF(0, 0), QPointF(10, 0)),
        point_labels=(1, 1),
    )

    grown = start.add_point(point=QPointF(0, 0))

    assert grown.closed is False
    assert grown.points == (QPointF(0, 0), QPointF(10, 0), QPointF(0, 0))


def test_pop_point_removes_last_point_and_label() -> None:
    start = _DraftShape(
        shape_type="polygon",
        points=(QPointF(0, 0), QPointF(10, 0)),
        point_labels=(1, 0),
    )

    popped = start.pop_point()

    assert popped.points == (QPointF(0, 0),)
    assert popped.point_labels == (1,)


def test_pop_point_on_empty_draft_returns_same_instance() -> None:
    draft = _DraftShape(shape_type="polygon")

    assert draft.pop_point() is draft


def test_close_and_open_toggle_closed_and_preserve_other_fields() -> None:
    draft = _DraftShape(
        shape_type="polygon",
        points=(QPointF(0, 0), QPointF(10, 0)),
        point_labels=(1, 1),
    )

    closed = draft.close()
    reopened = closed.open()

    assert closed.closed is True
    assert reopened.closed is False
    for toggled in (closed, reopened):
        assert toggled.points == draft.points
        assert toggled.point_labels == draft.point_labels
        assert toggled.shape_type == draft.shape_type


def test_draft_to_shape_carries_shape_type_and_points() -> None:
    draft = _DraftShape(
        shape_type="polygon",
        points=(QPointF(0, 0), QPointF(10, 0), QPointF(10, 10)),
        point_labels=(1, 0, 1),
        closed=True,
    )

    shape = _draft_to_shape(draft=draft)

    assert shape.shape_type == "polygon"
    np.testing.assert_array_equal(
        shape.points, np.array([[0, 0], [10, 0], [10, 10]], dtype=np.float64)
    )


@pytest.mark.parametrize("closed", [True, False])
def test_draft_outline_carries_labels_and_closed(*, closed: bool) -> None:
    draft = _DraftShape(
        shape_type="points",
        points=(QPointF(0, 0), QPointF(10, 0), QPointF(10, 10)),
        point_labels=(1, 0, 1),
        closed=closed,
    )
    context = ShapeRenderContext(
        scale=1.0,
        palette=Palette.from_rgb(rgb=(255, 0, 0)),
        point_size=8,
        point_type="round",
        selected=False,
        fill=False,
        highlight=None,
        rotation_highlight=None,
    )

    outlined = _with_draft_outline(context=context, draft=draft)

    assert outlined.closed is closed
    assert outlined.point_labels == (1, 0, 1)
    assert dataclasses.replace(outlined, closed=True, point_labels=None) == context


def test_open_draft_of_carries_points_and_reopens() -> None:
    shape = Shape(
        shape_type="polygon",
        points=np.array([[0, 0], [10, 0], [10, 10]], dtype=np.float64),
    )

    draft = _open_draft_of(shape=shape)

    assert draft.shape_type == "polygon"
    assert draft.closed is False
    assert draft.points == (QPointF(0, 0), QPointF(10, 0), QPointF(10, 10))
    assert draft.point_labels == (1, 1, 1)


def test_open_draft_and_shape_round_trip_preserves_values() -> None:
    draft = _DraftShape(
        shape_type="points",
        points=(QPointF(1, 2), QPointF(3, 4)),
        point_labels=(1, 1),
        closed=False,
    )

    assert _open_draft_of(shape=_draft_to_shape(draft=draft)) == draft


def test_open_draft_of_labels_every_point_of_a_finished_shape() -> None:
    draft = _DraftShape(
        shape_type="rectangle",
        points=(QPointF(0, 0), QPointF(10, 10)),
        point_labels=(1,),
    )

    reopened = _open_draft_of(shape=_draft_to_shape(draft=draft))

    assert reopened.points == draft.points
    assert reopened.point_labels == (1, 1)


_IMAGE_SIZE: Final[QSize] = QSize(100, 50)


@pytest.mark.parametrize(
    ("p1", "p2", "expected"),
    [
        pytest.param(
            QPointF(50, 25),
            QPointF(150, 25),
            QPointF(100, 25),
            id="interior_to_right_exits_right_edge",
        ),
        pytest.param(
            QPointF(50, 25),
            QPointF(50, -10),
            QPointF(50, 0),
            id="interior_to_top_exits_top_edge",
        ),
        pytest.param(
            QPointF(50, 25),
            QPointF(-10, 25),
            QPointF(0, 25),
            id="interior_to_left_exits_left_edge",
        ),
        pytest.param(
            QPointF(50, 25),
            QPointF(50, 80),
            QPointF(50, 50),
            id="interior_to_bottom_exits_bottom_edge",
        ),
        pytest.param(
            QPointF(0, 25),
            QPointF(-5, 25),
            QPointF(0, 25),
            id="on_left_edge_pushed_left_stays",
        ),
        pytest.param(
            QPointF(50, 0),
            QPointF(50, -5),
            QPointF(50, 0),
            id="on_top_edge_pushed_up_stays",
        ),
        pytest.param(
            QPointF(0, 25),
            QPointF(-5, 35),
            QPointF(0, 35),
            id="on_left_edge_pushed_left_and_down_slides_down_left_edge",
        ),
        pytest.param(
            QPointF(0, 0),
            QPointF(-5, -5),
            QPointF(0, 0),
            id="on_top_left_corner_pushed_diagonally_out_stays",
        ),
        pytest.param(
            QPointF(100, 50),
            QPointF(105, 55),
            QPointF(100, 50),
            id="on_bottom_right_corner_pushed_diagonally_out_stays",
        ),
        pytest.param(
            QPointF(100, 0),
            QPointF(50, -10),
            QPointF(50, 0),
            id="on_top_right_corner_dragged_left_slides_along_top_edge",
        ),
        pytest.param(
            QPointF(0, 50),
            QPointF(60, 55),
            QPointF(60, 50),
            id="on_bottom_left_corner_dragged_right_slides_along_bottom_edge",
        ),
        pytest.param(
            QPointF(100, 0),
            QPointF(120, 25),
            QPointF(100, 25),
            id="on_top_right_corner_dragged_right_slides_along_right_edge",
        ),
        pytest.param(
            QPointF(0, 0),
            QPointF(50, -10),
            QPointF(50, 0),
            id="on_top_left_corner_dragged_right_slides_along_top_edge",
        ),
        pytest.param(
            QPointF(0, 0),
            QPointF(-10, 25),
            QPointF(0, 25),
            id="on_top_left_corner_dragged_down_slides_along_left_edge",
        ),
        pytest.param(
            QPointF(0, 50),
            QPointF(-10, 25),
            QPointF(0, 25),
            id="on_bottom_left_corner_dragged_up_slides_along_left_edge",
        ),
        pytest.param(
            QPointF(100, 50),
            QPointF(50, 60),
            QPointF(50, 50),
            id="on_bottom_right_corner_dragged_left_slides_along_bottom_edge",
        ),
        pytest.param(
            QPointF(100, 50),
            QPointF(110, 25),
            QPointF(100, 25),
            id="on_bottom_right_corner_dragged_up_slides_along_right_edge",
        ),
        pytest.param(
            QPointF(100, 0),
            QPointF(110, -5),
            QPointF(100, 0),
            id="on_top_right_corner_pushed_diagonally_out_stays",
        ),
        pytest.param(
            QPointF(0, 50),
            QPointF(-5, 55),
            QPointF(0, 50),
            id="on_bottom_left_corner_pushed_diagonally_out_stays",
        ),
    ],
)
def test_compute_intersection_edges_image(
    *, p1: QPointF, p2: QPointF, expected: QPointF
) -> None:
    assert (
        _compute_intersection_edges_image(p1=p1, p2=p2, image_size=_IMAGE_SIZE)
        == expected
    )


@pytest.mark.parametrize(
    ("p1", "p2"),
    [
        pytest.param(QPointF(10, 20), QPointF(30, 40), id="top_left_to_bottom_right"),
        pytest.param(QPointF(30, 40), QPointF(10, 20), id="bottom_right_to_top_left"),
        pytest.param(QPointF(30, 20), QPointF(10, 40), id="top_right_to_bottom_left"),
        pytest.param(QPointF(10, 40), QPointF(30, 20), id="bottom_left_to_top_right"),
    ],
)
def test_normalize_bbox_points_returns_top_left_and_bottom_right(
    *, p1: QPointF, p2: QPointF
) -> None:
    assert _normalize_bbox_points(bbox_points=[p1, p2]) == [
        QPointF(10, 20),
        QPointF(30, 40),
    ]


def test_normalize_bbox_points_rejects_wrong_length() -> None:
    with pytest.raises(ValueError, match="Expected 2 points"):
        _normalize_bbox_points(bbox_points=[QPointF(0, 0)])


def test_opposite_corner_in_parallelogram_completes_axis_aligned_square() -> None:
    # Given three corners (0,0), (10,0), (0,10), the fourth opposite (0,0) is (10,10).
    assert _opposite_corner_in_parallelogram(
        opposite_to=QPointF(0, 0),
        neighbor1=QPointF(10, 0),
        neighbor2=QPointF(0, 10),
    ) == QPointF(10, 10)


def test_opposite_corner_in_parallelogram_completes_skewed_parallelogram() -> None:
    # Skewed: anchor (0,0), neighbors (10,0) and (3,5) -> opposite is (13,5).
    assert _opposite_corner_in_parallelogram(
        opposite_to=QPointF(0, 0),
        neighbor1=QPointF(10, 0),
        neighbor2=QPointF(3, 5),
    ) == QPointF(13, 5)


def test_project_oriented_rectangle_corners_axis_aligned() -> None:
    perp, para = _project_oriented_rectangle_corners(
        anchor=QPointF(0, 0),
        edge_axis=QPointF(10, 0),
        moving=QPointF(10, 4),
    )
    assert (perp.x(), perp.y()) == pytest.approx((0.0, 4.0))
    assert (para.x(), para.y()) == pytest.approx((10.0, 0.0))


def test_project_oriented_rectangle_corners_with_cursor_off_locked_edge() -> None:
    # Locked edge from (0,0) to (10,0); cursor at (15,4) projects perpendicular
    # to the edge axis at (0,4); para corner balances the parallelogram.
    perp, para = _project_oriented_rectangle_corners(
        anchor=QPointF(0, 0),
        edge_axis=QPointF(10, 0),
        moving=QPointF(15, 4),
    )
    assert (perp.x(), perp.y()) == pytest.approx((0.0, 4.0))
    assert (para.x(), para.y()) == pytest.approx((15.0, 0.0))


def test_reproject_oriented_rectangle_clips_degenerate_projection() -> None:
    corners = tuple(
        QPointF(*point) for point in [(20, 10), (30, 20), (20, 30), (10, 20)]
    )

    new_corners = _reproject_oriented_rectangle_corners(
        corners=corners,
        vertex_index=1,
        pos=QPointF(-30, 0),
        image_size=QSize(_WIDTH, _HEIGHT),
        allow_out_of_bounds=False,
    )

    for corner in new_corners:
        assert 0 <= corner.x() <= _WIDTH
        assert 0 <= corner.y() <= _HEIGHT


@pytest.mark.parametrize(
    ("pos", "opposite_vertex", "expected"),
    [
        pytest.param((10, 4), (0, 0), (4.0, 4.0), id="wider_than_tall_snaps_to_height"),
        pytest.param((4, 10), (0, 0), (4.0, 4.0), id="taller_than_wide_snaps_to_width"),
        pytest.param((-10, 4), (0, 0), (-4.0, 4.0), id="preserves_negative_x_sign"),
        pytest.param((10, -4), (0, 0), (4.0, -4.0), id="preserves_negative_y_sign"),
        pytest.param((-10, -4), (0, 0), (-4.0, -4.0), id="preserves_both_signs"),
        pytest.param((5, 5), (2, 3), (4.0, 5.0), id="offsets_from_opposite_vertex"),
        pytest.param((6, 6), (2, 2), (6.0, 6.0), id="already_square_is_unchanged"),
        pytest.param((0, 5), (0, 0), (0.0, 0.0), id="collapses_when_one_axis_is_zero"),
        pytest.param((0, 0), (0, 0), (0.0, 0.0), id="zero_delta_stays_put"),
        pytest.param((5, 0), (0, 0), (0.0, 0.0), id="horizontal_collapses"),
        pytest.param((7.75, -2.5), (1.25, 3.25), (7.0, -2.5), id="fractional"),
    ],
)
def test_snap_cursor_pos_for_square(
    *,
    pos: tuple[float, float],
    opposite_vertex: tuple[float, float],
    expected: tuple[float, float],
) -> None:
    result = _snap_cursor_pos_for_square(
        pos=QPointF(*pos), opposite_vertex=QPointF(*opposite_vertex)
    )
    assert (result.x(), result.y()) == pytest.approx(expected)


def _make_polygon() -> Shape:
    return Shape(
        shape_type="polygon",
        points=np.array([(10, 10), (40, 10), (40, 40), (10, 40)], dtype=np.float64),
    )


def test_add_point_to_edge_repaints(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    shape = _make_polygon()
    canvas.load_shapes(shapes=[shape])
    canvas._last_hover = _Hover(shape=shape, edge=0)
    canvas._prev_move_point = QPointF(25, 10)
    update = Mock()
    monkeypatch.setattr(canvas, "update", update)

    n_before = len(shape.points)
    canvas.add_point_to_edge()

    assert len(canvas.shapes[0].points) == n_before + 1
    update.assert_called_once()  # repaint now, not only on the next mouse move (#890)


def test_remove_selected_point_repaints(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    shape = _make_polygon()
    canvas.load_shapes(shapes=[shape])
    canvas._last_hover = _Hover(shape=shape, vertex=1)
    update = Mock()
    monkeypatch.setattr(canvas, "update", update)

    n_before = len(shape.points)
    canvas.remove_selected_point()

    assert len(canvas.shapes[0].points) == n_before - 1
    update.assert_called_once()  # repaint now, not only on the next mouse move (#890)


def test_reset_view_offset_repaints(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    canvas._view_offset = QPointF(17, 23)
    update = Mock()
    monkeypatch.setattr(canvas, "update", update)

    canvas.reset_view_offset()

    assert canvas.get_view_offset().isNull()
    update.assert_called_once()


def test_reset_state_clears_view_offset(*, canvas: Canvas) -> None:
    canvas._view_offset = QPointF(17, 23)

    canvas.reset_state()

    assert canvas.get_view_offset().isNull()


def test_remove_selected_point_deselects_vertex(*, canvas: Canvas) -> None:
    shape = _make_polygon()
    canvas.load_shapes(shapes=[shape])
    canvas._last_hover = _Hover(shape=shape, vertex=1)
    canvas._hover = _Hover(shape=shape, vertex=1)

    canvas.remove_selected_point()

    assert len(canvas.shapes[0].points) == 3  # the point was removed
    # Vertex is no longer selected, so the next move won't drag the neighbor (#968).
    assert not canvas._is_vertex_selected()


def test_remove_selected_point_is_its_own_undo_step(*, canvas: Canvas) -> None:
    canvas.load_shapes(shapes=[_make_polygon()])
    shape = canvas.shapes[0]
    canvas._last_hover = _Hover(shape=shape, vertex=1)
    edits: list[list[Shape]] = []
    canvas.edited.connect(edits.append)

    canvas.remove_selected_point()

    assert [[len(s.points) for s in shapes] for shapes in edits] == [[3]]
    assert not canvas.is_interacting


def test_load_shapes_forgets_the_last_hovered_shape(*, canvas: Canvas) -> None:
    shape = _make_polygon()
    canvas.load_shapes(shapes=[shape])
    canvas._last_hover = _Hover(shape=shape, vertex=1)

    canvas.load_shapes(shapes=[dataclasses.replace(shape)])

    # Undo reloads copies; the old object must not stay an edit target.
    assert not canvas.remove_selected_point()
    assert len(canvas.shapes[0].points) == 4


def _drag(
    *,
    qtbot: QtBot,
    canvas: Canvas,
    start: QtCore.QPoint,
    end: QtCore.QPoint,
    release: QtCore.QPoint | None = None,
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, modifier, pos=start)
    canvas.mouseMoveEvent(
        QtGui.QMouseEvent(
            QtCore.QEvent.Type.MouseMove,
            QPointF(end),
            QPointF(end),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            modifier,
        )
    )
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, modifier, pos=release or end)


@pytest.mark.parametrize("model_name", ["sam2:small", "sam3:latest"])
def test_ai_segment_combines_clicks_and_one_dragged_box(
    *, canvas: Canvas, qtbot: QtBot, model_name: str
) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.set_ai_model_name(model_name=model_name)
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="ai_segment")

    _drag(
        qtbot=qtbot,
        canvas=canvas,
        start=QtCore.QPoint(10, 10),
        end=QtCore.QPoint(70, 30),
    )
    assert canvas._current is not None
    assert canvas._current.point_labels == (2, 3)
    # A press that moves less than the drag distance is a click.
    _drag(
        qtbot=qtbot,
        canvas=canvas,
        start=QtCore.QPoint(40, 20),
        end=QtCore.QPoint(41, 20),
    )
    qtbot.mouseClick(
        canvas,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ShiftModifier,
        pos=QtCore.QPoint(60, 25),
    )
    assert canvas._current.point_labels == (2, 3, 1, 0)
    # A new box replaces the old one; the points stay.
    _drag(
        qtbot=qtbot,
        canvas=canvas,
        start=QtCore.QPoint(80, 40),
        end=QtCore.QPoint(20, 5),
    )
    assert _worker(canvas=canvas).requests == []

    qtbot.keyClick(canvas, Qt.Key.Key_Return)

    (request,) = _worker(canvas=canvas).requests
    assert request.points is not None
    assert request.point_labels is not None
    np.testing.assert_array_equal(
        request.points, [[40, 20], [60, 25], [20, 5], [80, 40]]
    )
    assert request.point_labels.tolist() == [1, 0, 2, 3]


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_ai_segment_finishes_with_return_or_keypad_enter(
    *, canvas: Canvas, qtbot: QtBot, key: Qt.Key
) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.set_ai_model_name(model_name="sam2:small")
    canvas.set_ai_output_format(output_format="rectangle")
    _worker(canvas=canvas).annotations = [
        osam.types.Annotation(
            bounding_box=osam.types.BoundingBox(xmin=10, ymin=10, xmax=40, ymax=40),
            mask=np.ones((31, 31), dtype=bool),
        )
    ]
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="ai_segment")
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(25, 25))

    qtbot.keyClick(canvas, key)

    (request,) = _worker(canvas=canvas).requests
    assert request.points is not None
    assert request.point_labels is not None
    np.testing.assert_array_equal(request.points, [[25, 25]])
    assert request.point_labels.tolist() == [1]
    assert canvas._current is None
    assert len(canvas.shapes) == 1
    assert canvas.shapes[0].shape_type == "rectangle"
    np.testing.assert_array_equal(canvas.shapes[0].points, [[10, 10], [40, 40]])


def test_ai_segment_undo_removes_the_last_input(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.set_ai_model_name(model_name="sam2:small")
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="ai_segment")
    _drag(
        qtbot=qtbot,
        canvas=canvas,
        start=QtCore.QPoint(10, 10),
        end=QtCore.QPoint(70, 30),
    )
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 20))

    canvas.undo_last_point()
    assert canvas._current is not None
    assert canvas._current.point_labels == (2, 3)
    canvas.undo_last_point()
    assert canvas._current is None


def test_ai_segment_box_ends_where_the_mouse_is_released(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.set_ai_model_name(model_name="sam2:small")
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="ai_segment")

    # The last move stops short of the release.
    _drag(
        qtbot=qtbot,
        canvas=canvas,
        start=QtCore.QPoint(10, 10),
        end=QtCore.QPoint(40, 20),
        release=QtCore.QPoint(70, 30),
    )

    assert canvas._current is not None
    assert canvas._current.points == (QPointF(10, 10), QPointF(70, 30))


def test_ai_segment_escape_mid_drag_drops_the_box(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.set_ai_model_name(model_name="sam2:small")
    canvas.scale = 1.0
    canvas.set_editing(value=False, create_mode="ai_segment")
    end = QtCore.QPoint(70, 30)
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    canvas.mouseMoveEvent(
        QtGui.QMouseEvent(
            QtCore.QEvent.Type.MouseMove,
            QPointF(end),
            QPointF(end),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)

    assert canvas._current is None


def test_ai_preview_follows_input_without_inference_during_paint(
    *, canvas: Canvas, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts: list[list[list[float]]] = []
    pending_previews: list[list[Shape]] = []
    proposal = AiAssistProposal(
        new_shapes=[
            Shape(
                shape_type="polygon",
                points=np.array([[10, 10], [30, 10], [30, 30]]),
            )
        ],
        matching_existing_shapes=[],
    )

    def propose_shapes(*, points: np.ndarray, **_: object) -> AiAssistProposal:
        assert not canvas._painter.isActive()
        pending_previews.append(canvas._ai_segment_result)
        prompts.append(points.tolist())
        return proposal

    monkeypatch.setattr(canvas._ai_assist_session, "propose_shapes", propose_shapes)
    monkeypatch.setattr(canvas, "ensure_ai_model_ready", lambda _: True)
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas.show()
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    qtbot.waitUntil(lambda: len(prompts) == 1)
    assert prompts[-1] == [[10, 10]]
    assert canvas._ai_segment_result == proposal.new_shapes
    assert canvas._ai_segment_preview is None  # no cursor input since the click

    for _ in range(3):
        canvas.grab()
        canvas.update()
        QtCore.QCoreApplication.processEvents()
    canvas.scale = 2
    canvas.grab()
    QtCore.QCoreApplication.processEvents()
    assert len(prompts) == 1

    qtbot.mouseMove(canvas, QtCore.QPoint(40, 40))
    qtbot.waitUntil(lambda: len(prompts) == 2)
    assert prompts[-1] == [[10, 10], [20, 20]]
    # The cursor's guess runs while the clicks' result stays on screen.
    assert pending_previews[-1] == proposal.new_shapes
    assert canvas._ai_segment_preview == proposal.new_shapes

    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 40))
    qtbot.waitUntil(lambda: len(prompts) == 3)
    assert prompts[-1] == [[10, 10], [20, 20]]
    canvas.undo_last_point()
    qtbot.waitUntil(lambda: len(prompts) == 4)
    assert prompts[-1] == [[10, 10]]

    # Cancel before queued work runs: no proposal may revive the discarded draft.
    canvas.set_ai_polygon_detail(detail=50)
    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    QtCore.QCoreApplication.processEvents()
    canvas.grab()
    # The paint's deferred refresh clears what the draft showed.
    qtbot.waitUntil(
        lambda: canvas._ai_segment_result == [] and canvas._ai_segment_preview is None
    )
    QtCore.QCoreApplication.processEvents()
    assert len(prompts) == 4


@pytest.mark.parametrize(
    "change",
    [
        "model",
        "format",
        "detail",
        "suppression",
        "bounds",
        "brightness",
        "hidden",
        "shapes",
    ],
)
def test_ai_preview_refreshes_when_proposal_inputs_change(
    *,
    canvas: Canvas,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    requests: list[dict[str, object]] = []

    def propose_shapes(**kwargs: object) -> AiAssistProposal:
        requests.append(kwargs)
        return AiAssistProposal(new_shapes=[], matching_existing_shapes=[])

    monkeypatch.setattr(canvas._ai_assist_session, "propose_shapes", propose_shapes)
    monkeypatch.setattr(canvas, "ensure_ai_model_ready", lambda _: True)
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas.show()
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    qtbot.waitUntil(lambda: len(requests) == 1)

    if change == "model":
        canvas.set_ai_model_name(model_name="sam:vit_b")
    elif change == "format":
        canvas.set_ai_output_format(output_format="mask")
    elif change == "detail":
        canvas.set_ai_polygon_detail(detail=50)
    elif change == "suppression":
        canvas.set_ai_existing_shape_suppression(enabled=True)
    elif change == "bounds":
        canvas.set_allow_out_of_bounds_points(value=True)
    elif change == "shapes":
        canvas.shapes.append(
            Shape(shape_type="rectangle", points=np.array([[0, 0], [10, 10]]))
        )
        canvas.update()
    elif change == "hidden":
        canvas.hide()
        canvas.set_ai_polygon_detail(detail=50)
        canvas.show()
    else:
        pixmap = QtGui.QPixmap(_WIDTH, _HEIGHT)
        pixmap.fill(Qt.GlobalColor.white)
        canvas.load_pixmap(pixmap=pixmap, clear_shapes=False)
    qtbot.waitUntil(lambda: len(requests) == 2)
    if change == "bounds":
        assert requests[-1]["image_size"] is None
    canvas.grab()
    assert len(requests) == 2


@pytest.mark.parametrize("outcome", ["empty", "error", "cancel", "reset"])
def test_ai_preview_clears_when_replacement_is_unavailable(
    *, canvas: Canvas, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    proposal = AiAssistProposal(
        new_shapes=[
            Shape(
                shape_type="polygon",
                points=np.array([[10, 10], [30, 10], [30, 30]]),
            )
        ],
        matching_existing_shapes=[],
    )
    fail = False

    def propose_shapes(**_: object) -> AiAssistProposal:
        if fail:
            raise RuntimeError("inference failed")
        return proposal

    monkeypatch.setattr(canvas._ai_assist_session, "propose_shapes", propose_shapes)
    monkeypatch.setattr(canvas, "ensure_ai_model_ready", lambda _: True)
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas.show()
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))

    def hover(pos: QPointF) -> None:
        canvas.mouseMoveEvent(
            QtGui.QMouseEvent(
                QtCore.QEvent.Type.MouseMove,
                pos,
                pos,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )

    hover(QPointF(15, 15))
    qtbot.waitUntil(lambda: bool(canvas._ai_segment_preview))

    assert canvas._ai_segment_result == proposal.new_shapes
    assert canvas._ai_segment_preview == proposal.new_shapes
    if outcome == "cancel":
        qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    elif outcome == "reset":
        canvas.reset_state()
    else:
        fail = outcome == "error"
        proposal_before = proposal
        proposal = AiAssistProposal(new_shapes=[], matching_existing_shapes=[])
        hover(QPointF(20, 20))
        qtbot.waitUntil(lambda: not canvas._ai_segment_preview)
        # The clicks did not change, so their result stays.
        assert canvas._ai_segment_result == proposal_before.new_shapes
        return
    canvas.grab()  # A draw refreshes the proposals for the cleared draft.
    qtbot.waitUntil(lambda: not canvas._ai_segment_result)
    assert canvas._ai_segment_preview is None


@pytest.mark.parametrize("clear_action", ["empty", "leave", "create"])
def test_hover_transitions_repaint(
    *, canvas: Canvas, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, clear_action: str
) -> None:
    polygon = _make_polygon()
    rotated = _make_oriented_rectangle(
        corners=[(60, 10), (100, 10), (100, 40), (60, 40)]
    )
    canvas.pixmap = QtGui.QPixmap(140, 60)
    canvas.pixmap.fill(Qt.GlobalColor.white)
    canvas.load_shapes(shapes=[polygon, rotated])
    # Keep the desktop pointer from overwriting the scripted hover targets.
    canvas.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    painted = []
    paint_event = canvas.paintEvent

    def record_paint(event: QtGui.QPaintEvent, /) -> None:
        paint_event(event)
        painted.append(
            tuple(
                canvas._render_context(
                    shape=shape, highlighted=shape is canvas._hover.shape
                )
                for shape in (polygon, rotated)
            )
        )

    monkeypatch.setattr(canvas, "paintEvent", record_paint)
    canvas.show()
    qtbot.waitExposed(canvas)
    qtbot.waitUntil(lambda: bool(painted))
    for point, shape_index, vertex, rotation in [
        (QPointF(10, 10), 0, 0, None),
        (QPointF(25, 10), 0, None, None),
        (QPointF(25, 25), 0, None, None),
        (QPointF(80, 10), 1, None, 1),
        (QPointF(100, 40), 1, 2, None),
    ]:
        painted.clear()
        canvas._refresh_hover_state(
            pointer=canvas.transform_image_point_to_widget(point=point)
        )
        qtbot.waitUntil(lambda: bool(painted))
        active = painted[-1][shape_index]
        inactive = painted[-1][1 - shape_index]
        assert active.fill
        assert (active.highlight.index if active.highlight else None) == vertex
        assert (
            active.rotation_highlight.index if active.rotation_highlight else None
        ) == rotation
        assert not inactive.fill
        assert inactive.highlight is None
        assert inactive.rotation_highlight is None

    painted.clear()
    if clear_action == "empty":
        canvas._refresh_hover_state(
            pointer=canvas.transform_image_point_to_widget(point=QPointF(130, 50))
        )
    elif clear_action == "leave":
        canvas.leaveEvent(QtCore.QEvent(QtCore.QEvent.Type.Leave))
    else:
        canvas.set_editing(value=False)
    qtbot.waitUntil(lambda: bool(painted))
    assert all(
        not context.fill
        and context.highlight is None
        and context.rotation_highlight is None
        for context in painted[-1]
    )
    if clear_action == "empty":
        painted.clear()
        canvas._refresh_hover_state(
            pointer=canvas.transform_image_point_to_widget(point=QPointF(125, 50))
        )
        qtbot.wait(20)
        assert not painted
    if clear_action == "create":
        painted.clear()
        canvas.set_editing(value=True)
        qtbot.waitUntil(lambda: bool(painted))


def _double_click_canvas(
    *,
    qtbot: QtBot,
    canvas: Canvas,
    image_pos: QPointF,
    button: Qt.MouseButton,
) -> None:
    # A real double-click arrives as press, release, double-click, release.
    pos = canvas.transform_image_point_to_widget(point=image_pos).toPoint()
    qtbot.mouseMove(canvas, pos)
    qtbot.mouseClick(canvas, button, pos=pos)
    qtbot.mouseDClick(canvas, button, pos=pos)
    qtbot.mouseRelease(canvas, button, pos=pos)


@pytest.fixture()
def editing_canvas(*, qtbot: QtBot, canvas: Canvas) -> Canvas:
    # Hovering needs mouse-move events, which only a shown widget receives.
    with qtbot.waitExposed(canvas):
        canvas.show()
    canvas.load_shapes(shapes=[_make_polygon()])
    # The main window owns the selection and writes it back like this.
    canvas.selection_changed.connect(
        lambda shapes: setattr(canvas, "selected_shapes", shapes)
    )
    return canvas


@pytest.mark.parametrize(
    "image_pos",
    [
        pytest.param(QPointF(20.0, 20.0), id="inside"),
        # Just outside the outline, so only the hovered vertex finds the shape.
        pytest.param(QPointF(9.0, 9.0), id="vertex"),
    ],
)
@pytest.mark.parametrize("is_selected", [False, True])
def test_double_click_shape_selects_it_and_emits_signal(
    *, qtbot: QtBot, editing_canvas: Canvas, image_pos: QPointF, is_selected: bool
) -> None:
    canvas = editing_canvas
    shape = canvas.shapes[0]
    if is_selected:
        canvas.select_shapes(shapes=[shape])
    emitted = Mock()
    canvas.shape_double_clicked.connect(emitted)

    _double_click_canvas(
        qtbot=qtbot,
        canvas=canvas,
        image_pos=image_pos,
        button=Qt.MouseButton.LeftButton,
    )

    emitted.assert_called_once_with()
    assert canvas.selected_shapes == [shape]


def test_double_click_vertex_selects_its_shape_not_the_enclosing_one(
    *, qtbot: QtBot, editing_canvas: Canvas
) -> None:
    canvas = editing_canvas
    inner = _make_polygon()
    outer = Shape(
        shape_type="rectangle",
        points=np.array([(0, 0), (50, 50)], dtype=np.float64),
    )
    canvas.load_shapes(shapes=[inner, outer])

    _double_click_canvas(
        qtbot=qtbot,
        canvas=canvas,
        image_pos=QPointF(10.0, 10.0),
        button=Qt.MouseButton.LeftButton,
    )

    assert canvas.selected_shapes == [inner]


@pytest.mark.parametrize(
    ("image_pos", "button"),
    [
        pytest.param(QPointF(80.0, 40.0), Qt.MouseButton.LeftButton, id="empty"),
        pytest.param(QPointF(20.0, 20.0), Qt.MouseButton.MiddleButton, id="middle"),
    ],
)
def test_double_click_does_not_emit_signal(
    *,
    qtbot: QtBot,
    editing_canvas: Canvas,
    image_pos: QPointF,
    button: Qt.MouseButton,
) -> None:
    canvas = editing_canvas
    emitted = Mock()
    canvas.shape_double_clicked.connect(emitted)

    _double_click_canvas(qtbot=qtbot, canvas=canvas, image_pos=image_pos, button=button)

    emitted.assert_not_called()


def test_double_click_in_create_mode_finalizes_shape(
    *, qtbot: QtBot, canvas: Canvas
) -> None:
    canvas.set_editing(value=False)
    canvas.create_mode = "polygon"
    canvas._current = _DraftShape(
        points=(QPointF(10.0, 10.0), QPointF(30.0, 10.0), QPointF(20.0, 30.0)),
        point_labels=(1, 1, 1),
    )
    emitted = Mock()
    canvas.shape_double_clicked.connect(emitted)

    pos = canvas.transform_image_point_to_widget(point=QPointF(20.0, 30.0)).toPoint()
    qtbot.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=pos)

    emitted.assert_not_called()
    assert canvas._current is None
    assert len(canvas.shapes) == 1


def test_circle_3p_drawing_lifecycle(*, canvas: Canvas) -> None:
    canvas.set_editing(value=False)
    canvas.create_mode = "circle_3p"
    assert canvas.create_mode == "circle_3p"
    assert canvas._get_create_mode_message() == canvas.tr(
        "Click first point on circumference for circle"
    )

    # Click 1: P1 = (50, 20)
    p1 = QPointF(50.0, 20.0)
    canvas._dispatch_pointer_press(
        pos=p1,
        event=_left_press(pos=p1, modifiers=Qt.KeyboardModifier.NoModifier),
    )
    assert canvas._current is not None
    assert len(canvas._current.points) == 1
    assert canvas._current.points[0] == p1
    assert canvas._get_create_mode_message() == canvas.tr(
        "Click second point on circumference for circle"
    )

    # Move cursor to P2 = (60, 30)
    p2 = QPointF(60.0, 30.0)
    canvas._update_drawing_line(pos=p2, is_shift_pressed=False)
    assert canvas._line.shape_type == "line"
    assert canvas._line.points == (p1, p2)

    # Duplicate point 2 click is ignored (cursor moved back to p1)
    canvas._update_drawing_line(pos=p1, is_shift_pressed=False)
    canvas._dispatch_pointer_press(
        pos=p1,
        event=_left_press(pos=p1, modifiers=Qt.KeyboardModifier.NoModifier),
    )
    assert len(canvas._current.points) == 1

    # Click 2: P2 = (60, 30)
    canvas._update_drawing_line(pos=p2, is_shift_pressed=False)
    canvas._dispatch_pointer_press(
        pos=p2,
        event=_left_press(pos=p2, modifiers=Qt.KeyboardModifier.NoModifier),
    )
    assert len(canvas._current.points) == 2
    assert canvas._current.points[1] == p2
    assert canvas._get_create_mode_message() == canvas.tr(
        "Click third point on circumference to finish circle"
    )

    # Move cursor to collinear point (70, 40)
    collinear_p3 = QPointF(70.0, 40.0)
    canvas._update_drawing_line(pos=collinear_p3, is_shift_pressed=False)
    assert canvas._line.shape_type == "line"

    # Click 3 on collinear point is ignored
    canvas._dispatch_pointer_press(
        pos=collinear_p3,
        event=_left_press(pos=collinear_p3, modifiers=Qt.KeyboardModifier.NoModifier),
    )
    assert canvas._current is not None
    assert len(canvas.shapes) == 0

    # Move cursor to valid non-collinear P3 = (50, 40)
    # Circle through (50, 20), (60, 30), (50, 40):
    # Center is (50, 30), radius is 10.
    p3 = QPointF(50.0, 40.0)
    canvas._update_drawing_line(pos=p3, is_shift_pressed=False)
    assert canvas._line.shape_type == "circle"
    assert canvas._line.points[0].x() == pytest.approx(50.0)
    assert canvas._line.points[0].y() == pytest.approx(30.0)

    # Click 3: commits circumcircle
    canvas._dispatch_pointer_press(
        pos=p3,
        event=_left_press(pos=p3, modifiers=Qt.KeyboardModifier.NoModifier),
    )
    assert canvas._current is None
    assert len(canvas.shapes) == 1
    committed = canvas.shapes[0]
    assert committed.shape_type == "circle"
    assert committed.points[0][0] == pytest.approx(50.0)
    assert committed.points[0][1] == pytest.approx(30.0)
    radius = float(np.linalg.norm(committed.points[1] - committed.points[0]))
    assert radius == pytest.approx(10.0)


@pytest.mark.parametrize("allow_out_of_bounds", [False, True])
def test_circle_3p_center_obeys_the_image_bounds(
    *, canvas: Canvas, allow_out_of_bounds: bool
) -> None:
    canvas.set_allow_out_of_bounds_points(value=allow_out_of_bounds)
    canvas.set_editing(value=False)
    canvas.create_mode = "circle_3p"
    # Nearly collinear, so the circle through them is centered far outside.
    for x, y in [(10.0, 10.0), (20.0, 20.0), (30.0, 31.0)]:
        pos = QPointF(x, y)
        if canvas._current is not None:
            canvas._update_drawing_line(pos=pos, is_shift_pressed=False)
        canvas._dispatch_pointer_press(
            pos=pos,
            event=_left_press(pos=pos, modifiers=Qt.KeyboardModifier.NoModifier),
        )

    assert len(canvas.shapes) == (1 if allow_out_of_bounds else 0)


def test_circle_3p_undo_last_point(*, canvas: Canvas) -> None:
    canvas.set_editing(value=False)
    canvas.create_mode = "circle_3p"

    p1 = QPointF(30.0, 20.0)
    p2 = QPointF(40.0, 30.0)
    canvas._dispatch_pointer_press(
        pos=p1, event=_left_press(pos=p1, modifiers=Qt.KeyboardModifier.NoModifier)
    )
    canvas._update_drawing_line(pos=p2, is_shift_pressed=False)
    canvas._dispatch_pointer_press(
        pos=p2, event=_left_press(pos=p2, modifiers=Qt.KeyboardModifier.NoModifier)
    )
    assert canvas._current is not None
    assert len(canvas._current.points) == 2

    # Undo 1 point -> back to 1 point
    canvas.undo_last_point()
    assert canvas._current is not None
    assert len(canvas._current.points) == 1
    assert canvas._current.points[0] == p1
    assert canvas._line.shape_type == "line"

    # Undo again -> cancels draft
    canvas.undo_last_point()
    assert canvas._current is None


def test_circle_3p_escape_cancels(*, canvas: Canvas) -> None:
    canvas.set_editing(value=False)
    canvas.create_mode = "circle_3p"

    p1 = QPointF(30.0, 20.0)
    canvas._dispatch_pointer_press(
        pos=p1, event=_left_press(pos=p1, modifiers=Qt.KeyboardModifier.NoModifier)
    )
    assert canvas._current is not None

    key_event = QtGui.QKeyEvent(
        QtCore.QEvent.Type.KeyPress,
        Qt.Key.Key_Escape,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas.keyPressEvent(key_event)
    assert canvas._current is None


def _mouse_event(
    *,
    canvas: Canvas,
    kind: QtCore.QEvent.Type,
    image_pos: QPointF,
    buttons: Qt.MouseButton,
) -> QtGui.QMouseEvent:
    pos = canvas.transform_image_point_to_widget(point=image_pos)
    button = Qt.MouseButton.NoButton
    if kind != QtCore.QEvent.Type.MouseMove:
        button = Qt.MouseButton.LeftButton
    return QtGui.QMouseEvent(
        kind, pos, pos, button, buttons, Qt.KeyboardModifier.NoModifier
    )


def _hover_and_drag(
    *,
    canvas: Canvas,
    start: QPointF,
    end: QPointF,
    approach: Sequence[QPointF] = (),
) -> None:
    move = QtCore.QEvent.Type.MouseMove
    no_button = Qt.MouseButton.NoButton
    left = Qt.MouseButton.LeftButton
    for image_pos in [*approach, start]:
        canvas.mouseMoveEvent(
            _mouse_event(
                canvas=canvas, kind=move, image_pos=image_pos, buttons=no_button
            )
        )
    canvas.mousePressEvent(
        _mouse_event(
            canvas=canvas,
            kind=QtCore.QEvent.Type.MouseButtonPress,
            image_pos=start,
            buttons=left,
        )
    )
    canvas.mouseMoveEvent(
        _mouse_event(canvas=canvas, kind=move, image_pos=end, buttons=left)
    )
    canvas.mouseReleaseEvent(
        _mouse_event(
            canvas=canvas,
            kind=QtCore.QEvent.Type.MouseButtonRelease,
            image_pos=end,
            buttons=no_button,
        )
    )


def test_dragging_point_inside_box_commits_move(*, editing_canvas: Canvas) -> None:
    canvas = editing_canvas
    box = Shape(
        shape_type="rectangle",
        points=np.array([(5, 5), (80, 45)], dtype=np.float64),
    )
    point = Shape(shape_type="point", points=np.array([(40, 25)], dtype=np.float64))
    canvas.load_shapes(shapes=[box, point])
    edits: list[list[Shape]] = []
    canvas.edited.connect(edits.append)

    move = QtCore.QEvent.Type.MouseMove
    no_button = Qt.MouseButton.NoButton
    left = Qt.MouseButton.LeftButton
    # Entering the point from the box body hovers the point, not the box.
    canvas.mouseMoveEvent(
        _mouse_event(
            canvas=canvas, kind=move, image_pos=QPointF(20, 20), buttons=no_button
        )
    )
    assert canvas._hover.shape is box
    canvas.mouseMoveEvent(
        _mouse_event(
            canvas=canvas, kind=move, image_pos=QPointF(40, 25), buttons=no_button
        )
    )
    assert canvas._hover.shape is point
    canvas.mousePressEvent(
        _mouse_event(
            canvas=canvas,
            kind=QtCore.QEvent.Type.MouseButtonPress,
            image_pos=QPointF(40, 25),
            buttons=left,
        )
    )
    canvas.mouseMoveEvent(
        _mouse_event(canvas=canvas, kind=move, image_pos=QPointF(90, 40), buttons=left)
    )
    canvas.mouseReleaseEvent(
        _mouse_event(
            canvas=canvas,
            kind=QtCore.QEvent.Type.MouseButtonRelease,
            image_pos=QPointF(90, 40),
            buttons=no_button,
        )
    )

    np.testing.assert_array_equal(
        _latest(canvas=canvas, shape=point).points, [[90, 40]]
    )
    assert edits == [[box, _latest(canvas=canvas, shape=point)]]


@pytest.mark.parametrize(
    "kind",
    [QtCore.QEvent.Type.MouseButtonPress, QtCore.QEvent.Type.MouseButtonDblClick],
    ids=["press", "double_click"],
)
def test_click_on_rotation_handle_selects_its_shape(
    *, editing_canvas: Canvas, kind: QtCore.QEvent.Type
) -> None:
    canvas = editing_canvas
    # The point sits under the rectangle's top rotation handle at (50, 10).
    point = Shape(shape_type="point", points=np.array([(50, 12)], dtype=np.float64))
    rectangle = _make_oriented_rectangle(
        corners=[(20, 10), (80, 10), (80, 40), (20, 40)]
    )
    canvas.load_shapes(shapes=[point, rectangle])
    handle = QPointF(50, 10)
    canvas.mouseMoveEvent(
        _mouse_event(
            canvas=canvas,
            kind=QtCore.QEvent.Type.MouseMove,
            image_pos=handle,
            buttons=Qt.MouseButton.NoButton,
        )
    )
    assert canvas._hover.shape is rectangle
    assert canvas._hover.rotation is not None

    event = _mouse_event(
        canvas=canvas,
        kind=kind,
        image_pos=handle,
        buttons=Qt.MouseButton.LeftButton,
    )
    if kind == QtCore.QEvent.Type.MouseButtonDblClick:
        canvas.mouseDoubleClickEvent(event)
    else:
        canvas.mousePressEvent(event)

    assert canvas.selected_shapes == [rectangle]


@pytest.mark.parametrize(
    ("corners", "start", "end", "expected"),
    [
        pytest.param(
            [(20, 20), (32, 32)],
            (31, 21),
            (46, 36),
            [[20, 36], [46, 32]],
            id="small_box_on_its_marker",
        ),
        pytest.param(
            [(20.5, 20.7), (33.3, 33.5)],
            (30, 24),
            (45, 15),
            [[20.5, 15], [45, 33.5]],
            id="small_box_on_its_marker_rim",
        ),
        pytest.param(
            [(20, 20), (90, 28)],
            (90, 20),
            (95, 12),
            [[20, 12], [95, 28]],
            id="thin_box_on_its_marker_center",
        ),
        pytest.param(
            [(20, 20), (40, 40)],
            (48, 20),
            (51, 10),
            [[20, 10], [51, 40]],
            id="small_box_just_outside",
        ),
        pytest.param(
            [(20, 5), (90, 45)],
            (84, 11),
            (95, 15),
            [[20, 15], [95, 45]],
            id="large_box_top_right_inside_at_epsilon",
        ),
        pytest.param(
            [(20, 5), (90, 45)],
            (26, 39),
            (15, 40),
            [[15, 5], [90, 40]],
            id="large_box_bottom_left_inside_at_epsilon",
        ),
        pytest.param(
            [(10, 20), (90, 23)],
            (90, 11),
            (95, 15),
            [[10, 15], [95, 23]],
            id="thin_box_outside_at_epsilon",
        ),
    ],
)
def test_dragging_near_a_rectangle_derived_corner_resizes_it(
    *,
    editing_canvas: Canvas,
    corners: list[tuple[float, float]],
    start: tuple[float, float],
    end: tuple[float, float],
    expected: list[list[float]],
) -> None:
    rectangle = Shape(
        shape_type="rectangle", points=np.array(corners, dtype=np.float64)
    )
    editing_canvas.load_shapes(shapes=[rectangle])

    _hover_and_drag(canvas=editing_canvas, start=QPointF(*start), end=QPointF(*end))

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=rectangle).points, expected
    )


@pytest.mark.parametrize(
    ("point_size", "corners", "approach", "start", "end", "expected"),
    [
        pytest.param(
            24,
            [(20, 20.5), (80, 45)],
            [(95, 3)],
            (80, 8),
            (86, 14),
            [[20, 14], [86, 45]],
            id="large_marker_rim",
        ),
        pytest.param(
            8,
            [(20, 20), (38, 38)],
            [(100, 5), (38, 20)],
            (33, 25),
            (43, 15),
            [[20, 15], [43, 38]],
            id="highlighted_marker",
        ),
        pytest.param(
            24,
            [(25, 30), (75, 30)],
            [(95, 3)],
            (75, 18),
            (82, 45),
            [[25, 30], [82, 45]],
            id="flat_box_from_a_large_marker_rim",
        ),
    ],
)
def test_dragging_inside_a_derived_corner_painted_marker_resizes_it(
    *,
    editing_canvas: Canvas,
    point_size: int,
    corners: list[tuple[float, float]],
    approach: list[tuple[float, float]],
    start: tuple[float, float],
    end: tuple[float, float],
    expected: list[list[float]],
) -> None:
    editing_canvas.set_point_size(point_size=point_size)
    rectangle = Shape(
        shape_type="rectangle", points=np.array(corners, dtype=np.float64)
    )
    editing_canvas.load_shapes(shapes=[rectangle])

    _hover_and_drag(
        canvas=editing_canvas,
        start=QPointF(*start),
        end=QPointF(*end),
        approach=[QPointF(*position) for position in approach],
    )

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=rectangle).points, expected
    )


def test_hovering_a_derived_corner_keeps_another_rectangle_saved_corner_drag(
    *, editing_canvas: Canvas
) -> None:
    back = Shape(
        shape_type="rectangle", points=np.array([(20, 20), (60, 39)], dtype=np.float64)
    )
    front = Shape(
        shape_type="rectangle",
        points=np.array([(64, 31), (105, 72)], dtype=np.float64),
    )
    editing_canvas.load_shapes(shapes=[back, front])

    _hover_and_drag(
        canvas=editing_canvas,
        start=QPointF(64, 31),
        end=QPointF(76, 26),
        approach=[QPointF(64, 20)],
    )

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=back).points, [(20, 20), (60, 39)]
    )
    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=front).points, [(76, 26), (105, 72)]
    )


def test_deleting_a_rectangle_ranked_by_a_derived_corner_hover_forgets_it(
    *, editing_canvas: Canvas
) -> None:
    back = Shape(
        shape_type="rectangle", points=np.array([(10, 15), (45, 48)], dtype=np.float64)
    )
    front = Shape(
        shape_type="rectangle", points=np.array([(30, 5), (70, 40)], dtype=np.float64)
    )
    dot = Shape(shape_type="point", points=np.array([(33, 8)], dtype=np.float64))
    editing_canvas.load_shapes(shapes=[back, front, dot])
    editing_canvas.select_shapes(shapes=[front])
    editing_canvas.mouseMoveEvent(
        _mouse_event(
            canvas=editing_canvas,
            kind=QtCore.QEvent.Type.MouseMove,
            image_pos=QPointF(45, 16),
            buttons=Qt.MouseButton.NoButton,
        )
    )
    editing_canvas.delete_selected()
    assert editing_canvas.shapes == [back, dot]

    _hover_and_drag(canvas=editing_canvas, start=QPointF(33, 8), end=QPointF(25, 4))

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=dot).points, [(25, 4)]
    )
    assert [s.id for s in editing_canvas.shapes] == [back.id, dot.id]
    assert editing_canvas.shapes[0] is back


@pytest.mark.parametrize(
    ("rear_points", "front_points", "approach", "press", "end"),
    [
        ([(30, 18), (82, 75)], [(20, 20), (80, 80)], (80, 15), (80, 20), (90, 12)),
        ([(25, 22), (60, 65)], [(20, 20), (50, 60)], (52, 20), (52, 24), (56, 15)),
    ],
)
def test_drag_on_front_highlight_leaves_rear_rectangle_in_place(
    *,
    editing_canvas: Canvas,
    rear_points: list[tuple[int, int]],
    front_points: list[tuple[int, int]],
    approach: tuple[int, int],
    press: tuple[int, int],
    end: tuple[int, int],
) -> None:
    rear = Shape(shape_type="rectangle", points=np.array(rear_points, dtype=float))
    front = Shape(shape_type="rectangle", points=np.array(front_points, dtype=float))
    editing_canvas.load_shapes(shapes=[rear, front])

    _hover_and_drag(
        canvas=editing_canvas,
        approach=[QPointF(*approach)],
        start=QPointF(*press),
        end=QPointF(*end),
    )

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=rear).points, rear_points
    )
    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=front).points,
        [(front_points[0][0], end[1]), (end[0], front_points[1][1])],
    )


@pytest.mark.parametrize(
    ("front_points", "approach", "press"),
    [
        pytest.param(
            [(30, 9), (75, 45)],
            [(80, 20)],
            (83, 14),
            id="highlighted_rear_corner",
        ),
        pytest.param(
            [(30, 24), (80, 45)],
            [],
            (80, 16),
            id="painted_rear_marker",
        ),
    ],
)
def test_drag_on_rear_corner_beside_front_corner_reach_resizes_rear(
    *,
    editing_canvas: Canvas,
    front_points: list[tuple[int, int]],
    approach: list[tuple[int, int]],
    press: tuple[int, int],
) -> None:
    rear = Shape(
        shape_type="rectangle", points=np.array([(20, 20), (80, 40)], dtype=float)
    )
    front = Shape(shape_type="rectangle", points=np.array(front_points, dtype=float))
    editing_canvas.load_shapes(shapes=[rear, front])

    _hover_and_drag(
        canvas=editing_canvas,
        approach=[QPointF(*point) for point in approach],
        start=QPointF(*press),
        end=QPointF(90, 10),
    )

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=front).points, front_points
    )
    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=rear).points, [(20, 10), (90, 40)]
    )


@pytest.mark.parametrize(
    ("front", "approach", "press", "end"),
    [
        pytest.param(
            Shape(
                shape_type="rectangle",
                points=np.array([(30, 26), (76, 48)], dtype=float),
                locked=True,
            ),
            (74, 23),
            (74, 23),
            (64, 27),
            id="locked_box_new_corner_over_rear_body",
        ),
        pytest.param(
            Shape(shape_type="point", points=np.array([(84.5, 20)])),
            (80, 20),
            (80, 20),
            (91, 14),
            id="point_rim",
        ),
    ],
)
def test_drag_on_front_paint_keeps_rear_rectangle_size(
    *,
    editing_canvas: Canvas,
    front: Shape,
    approach: tuple[float, float],
    press: tuple[float, float],
    end: tuple[float, float],
) -> None:
    rear = Shape(
        shape_type="rectangle", points=np.array([(20, 20), (80, 45)], dtype=float)
    )
    front_points = front.points.copy()
    editing_canvas.load_shapes(shapes=[rear, front])

    _hover_and_drag(
        canvas=editing_canvas,
        approach=[QPointF(*approach)],
        start=QPointF(*press),
        end=QPointF(*end),
    )

    np.testing.assert_array_equal(
        np.diff(_latest(canvas=editing_canvas, shape=rear).points, axis=0), [(60, 25)]
    )
    if front.locked:
        np.testing.assert_array_equal(
            _latest(canvas=editing_canvas, shape=front).points, front_points
        )


def test_dragging_a_small_rectangle_body_when_zoomed_in_moves_it(
    *, editing_canvas: Canvas
) -> None:
    editing_canvas.scale = 2.0
    rectangle = Shape(
        shape_type="rectangle", points=np.array([(20, 20), (32, 32)], dtype=np.float64)
    )
    editing_canvas.load_shapes(shapes=[rectangle])

    _hover_and_drag(canvas=editing_canvas, start=QPointF(26, 26), end=QPointF(30, 28))

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=rectangle).points, [(24, 22), (36, 34)]
    )


@pytest.mark.parametrize(
    "start",
    [
        pytest.param((33, 27), id="derived_corner"),
        pytest.param((27, 27), id="saved_corner"),
    ],
)
def test_dragging_a_small_rectangle_beside_a_corner_moves_it(
    *, editing_canvas: Canvas, start: tuple[float, float]
) -> None:
    rectangle = Shape(
        shape_type="rectangle", points=np.array([(20, 20), (40, 40)], dtype=np.float64)
    )
    editing_canvas.load_shapes(shapes=[rectangle])

    _hover_and_drag(
        canvas=editing_canvas,
        start=QPointF(*start),
        end=QPointF(start[0] + 8, start[1] + 8),
    )

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=rectangle).points, [(28, 28), (48, 48)]
    )


def test_dragging_just_outside_a_small_rectangle_saved_corner_resizes_it(
    *, editing_canvas: Canvas
) -> None:
    rectangle = Shape(
        shape_type="rectangle", points=np.array([(20, 20), (40, 40)], dtype=np.float64)
    )
    editing_canvas.load_shapes(shapes=[rectangle])

    _hover_and_drag(canvas=editing_canvas, start=QPointF(13, 13), end=QPointF(10, 10))

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=rectangle).points, [(10, 10), (40, 40)]
    )


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        pytest.param((25, 20), (20, 10), [[20, 10], [75, 20]], id="left_end"),
        pytest.param((75, 20), (80, 30), [[25, 20], [80, 30]], id="right_end"),
    ],
)
def test_dragging_an_end_of_a_flat_rectangle_keeps_its_diagonal(
    *,
    editing_canvas: Canvas,
    start: tuple[float, float],
    end: tuple[float, float],
    expected: list[list[float]],
) -> None:
    rectangle = Shape(
        shape_type="rectangle", points=np.array([(25, 20), (75, 20)], dtype=np.float64)
    )
    editing_canvas.load_shapes(shapes=[rectangle])

    _hover_and_drag(canvas=editing_canvas, start=QPointF(*start), end=QPointF(*end))

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=rectangle).points, expected
    )


@pytest.mark.parametrize(
    "approach",
    [pytest.param([], id="unhovered"), pytest.param([(50, 30)], id="box_hovered")],
)
def test_dragging_a_point_dot_beside_a_rectangle_derived_corner_moves_the_point(
    *, editing_canvas: Canvas, approach: list[tuple[float, float]]
) -> None:
    rectangle = Shape(
        shape_type="rectangle", points=np.array([(20, 20), (60, 40)], dtype=np.float64)
    )
    point = Shape(shape_type="point", points=np.array([(64, 16)], dtype=np.float64))
    editing_canvas.load_shapes(shapes=[rectangle, point])

    _hover_and_drag(
        canvas=editing_canvas,
        start=QPointF(64, 16),
        end=QPointF(70, 10),
        approach=[QPointF(*p) for p in approach],
    )

    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=point).points, [(70, 10)]
    )
    np.testing.assert_array_equal(
        _latest(canvas=editing_canvas, shape=rectangle).points, [(20, 20), (60, 40)]
    )


def _start_ai_box_finalize(*, canvas: Canvas) -> _DraftShape:
    canvas.set_ai_output_format(output_format="rectangle")
    _worker(canvas=canvas).annotations = [
        osam.types.Annotation(
            score=0.9,
            bounding_box=osam.types.BoundingBox(xmin=0, ymin=0, xmax=10, ymax=10),
        )
    ]
    _worker(canvas=canvas).paused = True
    canvas.set_editing(value=False, create_mode="ai_segment")
    draft = _DraftShape(
        shape_type="points",
        points=(QPointF(0, 0), QPointF(10, 10)),
        point_labels=(2, 3),
    )
    canvas._current = draft
    canvas._finalize()
    return draft


def test_ai_finalize_ignores_input_until_the_result_lands(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    draft = _start_ai_box_finalize(canvas=canvas)
    new_shapes: list[None] = []
    canvas.edited.connect(lambda _shapes: new_shapes.append(None))

    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(50, 50))

    assert canvas.is_ai_finalizing
    assert canvas._current is draft
    assert canvas.shapes == []
    _worker(canvas=canvas).resume()
    assert not canvas.is_ai_finalizing
    assert [shape.shape_type for shape in canvas.shapes] == ["rectangle"]
    assert new_shapes == [None]


@pytest.mark.parametrize("abandon", ["escape", "reset"])
def test_ai_finalize_drops_a_result_for_an_abandoned_draft(
    *, canvas: Canvas, qtbot: QtBot, abandon: str
) -> None:
    _start_ai_box_finalize(canvas=canvas)
    if abandon == "escape":
        qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    else:
        canvas.reset_state()

    assert not canvas.is_ai_finalizing
    _worker(canvas=canvas).resume()
    assert canvas.shapes == []


def test_ai_finalize_cancels_its_draft_when_the_pixmap_changes(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    _start_ai_box_finalize(canvas=canvas)
    canvas.load_pixmap(pixmap=QtGui.QPixmap(100, 50), clear_shapes=False)

    _worker(canvas=canvas).resume()

    assert canvas.shapes == []
    assert canvas._current is None
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.show()
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(5, 5))
    assert canvas._current is not None
    assert len(canvas._current.points) == 1


def test_ai_finalize_reports_drawing_and_unblocks_when_its_draft_drops(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    drawing: list[bool] = []
    canvas.busy_changed.connect(lambda: drawing.append(canvas.is_busy))
    _start_ai_box_finalize(canvas=canvas)
    assert drawing == [True]  # the app disables Undo from here

    canvas.load_shapes(shapes=[])  # what Undo does, had it stayed enabled

    assert not canvas.is_ai_finalizing
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.show()
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(5, 5))
    assert canvas._current is not None
    _worker(canvas=canvas).resume()
    assert canvas.shapes == []


def test_ai_finalize_ignores_undo_last_point(*, canvas: Canvas) -> None:
    # The Undo Last Point action calls this directly, past the input guards.
    draft = _start_ai_box_finalize(canvas=canvas)

    canvas.undo_last_point()

    assert canvas._current is draft
    _worker(canvas=canvas).resume()
    assert [shape.shape_type for shape in canvas.shapes] == ["rectangle"]


def test_ai_preview_drops_a_result_for_old_inputs(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[object] = []

    def propose(*, job: object, **_: object) -> AiAssistProposal:
        shown.append(getattr(job, "preview_key"))  # noqa: B009 -- job is typed object
        return AiAssistProposal(new_shapes=[], matching_existing_shapes=[])

    monkeypatch.setattr(canvas, "_propose_ai_shapes", propose)
    _worker(canvas=canvas).paused = True
    canvas.create_mode = "ai_segment"
    canvas._current = _DraftShape(
        shape_type="polygon", points=(QPointF(1, 1),), point_labels=(1,)
    )
    for x in (5, 6):
        canvas._line = _DraftShape(
            shape_type="polygon",
            points=(QPointF(1, 1), QPointF(x, x)),
            point_labels=(1, 1),
        )
        canvas._refresh_ai_segment_preview()

    _worker(canvas=canvas).resume()

    # The clicks' result is sent once; only the newest guess is shown.
    assert shown == [canvas._ai_segment_result_key, canvas._ai_segment_preview_key]


def test_ai_segment_preview_waits_while_finalizing(*, canvas: Canvas) -> None:
    # A Ctrl+click finalizes on the first point, before any preview segment.
    _worker(canvas=canvas).paused = True
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="polygon", points=(QPointF(1, 1),), point_labels=(1,)
    )
    canvas._line = _DraftShape(shape_type="polygon")
    canvas._finalize()

    canvas._refresh_ai_segment_preview()

    assert len(_worker(canvas=canvas).requests) == 1


def test_ai_find_all_box_rejects_text_only_model_before_loading(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    loaded: list[str] = []
    canvas.ensure_ai_model_ready = lambda name: loaded.append(name) or True
    canvas.get_ai_find_all_model_name = lambda: "yoloworld:latest"
    canvas.set_editing(value=False, create_mode="ai_find_all")
    canvas.show()

    with qtbot.waitSignal(canvas.example_box_unsupported):
        qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))

    assert loaded == []
    assert canvas._current is None
    assert _worker(canvas=canvas).requests == []


def test_ai_find_all_box_uses_the_ai_find_all_model(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    loaded: list[str] = []
    canvas.ensure_ai_model_ready = lambda name: loaded.append(name) or True
    canvas.get_ai_find_all_model_name = lambda: "sam3:latest"
    canvas.set_editing(value=False, create_mode="ai_find_all")
    canvas.show()

    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 40))

    assert loaded == ["sam3:latest"]
    qtbot.waitUntil(lambda: bool(_worker(canvas=canvas).requests))
    assert {r.model_name for r in _worker(canvas=canvas).requests} == {"sam3:latest"}
    point_labels = _worker(canvas=canvas).requests[-1].point_labels
    assert point_labels is not None
    assert point_labels.tolist() == [2, 3]
    assert _worker(canvas=canvas).requests[-1].texts == ["visual"]


def test_ai_find_all_box_rechecks_the_model_at_the_second_corner(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    model_name = "sam3:latest"
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.get_ai_find_all_model_name = lambda: model_name
    canvas.set_editing(value=False, create_mode="ai_find_all")
    canvas.show()
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))

    model_name = "yoloworld:latest"
    with qtbot.waitSignal(canvas.example_box_unsupported):
        qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 40))

    assert canvas._current is None
    assert _worker(canvas=canvas).requests == []


def test_ai_find_all_box_applies_the_score_threshold(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.get_ai_find_all_model_name = lambda: "sam3:latest"
    canvas.get_ai_find_all_thresholds = lambda: (0.5, 0.5)
    canvas.set_ai_output_format(output_format="rectangle")
    _worker(canvas=canvas).annotations = [
        osam.types.Annotation(
            bounding_box=osam.types.BoundingBox(xmin=x, ymin=5, xmax=x + 10, ymax=20),
            score=score,
        )
        for x, score in [(5, 0.9), (40, 0.1)]
    ]
    canvas.set_editing(value=False, create_mode="ai_find_all")
    canvas.show()

    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(5, 5))
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(15, 20))

    assert (draft := canvas._ai_find_all_draft) is not None

    assert len(draft.shapes) == 1


def test_ai_box_sends_the_box_without_text(*, canvas: Canvas, qtbot: QtBot) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas.show()

    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 40))

    qtbot.waitUntil(lambda: bool(_worker(canvas=canvas).requests))
    assert _worker(canvas=canvas).requests[-1].texts is None


def test_ai_find_all_box_detects_with_the_query(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.get_ai_find_all_model_name = lambda: "sam3:latest"
    canvas.get_ai_find_all_query = lambda: "dog"
    canvas.set_editing(value=False, create_mode="ai_find_all")
    canvas.show()

    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 40))

    assert _worker(canvas=canvas).requests[-1].texts == ["dog"]


def test_ai_find_all_box_labels_results_with_the_query_it_sent(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.get_ai_find_all_model_name = lambda: "sam3:latest"
    canvas.get_ai_find_all_query = lambda: "person"
    canvas.set_ai_output_format(output_format="rectangle")
    canvas.set_editing(value=False, create_mode="ai_find_all")
    canvas.show()
    worker = _worker(canvas=canvas)
    worker.annotations = [
        osam.types.Annotation(
            bounding_box=osam.types.BoundingBox(xmin=10, ymin=10, xmax=40, ymax=40),
            score=0.9,
        )
    ]
    worker.paused = True
    queries: list[str] = []
    canvas.ai_find_all_draft_committed.connect(
        lambda _shapes, _propose, query: queries.append(query)
    )

    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(10, 10))
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(40, 40))
    canvas.get_ai_find_all_query = lambda: "dog"  # Edited during inference.
    worker.resume()
    qtbot.keyClick(canvas, Qt.Key.Key_Return)

    assert queries == ["person"]


def _ai_find_all_canvas(*, canvas: Canvas) -> Canvas:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.get_ai_find_all_model_name = lambda: "sam3:latest"
    canvas.set_ai_output_format(output_format="rectangle")
    _worker(canvas=canvas).annotations = [
        osam.types.Annotation(
            bounding_box=osam.types.BoundingBox(xmin=x, ymin=5, xmax=x + 10, ymax=20),
            score=0.9,
        )
        for x in (5, 40)
    ]
    canvas.set_editing(value=False, create_mode="ai_find_all")
    canvas.show()
    return canvas


def _draw_box(
    *,
    canvas: Canvas,
    corners: tuple[tuple[int, int], tuple[int, int]],
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    # Delivered directly: a synthesized move can land after the click under
    # load, and the box takes its second corner from the last move.
    for x, y in corners:
        pos = QPointF(x, y)
        for kind, button, buttons, handler in (
            (
                QtCore.QEvent.Type.MouseMove,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                canvas.mouseMoveEvent,
            ),
            (
                QtCore.QEvent.Type.MouseButtonPress,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                canvas.mousePressEvent,
            ),
            (
                QtCore.QEvent.Type.MouseButtonRelease,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                canvas.mouseReleaseEvent,
            ),
        ):
            handler(QtGui.QMouseEvent(kind, pos, pos, button, buttons, modifier))


def test_ai_find_all_counter_example_reruns_with_every_box(*, canvas: Canvas) -> None:
    _ai_find_all_canvas(canvas=canvas)

    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))
    _draw_box(
        canvas=canvas,
        corners=((50, 20), (40, 5)),
        modifier=Qt.KeyboardModifier.ShiftModifier,
    )

    request = _worker(canvas=canvas).requests[-1]
    assert request.points is not None
    assert request.point_labels is not None
    assert request.texts == ["visual"]
    assert request.point_labels.tolist() == [2, 3, 4, 5]
    assert request.points.tolist() == [[5, 5], [15, 20], [40, 5], [50, 20]]
    assert canvas.shapes == []
    assert (draft := canvas._ai_find_all_draft) is not None
    assert len(draft.shapes) == 2  # The latest run replaced the first.


def test_ai_find_all_takes_dragged_boxes(*, canvas: Canvas, qtbot: QtBot) -> None:
    _ai_find_all_canvas(canvas=canvas)

    # The release lands past the last move and sets the opposite corner.
    _drag(
        qtbot=qtbot,
        canvas=canvas,
        start=QtCore.QPoint(5, 5),
        end=QtCore.QPoint(12, 15),
        release=QtCore.QPoint(15, 20),
    )
    _drag(
        qtbot=qtbot,
        canvas=canvas,
        start=QtCore.QPoint(40, 5),
        end=QtCore.QPoint(50, 20),
        modifier=Qt.KeyboardModifier.ShiftModifier,
    )

    request = _worker(canvas=canvas).requests[-1]
    assert request.points is not None
    assert request.point_labels is not None
    assert request.point_labels.tolist() == [2, 3, 4, 5]
    assert request.points.tolist() == [[5, 5], [15, 20], [40, 5], [50, 20]]
    assert canvas._current is None


def test_ai_find_all_drag_past_the_image_edge_finishes_the_box(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    _ai_find_all_canvas(canvas=canvas)

    # The corner stops at the edge, but the pointer moved past the drag distance.
    _drag(
        qtbot=qtbot,
        canvas=canvas,
        start=QtCore.QPoint(_WIDTH - 2, 5),
        end=QtCore.QPoint(_WIDTH + 50, 40),
    )

    assert canvas._current is None
    assert _worker(canvas=canvas).requests


def test_ai_find_all_click_waits_for_the_second_corner(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    _ai_find_all_canvas(canvas=canvas)

    # A press that moves less than the drag distance is a click.
    _drag(
        qtbot=qtbot, canvas=canvas, start=QtCore.QPoint(5, 5), end=QtCore.QPoint(6, 5)
    )

    assert canvas._current is not None
    assert _worker(canvas=canvas).requests == []


def test_ai_find_all_enter_commits_the_draft_as_one_step(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    _ai_find_all_canvas(canvas=canvas)
    edits: list[list[Shape]] = []
    canvas.edited.connect(edits.append)
    queries: list[str] = []

    def add(
        draft: list[Shape], propose: Callable[[str], list[Shape]], query: str
    ) -> None:
        queries.append(query)
        assert len(propose("dog")) == len(draft)  # No "dog" Shapes yet.
        canvas.load_shapes(shapes=propose("dog"), replace=False)  # As the app does.

    canvas.ai_find_all_draft_committed.connect(add)

    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))
    qtbot.keyClick(canvas, Qt.Key.Key_Return)

    assert len(canvas.shapes) == 2
    assert edits == []
    assert queries == [""]
    assert not canvas.has_ai_find_all_draft


def _commit_draft_proposals(*, canvas: Canvas, qtbot: QtBot, label: str) -> list[Shape]:
    proposed: list[Shape] = []
    canvas.ai_find_all_draft_committed.connect(
        lambda _draft, propose, _query: proposed.extend(propose(label))
    )
    qtbot.keyClick(canvas, Qt.Key.Key_Return)
    return proposed


def test_ai_find_all_commit_keeps_the_settings_the_draft_showed(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    _ai_find_all_canvas(canvas=canvas)
    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))

    canvas.set_ai_output_format(
        output_format="polygon"
    )  # Changed with the draft shown.

    proposed = _commit_draft_proposals(canvas=canvas, qtbot=qtbot, label="dog")
    assert [s.shape_type for s in proposed] == ["rectangle", "rectangle"]


def test_ai_find_all_commit_skips_only_the_label_and_output_it_covers(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    _ai_find_all_canvas(canvas=canvas)
    for label, shape_type in (("dog", "polygon"), ("cat", "rectangle")):
        canvas.shapes.append(
            Shape(
                label=label,
                shape_type=shape_type,
                points=np.array([(5.0, 5.0), (15.0, 5.0), (15.0, 20.0), (5.0, 20.0)])
                if shape_type == "polygon"
                else np.array([(5.0, 5.0), (15.0, 20.0)]),
            )
        )
    canvas.shapes.append(
        Shape(
            label="dog",
            shape_type="rectangle",
            points=np.array([(40.0, 5.0), (50.0, 20.0)]),
        )
    )
    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))

    proposed = _commit_draft_proposals(canvas=canvas, qtbot=qtbot, label="dog")
    # Only the dog rectangle covers; the dog polygon and the cat do not.
    assert [s.points[0, 0] for s in proposed] == [5]


def test_ai_find_all_escape_discards_the_draft(*, canvas: Canvas, qtbot: QtBot) -> None:
    _ai_find_all_canvas(canvas=canvas)

    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))
    qtbot.keyClick(canvas, Qt.Key.Key_Escape)

    assert canvas.shapes == []
    assert not canvas.has_ai_find_all_draft


def test_ai_find_all_draft_clears_on_image_change(*, canvas: Canvas) -> None:
    _ai_find_all_canvas(canvas=canvas)
    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))

    canvas.load_pixmap(pixmap=QtGui.QPixmap(_WIDTH, _HEIGHT))
    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))

    point_labels = _worker(canvas=canvas).requests[-1].point_labels
    assert point_labels is not None
    assert point_labels.tolist() == [2, 3]


def test_ai_find_all_rerun_replaces_the_draft_with_the_current_query(
    *, canvas: Canvas
) -> None:
    _ai_find_all_canvas(canvas=canvas)
    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))
    canvas.get_ai_find_all_query = lambda: "person"
    _worker(canvas=canvas).annotations = _worker(canvas=canvas).annotations[:1]

    canvas.rerun_ai_find_all_draft()

    request = _worker(canvas=canvas).requests[-1]
    assert request.texts == ["person"]
    assert request.point_labels is not None
    assert request.point_labels.tolist() == [2, 3]
    assert canvas.shapes == []
    assert (draft := canvas._ai_find_all_draft) is not None
    assert len(draft.shapes) == 1


def test_ai_find_all_rerun_result_is_dropped_after_a_tool_switch(
    *, canvas: Canvas
) -> None:
    _ai_find_all_canvas(canvas=canvas)
    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))
    _worker(canvas=canvas).paused = True
    canvas.rerun_ai_find_all_draft()

    canvas.set_editing(value=False, create_mode="rectangle")
    _worker(canvas=canvas).resume()

    assert not canvas.has_ai_find_all_draft
    assert not canvas.is_ai_finalizing


def test_ai_find_all_draft_holds_other_shape_changes(*, canvas: Canvas) -> None:
    _ai_find_all_canvas(canvas=canvas)

    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))

    assert canvas.is_interacting


def test_ai_find_all_escape_discards_the_draft_during_a_rerun(
    *, canvas: Canvas, qtbot: QtBot
) -> None:
    _ai_find_all_canvas(canvas=canvas)
    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))
    _worker(canvas=canvas).paused = True
    canvas.rerun_ai_find_all_draft()

    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    _worker(canvas=canvas).resume()

    assert not canvas.has_ai_find_all_draft
    assert not canvas.is_ai_finalizing


def test_ai_find_all_draft_is_discarded_when_shapes_change(*, canvas: Canvas) -> None:
    _ai_find_all_canvas(canvas=canvas)
    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))
    assert canvas.has_ai_find_all_draft

    canvas.load_shapes(
        shapes=[
            Shape(shape_type="rectangle", points=np.array([(0.0, 0.0), (1.0, 1.0)]))
        ]
    )

    assert not canvas.has_ai_find_all_draft


def test_ai_find_all_clearing_the_draft_drops_a_pending_box(*, canvas: Canvas) -> None:
    _ai_find_all_canvas(canvas=canvas)
    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))
    _worker(canvas=canvas).paused = True
    _draw_box(canvas=canvas, corners=((40, 5), (50, 20)))

    canvas.discard_ai_find_all_draft()
    _worker(canvas=canvas).resume()

    assert not canvas.has_ai_find_all_draft
    assert not canvas.is_ai_finalizing
    assert not canvas.is_drawing


def _hint_texts(*, canvas: Canvas) -> list[list[str]] | None:
    hint = canvas._ai_suggestion_hint()
    if hint is None:
        return None
    return [[item.text for item in row] for row in hint[1]]


def test_ai_segment_hint_shows_while_a_suggestion_waits(*, canvas: Canvas) -> None:
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(20, 20),), point_labels=(1,)
    )
    assert _hint_texts(canvas=canvas) is None  # The first preview has not landed.

    canvas._ai_segment_result = [
        Shape(
            shape_type="polygon",
            points=np.array([[10, 10], [30, 10], [30, 30]], dtype=np.float64),
        )
    ]
    assert _hint_texts(canvas=canvas) == [
        ["Add", "Discard"],
        ["Click to include", "Click to exclude"],
    ]

    canvas._ai_segment_press = _AiSegmentPress(
        pos=QPointF(20, 20),
        widget_pos=QPointF(20, 20),
        modifiers=Qt.KeyboardModifier.NoModifier,
        dragging=True,
    )
    assert _hint_texts(canvas=canvas) is None
    canvas._ai_segment_press = None

    canvas.set_editing(value=False, create_mode="polygon")
    assert _hint_texts(canvas=canvas) is None


def test_ai_find_all_hint_counts_the_results(*, canvas: Canvas) -> None:
    _ai_find_all_canvas(canvas=canvas)
    assert _hint_texts(canvas=canvas) is None

    _draw_box(canvas=canvas, corners=((5, 5), (15, 20)))

    assert _hint_texts(canvas=canvas) == [["Add 2", "Discard"], ["Drag to exclude"]]
    canvas._current = _DraftShape(
        shape_type="rectangle", points=(QPointF(40, 5),), point_labels=(1,)
    )
    assert _hint_texts(canvas=canvas) is None  # A box being drawn.
    canvas._current = None
    assert (draft := canvas._ai_find_all_draft) is not None
    canvas.set_ai_find_all_pending(shapes=draft.shapes)
    assert _hint_texts(canvas=canvas) is None  # The label dialog is open.


def test_ai_hint_stays_in_the_visible_part_of_a_zoomed_canvas(
    *, canvas: Canvas, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    rects: list[QtCore.QRectF] = []
    monkeypatch.setattr(
        "labelme._widgets._canvas.paint_hint_chip",
        lambda *, rect, **_: rects.append(rect),
    )
    scroll = QtWidgets.QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidget(canvas)
    scroll.resize(300, 200)
    canvas.scale = 10.0  # The 100x50 image is 1000x500 on screen.
    canvas.adjustSize()
    scroll.show()
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(5, 5),), point_labels=(1,)
    )
    # The suggestion's bottom edge sits at the bottom of the visible part.
    canvas._ai_segment_result = [
        Shape(
            shape_type="polygon",
            points=np.array([[2, 2], [10, 2], [10, 18]], dtype=np.float64),
        )
    ]

    qtbot.waitExposed(scroll)
    canvas.grab()

    visible = QtCore.QRectF(canvas.visibleRegion().boundingRect())
    assert visible.height() < canvas.height()
    assert rects
    assert visible.contains(rects[-1])
    scroll.takeWidget()  # The fixture owns the canvas.


@pytest.mark.parametrize("mode", ["ai_segment", "ai_find_all"])
def test_ai_hint_anchors_under_the_drawn_circle(*, canvas: Canvas, mode: str) -> None:
    canvas.set_editing(value=False, create_mode=mode)
    # Center (50, 20), rim (60, 20): the circle reaches down to y=30.
    circle = Shape(shape_type="circle", points=np.array([[50.0, 20.0], [60.0, 20.0]]))
    if mode == "ai_segment":
        canvas._current = _DraftShape(
            shape_type="points", points=(QPointF(50, 20),), point_labels=(1,)
        )
        canvas._ai_segment_result = [circle]
    else:
        canvas._ai_find_all_draft = _ai_find_all_draft(
            shapes=[circle], points=[[45.0, 15.0], [55.0, 25.0]], point_labels=[2, 3]
        )

    hint = canvas._ai_suggestion_hint()

    assert hint is not None
    (_, top), (_, bottom) = ((p.x(), p.y()) for p in hint[0])
    assert (top, bottom) == pytest.approx((10.0, 30.0))


def _painted_hint_texts(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> list[list[str]] | None:
    painted: list[list[list[str]]] = []
    monkeypatch.setattr(
        "labelme._widgets._canvas.paint_hint_chip",
        lambda *, lines, **_: painted.append(
            [[item.text for line in row for item in line] for row in lines]
        ),
    )
    canvas.grab()
    return painted[-1] if painted else None


@pytest.mark.parametrize(
    ("mode", "texts"),
    [
        ("ai_segment", [["Click to include", "Click to exclude", "Drag a box"]]),
        ("ai_find_all", [["Drag around one example"]]),
    ],
)
def test_ai_prompt_hint_shows_until_the_first_prompt(
    *,
    canvas: Canvas,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    texts: list[list[str]],
) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.resize(640, 400)  # Wide enough for one line in any font.
    canvas.show()
    canvas.set_editing(value=False, create_mode=mode)
    assert _painted_hint_texts(canvas=canvas, monkeypatch=monkeypatch) == texts

    pos = canvas.transform_image_point_to_widget(point=QPointF(20, 20)).toPoint()
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=pos)
    assert _painted_hint_texts(canvas=canvas, monkeypatch=monkeypatch) is None

    canvas.set_editing(value=False, create_mode="polygon")
    assert _painted_hint_texts(canvas=canvas, monkeypatch=monkeypatch) is None
    canvas.set_editing(value=False, create_mode=mode)
    assert _painted_hint_texts(canvas=canvas, monkeypatch=monkeypatch) == texts


def test_ai_prompt_hint_yields_to_a_waiting_suggestion(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    canvas.set_editing(value=False, create_mode="ai_segment")
    canvas._current = _DraftShape(
        shape_type="points", points=(QPointF(20, 20),), point_labels=(1,)
    )
    canvas._ai_segment_result = [
        Shape(
            shape_type="polygon",
            points=np.array([[10, 10], [30, 10], [30, 30]], dtype=np.float64),
        )
    ]

    hint = _painted_hint_texts(canvas=canvas, monkeypatch=monkeypatch)
    assert hint is not None
    assert hint[0] == ["Add", "Discard"]


def test_ai_prompt_hint_wraps_inside_a_narrow_view(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    rects: list[QtCore.QRectF] = []
    monkeypatch.setattr(
        "labelme._widgets._canvas.paint_hint_chip",
        lambda *, rect, **_: rects.append(rect),
    )
    canvas.resize(240, 240)  # Narrow, but tall enough for the wrapped lines.
    canvas.set_editing(value=False, create_mode="ai_segment")

    canvas.grab()

    assert rects
    assert QtCore.QRectF(canvas.rect()).contains(rects[-1])


def test_ai_prompt_hint_repaints_when_the_tool_is_picked_again(
    *, canvas: Canvas, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    canvas.ensure_ai_model_ready = lambda _: True
    canvas.show()
    qtbot.waitExposed(canvas)
    canvas.set_editing(value=False, create_mode="ai_segment")
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, 20))
    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    QtWidgets.QApplication.processEvents()
    painted: list[QtGui.QPaintEvent] = []
    monkeypatch.setattr(canvas, "paintEvent", painted.append)

    canvas.set_editing(value=False, create_mode="ai_segment")

    qtbot.waitUntil(lambda: bool(painted))


@pytest.mark.parametrize("mode", ["ai_segment", "ai_find_all"])
def test_ai_prompt_hint_fits_a_narrow_view_in_a_long_translation(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    translator = QtCore.QTranslator()
    assert translator.load(
        str(Path(labelme.__file__).parent / "translate" / "pl_PL.qm")
    )
    QtCore.QCoreApplication.installTranslator(translator)
    rects: list[QtCore.QRectF] = []
    monkeypatch.setattr(
        "labelme._widgets._canvas.paint_hint_chip",
        lambda *, rect, **_: rects.append(rect),
    )
    canvas.resize(240, 240)  # Narrow, but tall enough for the wrapped lines.
    canvas.set_editing(value=False, create_mode=mode)

    try:
        canvas.grab()
    finally:
        QtCore.QCoreApplication.removeTranslator(translator)

    assert rects
    assert QtCore.QRectF(canvas.rect()).contains(rects[-1])


def test_draft_palette_defaults_to_the_shipped_config(*, canvas: Canvas) -> None:
    shape = load_config(config_file=None, config_overrides={})["shape"]

    assert canvas._draft_palette == Palette.from_shape_config(shape=shape)


def test_mask_render_cache_survives_undo_reload_and_clears_on_reset(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contours = Mock(wraps=_shape_render.find_mask_contours)
    monkeypatch.setattr(_shape_render, "find_mask_contours", contours)
    shape = Shape(
        shape_type="mask",
        points=np.array([[10, 10], [29, 29]], dtype=float),
        mask=np.ones((20, 20), dtype=bool),
    )
    canvas.load_shapes(shapes=[shape])
    canvas._dirty_rect = canvas.rect()

    def paint() -> None:
        image = QtGui.QImage(100, 50, QtGui.QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.white)
        painter = QtGui.QPainter(image)
        canvas._draw_committed_shapes_layer(painter)
        painter.end()

    paint()
    assert contours.call_count == 1
    assert shape.mask is not None
    mask = shape.mask.copy()
    mask[0, 0] = False
    canvas.replace_shapes(shapes=[dataclasses.replace(shape, mask=mask)])
    paint()
    assert contours.call_count == 2
    canvas.load_shapes(shapes=[dataclasses.replace(s) for s in canvas.shapes])
    paint()
    assert contours.call_count == 2
    canvas.reset_state()
    assert not canvas._render_cache._entries


def test_unhovered_rotation_handle_paints_over_the_corner_beside_it(
    *, canvas: Canvas
) -> None:
    pixmap = QtGui.QPixmap(_WIDTH, _HEIGHT)
    pixmap.fill(QtGui.QColor("black"))
    canvas.pixmap = pixmap
    canvas.set_point_size(point_size=24)
    shape = _make_oriented_rectangle(corners=[(20, 10), (80, 10), (80, 35), (20, 35)])
    canvas.load_shapes(shapes=[shape])
    canvas.selected_shapes = [shape]

    canvas._refresh_hover_state(
        pointer=canvas.transform_image_point_to_widget(point=QPointF(2, 45))
    )
    drawn = canvas.grab().toImage().pixelColor(80, 22)

    assert drawn == canvas._resolve_palette(label=None).vertex_fill


_Points = tuple[tuple[float, float], ...]


def _owner_palette(*, owner: int) -> Palette:
    def shade(value: int) -> QtGui.QColor:
        rgb = [0, 0, 0]
        rgb[owner] = value
        return QtGui.QColor(*rgb)

    clear = QtGui.QColor(0, 0, 0, 0)
    return Palette(
        line=shade(255),
        fill=clear,
        select_line=shade(235),
        select_fill=clear,
        vertex_fill=shade(215),
        hvertex_fill=shade(195),
    )


def _load_owned_shapes(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
    shapes: list[tuple[ShapeType, _Points]],
    selected: tuple[int, ...] = (),
    locked: tuple[int, ...] = (),
    point_size: int = 8,
    scale: float = 1.0,
) -> list[Shape]:
    pixmap = QtGui.QPixmap(300, 220)
    pixmap.fill(QtGui.QColor("black"))
    canvas.pixmap = pixmap
    canvas.set_point_size(point_size=point_size)
    monkeypatch.setattr(
        canvas,
        "_resolve_palette",
        lambda *, label: _owner_palette(owner=int(label)),
    )
    loaded = [
        Shape(
            label=str(owner),
            shape_type=shape_type,
            points=np.array(points, dtype=np.float64),
            locked=owner in locked,
        )
        for owner, (shape_type, points) in enumerate(shapes)
    ]
    canvas.load_shapes(shapes=loaded)
    canvas.selection_changed.connect(
        lambda chosen: setattr(canvas, "selected_shapes", chosen)
    )
    canvas.selected_shapes = [loaded[i] for i in selected]
    canvas.scale = scale
    return loaded


def _owner_of(*, color: QtGui.QColor) -> int | None:
    channels = (color.red(), color.green(), color.blue())
    owner = int(np.argmax(channels))
    if channels[owner] == 0 or channels[owner] < 0.75 * sum(channels):
        return None
    return owner


def _drawn_owner(*, canvas: Canvas, at: QtCore.QPoint) -> int | None:
    return _owner_of(color=canvas.grab().toImage().pixelColor(at))


def _hover_widget_point(*, canvas: Canvas, at: tuple[float, float]) -> None:
    canvas._refresh_hover_state(pointer=QPointF(*at))


@pytest.mark.parametrize(
    ("shapes", "hovered", "selected", "locked", "pixel", "owner"),
    [
        pytest.param(
            [
                ("rectangle", ((80, 80), (40, 45))),
                ("rectangle", ((84, 80), (140, 150))),
            ],
            None,
            (0,),
            (),
            (82, 80),
            0,
            id="selected_over_later",
        ),
        pytest.param(
            [
                ("rectangle", ((80, 80), (40, 45))),
                ("rectangle", ((84, 80), (140, 150))),
            ],
            (40, 45),
            (),
            (),
            (82, 80),
            0,
            id="hovered_shape_over_later",
        ),
        pytest.param(
            [
                ("rectangle", ((80, 80), (40, 45))),
                ("rectangle", ((84, 80), (140, 150))),
            ],
            (140, 150),
            (0,),
            (),
            (82, 80),
            0,
            id="selected_over_hovered",
        ),
        pytest.param(
            [
                ("rectangle", ((80, 80), (45, 45))),
                ("rectangle", ((80, 80), (140, 150))),
            ],
            None,
            (),
            (1,),
            (80, 80),
            0,
            id="unlocked_over_later_locked",
        ),
        pytest.param(
            [
                ("rectangle", ((60, 60), (20, 20))),
                ("polygon", ((60, 30), (60, 120), (150, 120), (150, 30))),
            ],
            None,
            (),
            (),
            (60, 60),
            0,
            id="marker_over_later_outline",
        ),
    ],
)
def test_marker_paints_over_the_shapes_below_it_in_the_marker_stack(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
    shapes: list[tuple[ShapeType, _Points]],
    hovered: tuple[float, float] | None,
    selected: tuple[int, ...],
    locked: tuple[int, ...],
    pixel: tuple[int, int],
    owner: int,
) -> None:
    _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=shapes,
        selected=selected,
        locked=locked,
    )
    if hovered is not None:
        _hover_widget_point(canvas=canvas, at=hovered)

    assert _drawn_owner(canvas=canvas, at=QtCore.QPoint(*pixel)) == owner


def test_marker_paints_over_the_fill_of_a_later_selected_shape(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[
            ("rectangle", ((20, 20), (60, 60))),
            ("rectangle", ((40, 40), (120, 100))),
        ],
        selected=(1,),
    )
    monkeypatch.setattr(
        canvas,
        "_resolve_palette",
        lambda *, label: dataclasses.replace(
            _owner_palette(owner=int(label)),
            select_fill=_owner_palette(owner=int(label)).line,
        ),
    )

    assert _drawn_owner(canvas=canvas, at=QtCore.QPoint(60, 60)) == 0
    assert _drawn_owner(canvas=canvas, at=QtCore.QPoint(80, 70)) == 1


@pytest.mark.parametrize(
    "shape_type",
    [
        pytest.param("polygon", id="polygon"),
        pytest.param("linestrip", id="linestrip"),
    ],
)
def test_hovered_vertex_paints_over_the_vertex_beside_it(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
    shape_type: ShapeType,
) -> None:
    (shape,) = _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[(shape_type, ((40, 40), (48, 40), (70, 70), (40, 70)))],
    )
    _hover_widget_point(canvas=canvas, at=(40, 40))
    pointer = QtCore.QPoint(46, 40)
    with_neighbor = canvas.grab().toImage().pixelColor(pointer)
    canvas.replace_shapes(
        shapes=[_shape.with_vertex_moved(shape=shape, i=1, pos=(58, 40))]
    )
    without_neighbor = canvas.grab().toImage().pixelColor(pointer)

    assert canvas._hover.vertex == 0
    assert with_neighbor == without_neighbor


def test_overlapping_markers_fill_their_whole_union(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[("polygon", ((40, 40), (44, 40), (90, 90), (40, 90)))],
    )
    _hover_widget_point(canvas=canvas, at=(90, 90))

    drawn = canvas.grab().toImage().pixelColor(42, 40)

    assert drawn == _owner_palette(owner=0).hvertex_fill


def test_square_marker_outline_keeps_its_corners(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[("rectangle", ((80, 80), (140, 150)))],
    )
    _hover_widget_point(canvas=canvas, at=(80, 80))

    drawn = canvas.grab().toImage().pixelColor(73, 73)

    assert drawn == _owner_palette(owner=0).line


def test_orientation_arrow_draws_over_its_hovered_rotation_handle(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[
            ("oriented_rectangle", ((100, 150), (200, 150), (200, 162), (100, 162)))
        ],
        scale=0.5,
    )
    handle = canvas.transform_image_point_to_widget(point=QPointF(150, 162))
    _hover_widget_point(canvas=canvas, at=(handle.x(), handle.y()))
    with_arrow = canvas.grab().toImage()
    monkeypatch.setattr(
        _shape_render, "_build_shape_oriented_rectangle_arrow_path", lambda **_: None
    )
    without_arrow = canvas.grab().toImage()

    x, y = round(handle.x()), round(handle.y())
    arrow_pixels = [
        (px, py)
        for px, py in itertools.product(range(x - 15, x + 15), range(y - 15, y + 15))
        if with_arrow.pixel(px, py) != without_arrow.pixel(px, py)
    ]
    assert canvas._hover.rotation == 3
    assert arrow_pixels


_Target = tuple[int, str, int | None]


_SQUARE_LEFT: Final[_Points] = ((20, 20), (80, 20), (80, 90), (20, 90))


_SQUARE_RIGHT: Final[_Points] = ((80, 20), (140, 20), (140, 90), (80, 90))


def _hover_target(*, canvas: Canvas) -> _Target | None:
    hover = canvas._hover
    if hover.shape is None:
        return None
    owner = canvas.shapes.index(hover.shape)
    for kind in ("vertex", "rotation", "edge"):
        index = getattr(hover, kind)
        if index is not None:
            return owner, kind, index
    return owner, "body", None


def _press_and_drag_along(
    *,
    canvas: Canvas,
    qtbot: QtBot,
    loaded: list[Shape],
    path: list[tuple[int, int]],
) -> tuple[tuple[int | None, ...], _Target | None, list[int], QtCore.QPoint]:
    *approach, (x, y) = path
    pointer = QtCore.QPoint(x, y)
    for step in approach:
        _hover_widget_point(canvas=canvas, at=step)
    drawn_before = _drawn_owner(canvas=canvas, at=pointer)
    _hover_widget_point(canvas=canvas, at=(x, y))
    drawn = _drawn_owner(canvas=canvas, at=pointer)
    target = _hover_target(canvas=canvas)
    before = [shape.points.copy() for shape in loaded]

    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=pointer)
    held = _drawn_owner(canvas=canvas, at=pointer)
    end = pointer + QtCore.QPoint(9, 7)
    canvas.mouseMoveEvent(
        QtGui.QMouseEvent(
            QtCore.QEvent.Type.MouseMove,
            QPointF(end),
            QPointF(end),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)

    moved = [
        owner
        for owner, (points, shape) in enumerate(zip(before, loaded, strict=True))
        if not np.array_equal(points, _latest(canvas=canvas, shape=shape).points)
    ]
    return (drawn_before, drawn, held), target, moved, end


@pytest.mark.parametrize(
    ("shapes", "path", "grabbed", "selected", "locked"),
    [
        pytest.param(
            [("rectangle", ((5, 5), (80, 45))), ("point", ((9, 8),))],
            [(9, 8)],
            (1, "body", None),
            (),
            (),
            id="issue_point_over_box_corner",
        ),
        pytest.param(
            [("point", ((9, 8),)), ("rectangle", ((5, 5), (80, 45)))],
            [(9, 8)],
            (0, "body", None),
            (),
            (),
            id="issue_point_under_box_corner",
        ),
        pytest.param(
            [
                ("oriented_rectangle", ((20, 35), (80, 35), (80, 70), (20, 70))),
                ("rectangle", ((50, 43), (90, 75))),
            ],
            [(50, 35)],
            (0, "rotation", 1),
            (),
            (),
            id="issue_rotation_handle_beside_corner",
        ),
        pytest.param(
            [("rectangle", ((10, 20), (40, 50))), ("rectangle", ((48, 50), (90, 80)))],
            [(42, 50)],
            (0, "vertex", 2),
            (),
            (),
            id="issue_vertex_beside_upper_vertex",
        ),
        pytest.param(
            [
                ("rectangle", ((80, 80), (40, 45))),
                ("rectangle", ((84, 80), (140, 150))),
            ],
            [(113, 105), (82, 80)],
            (0, "vertex", 0),
            (0,),
            (),
            id="astra_selection",
        ),
        pytest.param(
            [
                ("rectangle", ((80, 80), (40, 45))),
                ("rectangle", ((84, 80), (140, 150))),
            ],
            [(51, 60), (82, 80)],
            (0, "vertex", 0),
            (0,),
            (),
            id="astra_press_reorder",
        ),
        pytest.param(
            [
                ("rectangle", ((80, 80), (40, 45))),
                ("rectangle", ((88, 80), (140, 150))),
            ],
            [(45, 50), (80, 80), (81, 80), (82, 80), (83, 80), (84, 80), (85, 80)]
            + [(86, 80)],
            (0, "vertex", 0),
            (),
            (),
            id="astra_highlight",
        ),
        pytest.param(
            [
                ("rectangle", ((80, 80), (45, 45))),
                ("rectangle", ((80, 80), (140, 150))),
            ],
            [(110, 110), (80, 80)],
            (0, "vertex", 0),
            (),
            (1,),
            id="astra_locked",
        ),
        pytest.param(
            [("point", ((80, 80),))],
            [(15, 15), (76, 78)],
            (0, "body", None),
            (),
            (),
            id="astra_point_rim",
        ),
        pytest.param(
            [
                ("rectangle", ((83, 60), (170, 150))),
                ("rectangle", ((75, 60), (155, 140))),
            ],
            [(79, 95), (79, 60)],
            (0, "vertex", 0),
            (0,),
            (),
            id="sol_selected_corner",
        ),
        pytest.param(
            [
                ("rectangle", ((90, 80), (40, 43))),
                ("rectangle", ((100, 80), (170, 130))),
            ],
            [(90, 80), (91, 80), (92, 80), (93, 80), (94, 80), (96, 80)],
            (0, "vertex", 0),
            (),
            (),
            id="sol_highlight_tip",
        ),
        pytest.param(
            [
                ("rectangle", ((80, 80), (30, 45))),
                ("rectangle", ((84, 80), (175, 130))),
            ],
            [(82, 80)],
            (0, "vertex", 0),
            (),
            (1,),
            id="sol_locked_corner",
        ),
        pytest.param(
            [("rectangle", ((88, 75), (140, 130))), ("point", ((90.8, 80.5),))],
            [(95, 81)],
            (1, "body", None),
            (),
            (),
            id="sol_point_rim",
        ),
        pytest.param(
            [
                ("point", ((94.5, 82.5),)),
                (
                    "oriented_rectangle",
                    ((49.5, 80.5), (139.5, 80.5), (139.5, 81), (49.5, 81)),
                ),
            ],
            [(94, 82)],
            (1, "rotation", 3),
            (),
            (),
            id="sol_handle_hole",
        ),
        pytest.param(
            [
                ("rectangle", ((99, 89), (163, 140))),
                ("rectangle", ((90.2, 80.2), (40, 45))),
            ],
            [(90, 80), (97, 87)],
            (0, "vertex", 0),
            (),
            (),
            id="sol_bevel",
        ),
        pytest.param(
            [("polygon", _SQUARE_LEFT), ("polygon", _SQUARE_RIGHT)],
            [(80, 0), (80, 4), (80, 8), (80, 12), (80, 16), (80, 20)],
            (0, "vertex", 1),
            (0,),
            (),
            id="opus_t1_selected",
        ),
        pytest.param(
            [("polygon", _SQUARE_LEFT), ("polygon", _SQUARE_RIGHT)],
            [(80, 0), (80, 6), (80, 12), (79, 16), (79, 18)],
            (0, "vertex", 1),
            (),
            (1,),
            id="opus_t3_locked",
        ),
        pytest.param(
            [
                ("polygon", ((20, 20), (60, 40), (20, 90))),
                ("polygon", ((66, 40), (140, 20), (140, 90))),
            ],
            [(35, 55), (56, 40), (58, 40), (60, 40), (61, 40), (62, 40), (63, 40)]
            + [(64, 40), (65, 40), (66, 40)],
            (0, "vertex", 1),
            (),
            (),
            id="opus_t4_jump",
        ),
        pytest.param(
            [("polygon", ((40, 40), (48, 40), (70, 70), (40, 70)))],
            [(40, 40), (46, 40)],
            (0, "vertex", 0),
            (),
            (),
            id="hovered_vertex_over_neighbor",
        ),
    ],
)
def test_press_grabs_the_marker_drawn_on_top_under_the_pointer(
    *,
    canvas: Canvas,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    shapes: list[tuple[ShapeType, _Points]],
    path: list[tuple[int, int]],
    grabbed: _Target,
    selected: tuple[int, ...],
    locked: tuple[int, ...],
) -> None:
    loaded = _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=shapes,
        selected=selected,
        locked=locked,
    )

    drawn, target, moved, end = _press_and_drag_along(
        canvas=canvas, qtbot=qtbot, loaded=loaded, path=path
    )

    owner, kind, index = grabbed
    assert drawn == (owner, owner, owner)
    assert target == grabbed
    assert moved == [owner]
    if kind == "vertex":
        assert index is not None
        latest = _latest(canvas=canvas, shape=loaded[owner])
        assert tuple(_shape.vertices(shape=latest)[index]) == (end.x(), end.y())


@pytest.mark.parametrize(
    ("shapes", "scale", "pointer"),
    [
        pytest.param(
            [("rectangle", ((86, 92), (30, 30))), ("point", ((95, 97),))],
            0.9,
            (82, 82),
            id="point_sliver_qt_leaves_unpainted",
        ),
        pytest.param(
            [("rectangle", ((80, 80), (145, 140))), ("point", ((84, 86),))],
            0.75,
            (57, 64),
            id="point_rim_qt_leaves_unpainted",
        ),
        pytest.param(
            [("rectangle", ((80, 80), (145, 140))), ("point", ((83.99, 86),))],
            0.75,
            (57, 64),
            id="point_rim_qt_leaves_unpainted_off_grid",
        ),
    ],
)
def test_press_grabs_the_corner_a_point_beside_it_leaves_unpainted(
    *,
    canvas: Canvas,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    shapes: list[tuple[ShapeType, _Points]],
    scale: float,
    pointer: tuple[int, int],
) -> None:
    loaded = _load_owned_shapes(
        canvas=canvas, monkeypatch=monkeypatch, shapes=shapes, scale=scale
    )

    drawn, target, moved, _ = _press_and_drag_along(
        canvas=canvas, qtbot=qtbot, loaded=loaded, path=[(2, 2), pointer]
    )

    assert drawn == (0, 0, 0)
    assert target == (0, "vertex", 0)
    assert moved == [0]


def test_press_skips_a_marker_too_small_to_draw(
    *, canvas: Canvas, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    point, box = _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[("point", ((80.5, 80),)), ("rectangle", ((87, 80), (140, 45)))],
        point_size=0,
    )
    _hover_widget_point(canvas=canvas, at=(15, 15))
    drawn = _drawn_owner(canvas=canvas, at=QtCore.QPoint(80, 80))
    _hover_widget_point(canvas=canvas, at=(80, 80))

    _drag(
        qtbot=qtbot,
        canvas=canvas,
        start=QtCore.QPoint(80, 80),
        end=QtCore.QPoint(80, 92),
    )

    assert drawn is None
    assert _latest(canvas=canvas, shape=point).points.tolist() == [[80.5, 80]]
    assert _latest(canvas=canvas, shape=box).points.tolist() == [[80, 92], [140, 45]]


@pytest.mark.parametrize(
    ("left", "end", "area"),
    [
        pytest.param(60, QtCore.QPoint(60, 92), 960, id="astra_flatleft"),
        pytest.param(50, QtCore.QPoint(55, 110), 2550, id="sol_flat_left_end"),
    ],
)
def test_flattened_oriented_rectangle_reopens_from_its_left_end(
    *,
    canvas: Canvas,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    left: int,
    end: QtCore.QPoint,
    area: float,
) -> None:
    (shape,) = _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[("oriented_rectangle", ((left, 80), (140, 80), (140, 80), (left, 80)))],
    )
    _hover_widget_point(canvas=canvas, at=(left, 80))
    target = _hover_target(canvas=canvas)

    _drag(qtbot=qtbot, canvas=canvas, start=QtCore.QPoint(left, 80), end=end)

    points = _latest(canvas=canvas, shape=shape).points
    sides = np.stack([points[1] - points[0], points[3] - points[0]])
    assert target == (0, "vertex", 0)
    assert abs(np.linalg.det(sides)) == pytest.approx(area)


@pytest.mark.parametrize(
    "center",
    [
        pytest.param((80, 80), id="astra_coincident"),
        pytest.param((90, 80), id="sol_coincident_points"),
    ],
)
def test_coincident_points_move_only_the_one_drawn_on_top(
    *,
    canvas: Canvas,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    center: tuple[int, int],
) -> None:
    selected, hidden = _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[("point", (center,)), ("point", (center,))],
        selected=(0,),
    )
    drawn = _drawn_owner(canvas=canvas, at=QtCore.QPoint(*center))
    outcomes = set()
    for dx, dy in itertools.product(range(-5, 6), repeat=2):
        if dx * dx + dy * dy > 25:
            continue
        canvas.replace_shapes(
            shapes=[
                dataclasses.replace(shape, points=[center])
                for shape in (selected, hidden)
            ]
        )
        canvas.selected_shapes = [_latest(canvas=canvas, shape=selected)]
        _hover_widget_point(canvas=canvas, at=(15, 15))
        pointer = QtCore.QPoint(center[0] + dx, center[1] + dy)
        _hover_widget_point(canvas=canvas, at=(pointer.x(), pointer.y()))
        target = _hover_target(canvas=canvas)
        _drag(
            qtbot=qtbot,
            canvas=canvas,
            start=pointer,
            end=pointer + QtCore.QPoint(0, 12),
        )
        moved = tuple(
            owner
            for owner, shape in enumerate((selected, hidden))
            if not np.array_equal(_latest(canvas=canvas, shape=shape).points[0], center)
        )
        outcomes.add((target, moved))

    assert drawn == 0
    assert outcomes == {(None, ()), ((0, "body", None), (0,))}


def test_crossing_bodies_leaves_the_shared_corner_marker_in_place(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[("polygon", _SQUARE_LEFT), ("polygon", _SQUARE_RIGHT)],
    )
    drawn = []
    for x in [50, 78, 82, 110, 82, 78]:
        _hover_widget_point(canvas=canvas, at=(x, 70))
        drawn.append(_drawn_owner(canvas=canvas, at=QtCore.QPoint(80, 20)))

    assert drawn == [1] * 6


@pytest.mark.parametrize(
    ("shapes", "selected", "scale", "box"),
    [
        pytest.param(
            [
                ("polygon", ((20, 20), (60, 40), (20, 90))),
                ("polygon", ((66, 40), (140, 20), (140, 90))),
            ],
            (),
            1.0,
            (48, 28, 80, 52),
            id="close6",
        ),
        pytest.param(
            [("polygon", _SQUARE_LEFT), ("polygon", _SQUARE_RIGHT)],
            (0,),
            1.0,
            (66, 8, 96, 34),
            id="shared_left_sel",
        ),
        pytest.param(
            [("polygon", _SQUARE_LEFT), ("polygon", _SQUARE_RIGHT)],
            (),
            1.0,
            (66, 8, 96, 34),
            id="shared_none",
        ),
        pytest.param(
            [("rectangle", ((20, 20), (130, 90))), ("point", ((28, 25),))],
            (),
            1.0,
            (10, 10, 42, 38),
            id="point_corner",
        ),
        pytest.param(
            [
                ("oriented_rectangle", ((20, 40), (90, 40), (90, 90), (20, 90))),
                ("polygon", ((61, 33), (140, 33), (140, 100))),
            ],
            (),
            1.0,
            (44, 24, 74, 52),
            id="handle_corner",
        ),
        pytest.param(
            [
                ("polygon", ((40, 40), (120, 80), (40, 120))),
                ("polygon", ((130, 80), (260, 40), (260, 120))),
            ],
            (),
            0.5,
            (50, 30, 75, 50),
            id="zoom_out_close",
        ),
    ],
)
def test_hover_keeps_the_marker_still_drawn_under_the_pointer(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
    shapes: list[tuple[ShapeType, _Points]],
    selected: tuple[int, ...],
    scale: float,
    box: tuple[int, int, int, int],
) -> None:
    _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=shapes,
        selected=selected,
        scale=scale,
    )
    monkeypatch.setattr(_shape_render, "_paint_outline_and_fill", lambda **_: None)
    images: dict[tuple[object, ...], QtGui.QImage] = {}

    def marker_owner(x: int, y: int) -> int | None:
        state = (
            id(canvas._hover.shape),
            canvas._highlight,
            canvas._rotation_highlight,
        )
        if state not in images:
            images[state] = canvas.grab().toImage()
        owners = {
            _owner_of(color=images[state].pixelColor(x + dx, y + dy))
            for dx, dy in itertools.product((-1, 0), repeat=2)
        }
        return owners.pop() if len(owners) == 1 else None

    left, top, right, bottom = box
    rows = [[(x, y) for x in range(left, right)] for y in range(top, bottom)]
    columns = [[(x, y) for y in range(top, bottom)] for x in range(left, right)]
    jumps = []
    for path in rows + columns:
        for steps in (path, path[::-1]):
            _hover_widget_point(canvas=canvas, at=(2, 2))
            previous = None
            for x, y in steps:
                drawn = marker_owner(x, y)
                _hover_widget_point(canvas=canvas, at=(x, y))
                target = _hover_target(canvas=canvas)
                if (
                    previous is not None
                    and previous[1] in ("vertex", "rotation")
                    and drawn == previous[0]
                    and target is not None
                    and target[0] != previous[0]
                ):
                    jumps.append((previous, (x, y), target))
                previous = target

    assert jumps == []


def _render_at(*, canvas: Canvas, ratio: float) -> QtGui.QImage:
    image = QtGui.QImage(canvas.size() * ratio, QtGui.QImage.Format.Format_ARGB32)
    image.setDevicePixelRatio(ratio)
    canvas.render(image)
    return image


def _drag_from(*, canvas: Canvas, start: QPointF, end: QPointF) -> None:
    left = Qt.MouseButton.LeftButton
    none = Qt.MouseButton.NoButton
    for send, kind, position, button, buttons in (
        (
            canvas.mousePressEvent,
            QtCore.QEvent.Type.MouseButtonPress,
            start,
            left,
            left,
        ),
        (canvas.mouseMoveEvent, QtCore.QEvent.Type.MouseMove, end, none, left),
        (
            canvas.mouseReleaseEvent,
            QtCore.QEvent.Type.MouseButtonRelease,
            end,
            left,
            none,
        ),
    ):
        send(
            QtGui.QMouseEvent(
                kind,
                position,
                position,
                button,
                buttons,
                Qt.KeyboardModifier.NoModifier,
            )
        )


@pytest.mark.parametrize(
    ("scale", "corners", "corner", "start", "end"),
    [
        pytest.param(
            0.75,
            [(80, 80), (88, 92), (28, 132), (20, 120)],
            0,
            QPointF(57, 64),
            QPointF(66, 71),
            id="75-percent",
        ),
        pytest.param(
            0.1,
            [(579.99, 440), (519.99, 350), (69.99, 650), (129.99, 740)],
            1,
            QPointF(49, 39),
            QPointF(49, 51),
            id="10-percent",
        ),
    ],
)
def test_drag_resizes_the_corner_an_overlapping_rotation_handle_leaves_unpainted(
    *,
    canvas: Canvas,
    scale: float,
    corners: list[tuple[float, float]],
    corner: int,
    start: QPointF,
    end: QPointF,
) -> None:
    canvas.pixmap = QtGui.QPixmap(2400, 1800)
    canvas.set_point_size(point_size=8)
    shape = _make_oriented_rectangle(corners=corners)
    canvas.load_shapes(shapes=[shape])
    canvas.scale = scale
    opposite = (corner + 2) % 4
    anchor = shape.points[opposite].copy()

    _drag_from(canvas=canvas, start=start, end=end)

    np.testing.assert_array_equal(
        _latest(canvas=canvas, shape=shape).points[opposite], anchor
    )
    image_end = canvas.transform_widget_point_to_image(point=end)
    assert tuple(_latest(canvas=canvas, shape=shape).points[corner]) == pytest.approx(
        (image_end.x(), image_end.y())
    )


def test_drag_grabs_the_vertex_whose_fill_covers_its_neighbors_outline(
    *, canvas: Canvas
) -> None:
    pixmap = QtGui.QPixmap(300, 220)
    pixmap.fill(Qt.GlobalColor.black)
    canvas.pixmap = pixmap
    canvas.set_point_size(point_size=8)
    shape = Shape(
        shape_type="polygon",
        points=np.array([(80, 80), (85, 80), (140, 160), (30, 160)], dtype=float),
    )
    canvas.load_shapes(shapes=[shape])
    canvas.selected_shapes = [shape]
    start = QPointF(80, 80)
    end = QPointF(67, 62)

    drawn = canvas.grab().toImage().pixelColor(start.toPoint())
    assert drawn == canvas._resolve_palette(label=None).vertex_fill

    _drag_from(canvas=canvas, start=start, end=end)

    np.testing.assert_array_equal(
        _latest(canvas=canvas, shape=shape).points,
        [(67, 62), (85, 80), (140, 160), (30, 160)],
    )


@pytest.mark.parametrize(
    ("ratio", "scale", "centers", "pointer"),
    [
        pytest.param(2.0, 1.0, ((40, 40.25), (35.499, 40.25)), (40, 40), id="retina"),
        pytest.param(
            2.0, 1.33, ((40, 40.25), (35.499, 40.25)), (40, 40), id="retina_zoomed"
        ),
        pytest.param(
            1.0, 1.0, ((40.5, 40), (46, 40.5)), (40.5, 40), id="fractional_pointer"
        ),
    ],
)
def test_press_grabs_the_marker_drawn_in_the_device_pixel_under_the_pointer(
    *,
    canvas: Canvas,
    monkeypatch: pytest.MonkeyPatch,
    ratio: float,
    scale: float,
    centers: tuple[tuple[float, float], tuple[float, float]],
    pointer: tuple[float, float],
) -> None:
    loaded = _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[("point", ((x / scale, y / scale),)) for x, y in centers],
        selected=(1,),
        scale=scale,
    )
    monkeypatch.setattr(canvas, "devicePixelRatioF", lambda: ratio)
    x, y = pointer
    drawn = _owner_of(
        color=_render_at(canvas=canvas, ratio=ratio).pixelColor(
            math.floor(x * ratio), math.floor(y * ratio)
        )
    )
    before = [shape.points.copy() for shape in loaded]

    _drag_from(canvas=canvas, start=QPointF(x, y), end=QPointF(x, y + 12))

    moved = [
        owner
        for owner, (points, shape) in enumerate(zip(before, loaded, strict=True))
        if not np.array_equal(points, _latest(canvas=canvas, shape=shape).points)
    ]
    assert drawn is not None
    assert moved == [drawn]


@pytest.mark.parametrize(
    ("locked_shape", "pointer"),
    [
        pytest.param(("point", ((39.75, 40),)), QtCore.QPoint(44, 40), id="point"),
        pytest.param(
            ("rectangle", ((10, 10), (40, 40))), QtCore.QPoint(43, 40), id="corner"
        ),
    ],
)
def test_press_on_a_locked_marker_over_a_selected_body_moves_nothing(
    *,
    canvas: Canvas,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    locked_shape: tuple[ShapeType, _Points],
    pointer: QtCore.QPoint,
) -> None:
    loaded = _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[locked_shape, ("rectangle", ((22, 22), (90, 90)))],
        selected=(1,),
        locked=(0,),
    )
    _hover_widget_point(canvas=canvas, at=(2, 2))
    drawn = _drawn_owner(canvas=canvas, at=pointer)
    _hover_widget_point(canvas=canvas, at=(pointer.x(), pointer.y()))
    target = _hover_target(canvas=canvas)
    before = [shape.points.copy() for shape in loaded]

    _drag(qtbot=qtbot, canvas=canvas, start=pointer, end=pointer + QtCore.QPoint(0, 12))

    moved = [
        owner
        for owner, (points, shape) in enumerate(zip(before, loaded, strict=True))
        if not np.array_equal(points, _latest(canvas=canvas, shape=shape).points)
    ]
    assert drawn == 0
    assert moved == []
    assert target == (0, "body", None)


def test_press_grabs_the_nearest_of_overlapping_vertices_in_one_shape(
    *, canvas: Canvas, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    (shape,) = _load_owned_shapes(
        canvas=canvas,
        monkeypatch=monkeypatch,
        shapes=[("polygon", ((80, 80), (83, 80), (140, 160), (30, 160)))],
    )
    _hover_widget_point(canvas=canvas, at=(2, 2))
    _hover_widget_point(canvas=canvas, at=(80, 80))

    _drag(
        qtbot=qtbot,
        canvas=canvas,
        start=QtCore.QPoint(80, 80),
        end=QtCore.QPoint(80, 92),
    )

    assert _latest(canvas=canvas, shape=shape).points.tolist() == [
        [80, 92],
        [83, 80],
        [140, 160],
        [30, 160],
    ]
