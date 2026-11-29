from __future__ import annotations

import math
from typing import Final

import numpy as np
import pytest
from PySide6.QtCore import QPoint
from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._shape import Shape
from labelme._widgets._canvas import Canvas

from ..conftest import close_or_pause
from .conftest import click_canvas_fraction
from .conftest import drag_canvas
from .conftest import hover_widget_pos
from .conftest import image_to_widget_pos
from .conftest import submit_label_dialog


def _centroid(*, points: np.ndarray) -> QPointF:
    return QPointF(float(points[:, 0].mean()), float(points[:, 1].mean()))


def _edge_lengths(*, points: np.ndarray) -> list[float]:
    n = len(points)
    return [float(np.linalg.norm(points[(i + 1) % n] - points[i])) for i in range(n)]


def _vertex_displacements(
    *, actual: np.ndarray, original: list[QPointF]
) -> list[float]:
    return [
        math.hypot(float(actual[i][0]) - o.x(), float(actual[i][1]) - o.y())
        for i, o in enumerate(original)
    ]


def _draw_oriented_rectangle(
    *,
    qtbot: QtBot,
    win: MainWindow,
    label: str,
    clicks: tuple[tuple[float, float], ...],
) -> None:
    canvas: Canvas = win._canvas_widgets.canvas
    win._switch_canvas_mode(edit=False, create_mode="oriented_rectangle")
    submit_label_dialog(qtbot=qtbot, label_dialog=win._label_dialog, label=label)
    for xy in clicks:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)
    qtbot.waitUntil(lambda: any(s.label == label for s in canvas.shapes))


def _load_box_at_unit_scale(*, win: MainWindow, corners: list[list[int]]) -> Shape:
    canvas = win._canvas_widgets.canvas
    canvas.scale = 1.0
    canvas.setFixedSize(canvas.pixmap.size())
    canvas.reset_view_offset()
    box = Shape(
        label="box",
        shape_type="oriented_rectangle",
        points=np.array(corners, dtype=np.float64),
        closed=True,
    )
    win._load_shapes(shapes=[box], replace=True)
    win._switch_canvas_mode(edit=True, create_mode=None)
    return box


def _drag_top_rotation_handle(
    *, qtbot: QtBot, win: MainWindow, box: Shape, start: QPoint, end: QPoint
) -> None:
    canvas = win._canvas_widgets.canvas
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=start)
    assert canvas._hover.shape is box
    assert canvas._hover.rotation == 1
    drag_canvas(
        qtbot=qtbot,
        canvas=canvas,
        button=Qt.MouseButton.LeftButton,
        start=start,
        end=end,
    )


def _top_edge_degrees(*, box: Shape) -> float:
    dx, dy = box.points[1] - box.points[0]
    return math.degrees(math.atan2(dy, dx))


def test_drag_rotation_handle_rotates_oriented_rectangle(
    *,
    qtbot: QtBot,
    raw_win: MainWindow,
    pause: bool,
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    _draw_oriented_rectangle(
        qtbot=qtbot,
        win=raw_win,
        label="rect",
        clicks=((0.25, 0.5), (0.5, 0.5), (0.5, 0.75)),
    )
    shape = next(s for s in canvas.shapes if s.label == "rect")
    original_points = [QPointF(float(p[0]), float(p[1])) for p in shape.points]
    original_centroid = _centroid(points=shape.points)
    original_edges = _edge_lengths(points=shape.points)

    raw_win._switch_canvas_mode(edit=True, create_mode=None)

    p0, p1 = original_points[0], original_points[1]
    handle = QPointF((p0.x() + p1.x()) / 2, (p0.y() + p1.y()) / 2)
    relative = handle - original_centroid
    angle = math.pi / 2
    target = original_centroid + QPointF(
        relative.x() * math.cos(angle) - relative.y() * math.sin(angle),
        relative.x() * math.sin(angle) + relative.y() * math.cos(angle),
    )

    handle_widget = image_to_widget_pos(canvas=canvas, image_pos=handle)
    target_widget = image_to_widget_pos(canvas=canvas, image_pos=target)
    qtbot.mouseMove(canvas, pos=handle_widget)
    assert canvas._hover.rotation == 1

    drag_canvas(
        qtbot=qtbot,
        canvas=canvas,
        button=Qt.MouseButton.LeftButton,
        start=handle_widget,
        end=target_widget,
    )

    rotated_centroid = _centroid(points=shape.points)
    assert rotated_centroid.x() == pytest.approx(original_centroid.x(), abs=1.0)
    assert rotated_centroid.y() == pytest.approx(original_centroid.y(), abs=1.0)

    rotated_edges = _edge_lengths(points=shape.points)
    for actual, expected in zip(rotated_edges, original_edges):
        assert actual == pytest.approx(expected, abs=1.0)

    moved = _vertex_displacements(actual=shape.points, original=original_points)
    assert min(moved) > 1.0

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def test_drag_along_rotation_handle_press_ray_keeps_box_angle(
    *, qtbot: QtBot, raw_win: MainWindow
) -> None:
    box = _load_box_at_unit_scale(
        win=raw_win, corners=[[40, 80], [120, 80], [120, 90], [40, 90]]
    )

    _drag_top_rotation_handle(
        qtbot=qtbot, win=raw_win, box=box, start=QPoint(84, 82), end=QPoint(88, 79)
    )

    assert _top_edge_degrees(box=box) == pytest.approx(0.0)


def test_drag_from_box_center_toward_grabbed_handle_keeps_box_angle(
    *, qtbot: QtBot, raw_win: MainWindow
) -> None:
    box = _load_box_at_unit_scale(
        win=raw_win, corners=[[208, 120], [288, 120], [288, 126], [208, 126]]
    )
    original = box.points.copy()

    _drag_top_rotation_handle(
        qtbot=qtbot, win=raw_win, box=box, start=QPoint(248, 123), end=QPoint(248, 119)
    )

    np.testing.assert_array_equal(box.points, original)


def test_drag_from_beside_box_center_turns_grabbed_handle_to_pointer(
    *, qtbot: QtBot, raw_win: MainWindow
) -> None:
    box = _load_box_at_unit_scale(
        win=raw_win, corners=[[208, 120], [289, 120], [289, 126], [208, 126]]
    )
    end = QPoint(248, 23)

    _drag_top_rotation_handle(
        qtbot=qtbot, win=raw_win, box=box, start=QPoint(248, 123), end=end
    )

    center_x, center_y = 248.5, 123.0
    pointer_angle = math.degrees(math.atan2(end.y() - center_y, end.x() - center_x))
    assert _top_edge_degrees(box=box) == pytest.approx(pointer_angle + 90)


def test_drag_vertex_out_of_pixmap_clips_oriented_rectangle(
    *,
    qtbot: QtBot,
    raw_win: MainWindow,
    pause: bool,
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    pixmap = canvas.pixmap
    assert pixmap is not None
    pixmap_width = float(pixmap.width())
    pixmap_height = float(pixmap.height())

    # Axis-aligned rect with the moving corner (vertex 2) starting in the
    # interior. Vertex order produced by oriented-rectangle creation:
    #   0 = anchor, 1 = end of locked edge, 2 = moving (opposite anchor),
    #   3 = perpendicular adjacent.
    _draw_oriented_rectangle(
        qtbot=qtbot,
        win=raw_win,
        label="rect",
        clicks=((0.3, 0.4), (0.7, 0.4), (0.7, 0.6)),
    )
    shape = next(s for s in canvas.shapes if s.label == "rect")

    raw_win._switch_canvas_mode(edit=True, create_mode=None)

    original_points = [QPointF(float(p[0]), float(p[1])) for p in shape.points]
    moving_vertex = QPointF(float(shape.points[2][0]), float(shape.points[2][1]))
    # Drag past the top edge of the image so the unclipped target lies above
    # the pixmap. The clip logic must keep all four corners inside the image
    # while preserving the parallelogram.
    target_image_pos = QPointF(moving_vertex.x(), -pixmap_height)

    start_widget = image_to_widget_pos(canvas=canvas, image_pos=moving_vertex)
    end_widget = image_to_widget_pos(canvas=canvas, image_pos=target_image_pos)
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=start_widget)
    assert canvas._hover.vertex == 2
    drag_canvas(
        qtbot=qtbot,
        canvas=canvas,
        button=Qt.MouseButton.LeftButton,
        start=start_widget,
        end=end_widget,
    )

    moved = _vertex_displacements(actual=shape.points, original=original_points)
    assert max(moved) > 1.0, "Drag did not move any vertex"

    _CLIP_TOLERANCE: Final = 1e-3
    for point in shape.points:
        assert -_CLIP_TOLERANCE <= float(point[0]) <= pixmap_width + _CLIP_TOLERANCE
        assert -_CLIP_TOLERANCE <= float(point[1]) <= pixmap_height + _CLIP_TOLERANCE

    p0, p1, p2, p3 = shape.points
    side_01 = p1 - p0
    side_32 = p2 - p3
    assert float(side_01[0]) == pytest.approx(float(side_32[0]), abs=1e-3)
    assert float(side_01[1]) == pytest.approx(float(side_32[1]), abs=1e-3)

    edges = _edge_lengths(points=shape.points)
    assert min(edges) > 1.0

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def test_oriented_rectangle_disallows_add_and_remove_point(
    *,
    qtbot: QtBot,
    raw_win: MainWindow,
    pause: bool,
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    _draw_oriented_rectangle(
        qtbot=qtbot,
        win=raw_win,
        label="rect",
        clicks=((0.3, 0.4), (0.7, 0.4), (0.7, 0.6)),
    )
    shape = next(s for s in canvas.shapes if s.label == "rect")
    num_points = len(shape.points)

    raw_win._switch_canvas_mode(edit=True, create_mode=None)

    # Hovering over an edge midpoint enables `add_point_to_edge` for polygons,
    # but oriented_rectangle's `can_add_point()` is False so the canvas must
    # leave the action disabled.
    assert shape.can_add_point() is False
    p0, p1 = shape.points[0], shape.points[1]
    edge_midpoint = QPointF(
        (float(p0[0]) + float(p1[0])) / 2, (float(p0[1]) + float(p1[1])) / 2
    )
    edge_widget = image_to_widget_pos(canvas=canvas, image_pos=edge_midpoint)
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=edge_widget)
    assert not raw_win._actions.add_point_to_edge.isEnabled()

    # Alt+Shift+Click on a vertex removes points from polygons; for
    # oriented_rectangle `Shape.remove_point` bails out because
    # `can_remove_point()` is False, so the vertex count must not change.
    vertex_widget = image_to_widget_pos(
        canvas=canvas,
        image_pos=QPointF(float(shape.points[0][0]), float(shape.points[0][1])),
    )
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=vertex_widget)
    qtbot.mouseClick(
        canvas,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier,
        pos=vertex_widget,
    )
    assert len(shape.points) == num_points

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)
