from __future__ import annotations

import itertools
import math
from typing import Final
from typing import Literal

import numpy as np
import pytest
from PySide6 import QtCore
from PySide6 import QtGui

from labelme._shape import Shape
from labelme._shape import ShapeType
from labelme._widgets import _shape_render
from labelme._widgets._shape_render import RENDER_HINTS
from labelme._widgets._shape_render import Palette
from labelme._widgets._shape_render import ShapeRenderContext
from labelme._widgets._shape_render import VertexHighlight
from labelme._widgets._shape_render import bounds
from labelme._widgets._shape_render import intersects_rect
from labelme._widgets._shape_render import is_hit_by_point
from labelme._widgets._shape_render import marker_coverages
from labelme._widgets._shape_render import marker_stack
from labelme._widgets._shape_render import render_shape

_SIZE: Final = 200


def _polygon(*, label: str | None) -> Shape:
    return Shape(
        label=label,
        shape_type="polygon",
        points=np.array([[50, 50], [150, 50], [150, 150], [50, 150]], dtype=np.float64),
        closed=True,
    )


def _unit_square_polygon() -> Shape:
    return Shape(
        shape_type="polygon",
        points=np.array([[0, 0], [10, 0], [10, 10], [0, 10]], dtype=np.float64),
        closed=True,
    )


def _render(
    *,
    shape: Shape,
    show_label: bool,
    scale: float,
    highlight: VertexHighlight | None,
    rotation_highlight: VertexHighlight | None,
    background: QtCore.Qt.GlobalColor = QtCore.Qt.GlobalColor.white,
) -> QtGui.QImage:
    image = QtGui.QImage(_SIZE, _SIZE, QtGui.QImage.Format.Format_ARGB32)
    image.fill(background)
    painter = QtGui.QPainter(image)
    context = ShapeRenderContext(
        scale=scale,
        palette=Palette.from_rgb(rgb=(255, 0, 0)),
        point_size=8,
        point_type="round",
        selected=False,
        fill=False,
        highlight=highlight,
        rotation_highlight=rotation_highlight,
        show_label=show_label,
    )
    render_shape(painter=painter, shape=shape, context=context)
    painter.end()
    return image


def _diff_rows(*, a: QtGui.QImage, b: QtGui.QImage, bottom: int) -> int:
    # Only the label text differs between renders; everything else (outline,
    # vertices) is identical, so the per-pixel diff isolates the text. Restrict
    # to rows above the shape top edge to assert the text is anchored there.
    count = 0
    for y in range(bottom):
        for x in range(a.width()):
            if a.pixelColor(x, y) != b.pixelColor(x, y):
                count += 1
    return count


def _shape(*, shape_type: ShapeType, points: list[list[float]]) -> Shape:
    return Shape(
        label="a",
        shape_type=shape_type,
        points=np.array(points, dtype=np.float64),
    )


@pytest.mark.parametrize(
    ("shape_type", "points", "expected"),
    [
        ("rectangle", [[10, 10], [50, 30]], (10.0, 10.0, 40.0, 20.0)),
        # Corners in either order describe the same rectangle.
        ("rectangle", [[50, 30], [10, 10]], (10.0, 10.0, 40.0, 20.0)),
        ("mask", [[10, 10], [50, 30]], (10.0, 10.0, 40.0, 20.0)),
        # radius = ||(3, 4)|| = 5, so the box is the point (0, 0) inflated by 5.
        ("circle", [[0, 0], [3, 4]], (-5.0, -5.0, 10.0, 10.0)),
        (
            "oriented_rectangle",
            [[0, 0], [10, 0], [10, 5], [0, 5]],
            (0.0, 0.0, 10.0, 5.0),
        ),
        ("polygon", [[0, 0], [10, 0], [10, 5], [0, 5]], (0.0, 0.0, 10.0, 5.0)),
        # A single point bounds to a zero-size rect at its own location.
        ("point", [[100, 100]], (100.0, 100.0, 0.0, 0.0)),
    ],
)
def test_bounds_spans_the_shape(
    *,
    shape_type: ShapeType,
    points: list[list[float]],
    expected: tuple[float, float, float, float],
) -> None:
    shape = _shape(shape_type=shape_type, points=points)
    assert bounds(shape=shape).getRect() == expected


@pytest.mark.parametrize(
    # Each shape type guards on its own point count; before that guard is met
    # (mid-draw), bounds must be the null rect rather than crash.
    ("shape_type", "points"),
    [
        ("rectangle", [[5, 5]]),
        ("mask", [[5, 5]]),
        ("circle", [[5, 5]]),
        ("oriented_rectangle", [[0, 0], [10, 0], [10, 5]]),
        ("polygon", []),
    ],
)
def test_bounds_is_empty_for_incomplete_shape(
    *, shape_type: ShapeType, points: list[list[float]]
) -> None:
    shape = _shape(shape_type=shape_type, points=points)
    assert bounds(shape=shape).getRect() == (0.0, 0.0, 0.0, 0.0)


@pytest.mark.usefixtures("qapp")
def test_show_labels_draws_text_above_shape() -> None:
    shape = _polygon(label="car")
    # The polygon top edge sits at y=50, so the label text lands above it.
    assert (
        _diff_rows(
            a=_render(
                shape=shape,
                show_label=True,
                scale=1.0,
                highlight=None,
                rotation_highlight=None,
            ),
            b=_render(
                shape=shape,
                show_label=False,
                scale=1.0,
                highlight=None,
                rotation_highlight=None,
            ),
            bottom=48,
        )
        > 0
    )


@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize("group_id", [0, 3])
def test_show_labels_draws_group_id(*, group_id: int) -> None:
    grouped = _polygon(label="person")
    grouped.group_id = group_id
    expected = _polygon(label=f"person ({group_id})")

    assert _render(
        shape=grouped,
        show_label=True,
        scale=1.0,
        highlight=None,
        rotation_highlight=None,
    ) == _render(
        shape=expected,
        show_label=True,
        scale=1.0,
        highlight=None,
        rotation_highlight=None,
    )


@pytest.mark.usefixtures("qapp")
def test_empty_label_draws_no_text() -> None:
    for label in (None, ""):
        shape = _polygon(label=label)
        assert (
            _diff_rows(
                a=_render(
                    shape=shape,
                    show_label=True,
                    scale=1.0,
                    highlight=None,
                    rotation_highlight=None,
                ),
                b=_render(
                    shape=shape,
                    show_label=False,
                    scale=1.0,
                    highlight=None,
                    rotation_highlight=None,
                ),
                bottom=_SIZE,
            )
            == 0
        )


@pytest.mark.usefixtures("qapp")
def test_point_shape_label_is_drawn() -> None:
    # A single-point shape has a degenerate bounding box; the label must still
    # render (anchored at the point itself).
    shape = Shape(
        label="car",
        shape_type="point",
        points=np.array([[100, 100]], dtype=np.float64),
    )
    assert (
        _diff_rows(
            a=_render(
                shape=shape,
                show_label=True,
                scale=1.0,
                highlight=None,
                rotation_highlight=None,
            ),
            b=_render(
                shape=shape,
                show_label=False,
                scale=1.0,
                highlight=None,
                rotation_highlight=None,
            ),
            bottom=_SIZE,
        )
        > 0
    )


@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize(
    # The probe is a screen pixel on the zoomed outline, away from any vertex
    # marker, so the test also fails when the outline is not drawn at all.
    ("shape_type", "points", "outline_probe"),
    [
        ("rectangle", [[20, 30], [70, 60]], (90, 60)),
        ("mask", [[20, 30], [70, 60]], (90, 60)),
        # radius = ||(15, 20)|| = 25
        ("circle", [[50, 50], [65, 70]], (100, 50)),
        ("line", [[20, 30], [70, 30]], (90, 60)),
        ("linestrip", [[20, 30], [70, 30], [70, 60]], (90, 60)),
        ("polygon", [[20, 30], [70, 30], [70, 60], [20, 60]], (90, 60)),
        # The first edge of an oriented rectangle while it is being dragged. The
        # finished loop is left out: its orientation arrow has a fixed
        # image-space size, so pre-scaling the corners does not pre-scale it.
        ("oriented_rectangle", [[20, 30], [70, 30]], (90, 60)),
    ],
)
def test_outline_scales_like_its_points(
    *, shape_type: ShapeType, points: list[list[float]], outline_probe: tuple[int, int]
) -> None:
    # Vertex markers are sized in screen pixels, so they match in both renders
    # and the equality isolates the outline.
    shape = _shape(shape_type=shape_type, points=points)
    shape.closed = shape_type == "polygon"
    prescaled = _shape(shape_type=shape_type, points=(np.array(points) * 2).tolist())
    prescaled.closed = shape.closed
    rendered = _render(
        shape=shape,
        show_label=False,
        scale=2.0,
        highlight=None,
        rotation_highlight=None,
    )
    assert rendered.pixelColor(*outline_probe) != QtGui.QColor(255, 255, 255)
    assert rendered == _render(
        shape=prescaled,
        show_label=False,
        scale=1.0,
        highlight=None,
        rotation_highlight=None,
    )


@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize(
    # A pixel halfway along the segment that must not exist: a linestrip is
    # open even once committed (which flags it closed like every finished
    # shape), and prompt points are markers with nothing joining them.
    ("shape_type", "points", "gap_probe"),
    [
        ("linestrip", [[20, 20], [120, 20], [120, 120]], (70, 70)),
        ("points", [[20, 20], [120, 20]], (70, 20)),
    ],
)
def test_no_outline_where_points_are_not_joined(
    *, shape_type: ShapeType, points: list[list[float]], gap_probe: tuple[int, int]
) -> None:
    shape = _shape(shape_type=shape_type, points=points)
    shape.closed = True
    image = _render(
        shape=shape,
        show_label=False,
        scale=1.0,
        highlight=None,
        rotation_highlight=None,
    )
    assert image.pixelColor(*gap_probe) == QtGui.QColor(255, 255, 255)


def _mask_shape() -> Shape:
    # A non-square True block at an asymmetric origin, so its x and y centers
    # differ and the test pins the row/col-to-x/y axis mapping (a swap in either
    # the origin offset or the point construction would move the outline off the
    # expected center). The block stays clear of the bbox rect, which for a mask
    # shape is the only other stroke drawn.
    mask = np.zeros((40, 40), dtype=bool)
    mask[12:20, 16:26] = True
    return Shape(
        label=None,
        shape_type="mask",
        points=np.array([[5, 8], [45, 48]], dtype=np.float64),
        mask=mask,
    )


def _outline_pixels(*, image: QtGui.QImage) -> list[tuple[int, int]]:
    # Restrict to the central window so the bbox rect at the edges does not
    # contaminate the mask block's outline; the opaque line color isolates the
    # outline from the semi-transparent fill blended over the white canvas.
    edge = QtGui.QColor(255, 0, 0)
    return [
        (x, y)
        for y in range(15, 35)
        for x in range(15, 35)
        if image.pixelColor(x, y) == edge
    ]


def _outline_center(*, image: QtGui.QImage) -> tuple[float, float]:
    pixels = _outline_pixels(image=image)
    assert pixels
    xs, ys = zip(*pixels, strict=True)
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


@pytest.mark.usefixtures("qapp")
def test_mask_outline_aligns_with_fill() -> None:
    # The mask fill is rasterized at the correct position; the contour outline
    # must be centered on that same block, not sit a pixel off from it.
    shape = _mask_shape()
    image = _render(
        shape=shape,
        show_label=False,
        scale=1.0,
        highlight=None,
        rotation_highlight=None,
    )
    outline = _outline_center(image=image)
    assert shape.mask is not None
    ys, xs = np.nonzero(shape.mask)
    origin = shape.points[0]
    expected = (
        origin[0] + (xs.min() + xs.max()) / 2,
        origin[1] + (ys.min() + ys.max()) / 2,
    )
    assert abs(outline[0] - expected[0]) <= 0.5
    assert abs(outline[1] - expected[1]) <= 0.5


@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize("fill_mask", [True, False])
@pytest.mark.parametrize("outline", [True, False])
def test_mask_draws_fill_and_edge_as_asked(*, fill_mask: bool, outline: bool) -> None:
    image = QtGui.QImage(_SIZE, _SIZE, QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtGui.QColor(255, 255, 255))
    painter = QtGui.QPainter(image)
    render_shape(
        painter=painter,
        shape=_mask_shape(),
        context=ShapeRenderContext(
            scale=1.0,
            palette=Palette.from_rgb(rgb=(255, 0, 0)),
            point_size=8,
            point_type="round",
            selected=False,
            fill=False,
            highlight=None,
            rotation_highlight=None,
            fill_mask=fill_mask,
            outline=outline,
        ),
    )
    painter.end()

    inside = image.pixelColor(25, 23)  # inside the mask's True block
    assert (inside != QtGui.QColor(255, 255, 255)) is fill_mask
    assert bool(_outline_pixels(image=image)) is outline


@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize("outline", [True, False])
def test_polygon_without_outline_draws_its_fill_alone(*, outline: bool) -> None:
    image = QtGui.QImage(_SIZE, _SIZE, QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtGui.QColor(255, 255, 255))
    painter = QtGui.QPainter(image)
    render_shape(
        painter=painter,
        shape=_polygon(label=None),
        context=ShapeRenderContext(
            scale=1.0,
            palette=Palette.from_rgb(rgb=(255, 0, 0)),
            point_size=8,
            point_type="round",
            selected=False,
            fill=True,
            highlight=None,
            rotation_highlight=None,
            outline=outline,
        ),
    )
    painter.end()

    white = QtGui.QColor(255, 255, 255)
    assert image.pixelColor(100, 100) != white  # the fill
    # Outside the polygon, beside its top-left vertex marker.
    assert (image.pixelColor(47, 47) != white) is outline


@pytest.mark.usefixtures("qapp")
def test_label_anchor_tracks_scale() -> None:
    shape = _polygon(label="car")
    # At scale 0.5 the shape top moves from y=50 to y=25, so the label follows
    # into the band above y=24 rather than staying near y=48.
    assert (
        _diff_rows(
            a=_render(
                shape=shape,
                show_label=True,
                scale=0.5,
                highlight=None,
                rotation_highlight=None,
            ),
            b=_render(
                shape=shape,
                show_label=False,
                scale=0.5,
                highlight=None,
                rotation_highlight=None,
            ),
            bottom=24,
        )
        > 0
    )


def _hit(*, shape: Shape, point: tuple[float, float], scale: float) -> bool:
    return is_hit_by_point(
        shape=shape,
        point=np.array(point, dtype=np.float64),
        scale=scale,
        point_size=8,
        epsilon=5.0,
    )


@pytest.mark.parametrize("scale", [0.5, 1.0, 2.0])
def test_line_is_hit_near_its_segment(*, scale: float) -> None:
    shape = Shape(
        shape_type="line",
        points=np.array([[0, 0], [100, 0]], dtype=np.float64),
    )
    # The pick radius is 5 screen pixels, so probes at 4 and 6 screen pixels
    # straddle it; they are converted to image space for the zoom under test.
    assert _hit(shape=shape, point=(50, 4 / scale), scale=scale) is True
    assert _hit(shape=shape, point=(50, 6 / scale), scale=scale) is False


def test_linestrip_hit_ignores_phantom_closing_edge() -> None:
    shape = Shape(
        shape_type="linestrip",
        points=np.array([[0, 0], [100, 0], [100, 100]], dtype=np.float64),
    )
    # Near a real segment (the bottom edge) is a hit.
    assert _hit(shape=shape, point=(50, 2), scale=1.0) is True
    # The diagonal from the last point back to the first is never drawn, so a
    # click on it must not register as a hit.
    assert _hit(shape=shape, point=(50, 50), scale=1.0) is False


def test_rectangle_body_hit_reaches_its_corners() -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([[0, 0], [100, 100]], dtype=np.float64),
    )
    # (5, 5) is inside the rectangle but outside its inscribed ellipse.
    assert _hit(shape=shape, point=(5, 5), scale=1.0) is True


def test_circle_body_hit_is_round_not_its_bounding_box() -> None:
    shape = Shape(
        shape_type="circle",
        points=np.array([[50, 50], [65, 70]], dtype=np.float64),
    )
    assert _hit(shape=shape, point=(50, 50), scale=1.0) is True
    # (28, 28) is inside the bounding box but 31 units from the center, past
    # the radius of 25.
    assert _hit(shape=shape, point=(28, 28), scale=1.0) is False


def test_points_shape_is_never_body_hit() -> None:
    shape = Shape(
        shape_type="points",
        points=np.array([[10, 10], [20, 20]], dtype=np.float64),
    )
    assert _hit(shape=shape, point=(10, 10), scale=1.0) is False


@pytest.mark.parametrize("scale", [0.5, 1.0, 2.0])
def test_point_shape_hit_within_radius(*, scale: float) -> None:
    shape = Shape(
        shape_type="point",
        points=np.array([[10, 10]], dtype=np.float64),
    )
    # The point marker's hit radius is 4 screen pixels, so probes at 3 and 5
    # screen pixels straddle it at every zoom.
    assert _hit(shape=shape, point=(10, 10 + 3 / scale), scale=scale) is True
    assert _hit(shape=shape, point=(10, 10 + 5 / scale), scale=scale) is False


def test_empty_point_shape_is_not_hit() -> None:
    shape = Shape(shape_type="point")
    assert _hit(shape=shape, point=(0, 0), scale=1.0) is False


def test_mask_shape_hit_reads_the_translated_pixel() -> None:
    mask = np.zeros((5, 5), dtype=np.bool_)
    mask[2, 3] = True
    shape = Shape(
        shape_type="mask",
        points=np.array([[10, 10], [15, 15]], dtype=np.float64),
        mask=mask,
    )
    # The mask origin is the bbox top-left (10, 10), so mask[2, 3] is at (13, 12).
    assert _hit(shape=shape, point=(13, 12), scale=1.0) is True
    # Inside the bbox but where the mask is False.
    assert _hit(shape=shape, point=(11, 11), scale=1.0) is False
    # Outside the mask array bounds is guarded to a miss.
    assert _hit(shape=shape, point=(5, 5), scale=1.0) is False
    assert _hit(shape=shape, point=(100, 100), scale=1.0) is False


def test_polygon_hit_uses_path_containment() -> None:
    shape = _unit_square_polygon()
    assert _hit(shape=shape, point=(5, 5), scale=1.0) is True
    assert _hit(shape=shape, point=(50, 50), scale=1.0) is False


@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize("shape_type", ["polygon", "linestrip"])
def test_vertex_highlight_colors_the_vertex_group(*, shape_type: ShapeType) -> None:
    shape = _polygon(label=None)
    shape.shape_type = shape_type
    image = _render(
        shape=shape,
        show_label=False,
        scale=1.0,
        highlight=VertexHighlight(index=0, mode="move"),
        rotation_highlight=None,
    )

    assert image.pixelColor(50, 50) == QtGui.QColor(255, 255, 255)
    assert image.pixelColor(150, 50) == QtGui.QColor(255, 255, 255)


@pytest.mark.usefixtures("qapp")
def test_rotation_highlight_colors_rotation_group_without_coloring_vertices() -> None:
    shape = _polygon(label=None)
    shape.shape_type = "oriented_rectangle"
    image = _render(
        shape=shape,
        show_label=False,
        scale=1.0,
        rotation_highlight=VertexHighlight(index=1, mode="move"),
        highlight=None,
    )

    assert image.pixelColor(100, 50) == QtGui.QColor(255, 255, 255)
    assert image.pixelColor(150, 100) == QtGui.QColor(255, 255, 255)
    assert image.pixelColor(50, 50) == QtGui.QColor(255, 0, 0)


@pytest.mark.usefixtures("qapp")
def test_flattened_box_fills_its_far_corner_with_no_rotation_handle() -> None:
    shape = Shape(
        label=None,
        shape_type="oriented_rectangle",
        points=np.array([[50, 50], [150, 50], [150, 50], [50, 50]], dtype=np.float64),
    )
    image = _render(
        shape=shape,
        show_label=False,
        scale=1.0,
        highlight=VertexHighlight(index=1, mode="move"),
        rotation_highlight=None,
        background=QtCore.Qt.GlobalColor.black,
    )

    assert image.pixelColor(50, 52) == Palette.from_rgb(rgb=(255, 0, 0)).hvertex_fill


@pytest.mark.parametrize(
    ("shape_type", "points"),
    [
        ("polygon", [[60, 60], [90, 60], [90, 80]]),
        ("rectangle", [[60, 60], [90, 80]]),
        ("circle", [[70, 70], [80, 75]]),
        ("oriented_rectangle", [[60, 60], [64, 60], [64, 62], [60, 62]]),
        ("point", [[70, 70]]),
        ("linestrip", [[60, 60], [90, 80], [60, 90]]),
    ],
)
@pytest.mark.usefixtures("qapp")
def test_intersects_rect_covers_every_painted_pixel(
    *, shape_type: ShapeType, points: list[list[float]]
) -> None:
    shape = _shape(shape_type=shape_type, points=points)
    shape.group_id = 12345
    _assert_intersects_every_painted_pixel(
        shape=shape,
        scale=1.5,
        point_size=8,
        highlight=VertexHighlight(index=0, mode="near"),
        font_pixel_size=None,
    )


@pytest.mark.usefixtures("qapp")
def test_intersects_rect_covers_mask_contour_outside_mask() -> None:
    # The contour runs half a pixel left of and above the mask's origin.
    shape = Shape(
        label=None,
        shape_type="mask",
        points=np.array([[10, 10], [19, 19]], dtype=np.float64),
    )
    shape.mask = np.ones((10, 10), dtype=bool)
    _assert_intersects_every_painted_pixel(
        shape=shape, scale=10, point_size=1, highlight=None, font_pixel_size=None
    )


@pytest.mark.parametrize(
    ("label", "font_pixel_size"),
    [
        # Descenders drop below the baseline, past the small vertex markers.
        ("gjpqy", 40),
        # Stacked marks, often drawn from a fallback font, overhang the
        # primary font's ascent and descent.
        ("\u1019\u103c\u1014\u103a\u1019\u102c", 16),
    ],
)
@pytest.mark.usefixtures("qapp")
def test_intersects_rect_covers_label_glyphs(
    *, label: str, font_pixel_size: int
) -> None:
    shape = _shape(shape_type="point", points=[[60, 100]])
    shape.label = label
    _assert_intersects_every_painted_pixel(
        shape=shape,
        scale=1,
        point_size=1,
        highlight=None,
        font_pixel_size=font_pixel_size,
    )


def _assert_intersects_every_painted_pixel(
    *,
    shape: Shape,
    scale: float,
    point_size: int,
    highlight: VertexHighlight | None,
    font_pixel_size: int | None,
) -> None:
    image = QtGui.QImage(_SIZE, _SIZE, QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtGui.QColor(255, 255, 255))
    painter = QtGui.QPainter(image)
    if font_pixel_size is not None:
        font = painter.font()
        font.setPixelSize(font_pixel_size)
        painter.setFont(font)
    context = ShapeRenderContext(
        scale=scale,
        palette=Palette.from_rgb(rgb=(255, 0, 0)),
        point_size=point_size,
        point_type="round",
        selected=False,
        fill=False,
        highlight=highlight,
        rotation_highlight=None,
        show_label=True,
    )

    def hits(x: float, y: float) -> bool:
        rect = QtCore.QRectF(x, y, 1, 1)
        return intersects_rect(painter=painter, shape=shape, context=context, rect=rect)

    try:
        painter.save()
        render_shape(painter=painter, shape=shape, context=context)
        painter.restore()
        painted = [
            (x, y)
            for y in range(_SIZE)
            for x in range(_SIZE)
            if image.pixelColor(x, y) != QtGui.QColor(255, 255, 255)
        ]
        assert painted
        assert [p for p in painted if not hits(*p)] == []
        assert not hits(_SIZE + 50, _SIZE + 50)
    finally:
        painter.end()


def test_negative_point_carries_a_minus_mark() -> None:
    # Red alone tells a negative point from a positive one only to readers
    # who can see red; the white "−" does not depend on it.
    shape = Shape(
        shape_type="points",
        points=np.array([[100.0, 100.0]]),
        point_labels=np.array([0]),
    )
    image = _render(
        shape=shape,
        show_label=False,
        scale=1.0,
        highlight=None,
        rotation_highlight=None,
    )

    center = image.pixelColor(100, 100)
    assert min(center.red(), center.green(), center.blue()) > 200
    above = image.pixelColor(100, 97)
    assert above.red() > 200 > above.green()


# The next three tests record where a one-pixel mask at image coordinate (5, 5)
# is placed by its fill, its outline and its hit-test, at 10 screen pixels per
# image pixel. Integer image coordinates are pixel centers elsewhere in the
# codebase, so a pixel at 5 should span 4.5 to 5.5 in all three.
_ALIGNMENT_SCALE: Final = 10.0


def _one_pixel_mask() -> Shape:
    return Shape(
        shape_type="mask",
        points=np.array([[5, 5], [5, 5]], dtype=np.float64),
        mask=np.ones((1, 1), dtype=bool),
    )


def _painted_extent(
    *, fill_mask: bool, outline: bool, shape: Shape | None = None
) -> tuple[int, int, int, int]:
    # Bounding box of non-transparent screen pixels as (left, top, right,
    # bottom), right and bottom exclusive.
    image = QtGui.QImage(_SIZE, _SIZE, QtGui.QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QtGui.QPainter(image)
    render_shape(
        painter=painter,
        shape=_one_pixel_mask() if shape is None else shape,
        context=ShapeRenderContext(
            scale=_ALIGNMENT_SCALE,
            palette=Palette.from_rgb(rgb=(255, 0, 0)),
            point_size=8,
            point_type="round",
            selected=False,
            fill=False,
            highlight=None,
            rotation_highlight=None,
            fill_mask=fill_mask,
            outline=outline,
        ),
    )
    painter.end()
    xs: list[int] = []
    ys: list[int] = []
    for y in range(_SIZE):
        for x in range(_SIZE):
            if image.pixelColor(x, y).alpha() > 0:
                xs.append(x)
                ys.append(y)
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1


@pytest.mark.usefixtures("qapp")
def test_mask_alignment_fill_extent() -> None:
    left, top, right, bottom = _painted_extent(fill_mask=True, outline=False)
    # Screen pixels, then image space: the fill spans 5.0 to 6.0, as the
    # image pixel it covers does.
    assert (left, top, right, bottom) == (50, 50, 60, 60)
    assert [v / _ALIGNMENT_SCALE for v in (left, top, right, bottom)] == [
        5.0,
        5.0,
        6.0,
        6.0,
    ]


@pytest.mark.usefixtures("qapp")
def test_mask_alignment_outline_extent() -> None:
    left, top, right, bottom = _painted_extent(fill_mask=False, outline=True)
    # The 2 px pen reaches 1 px beyond the path on every side; trim it to get
    # the path itself.
    assert (left, top, right, bottom) == (49, 49, 61, 61)
    pen_half = 1
    assert [
        (v + sign * pen_half) / _ALIGNMENT_SCALE
        for v, sign in ((left, 1), (top, 1), (right, -1), (bottom, -1))
    ] == [5.0, 5.0, 6.0, 6.0]


@pytest.mark.usefixtures("qapp")
def test_mask_frame_wraps_its_pixels() -> None:
    # Only the top-left of a 2x2 mask is set: the frame still wraps all four
    # pixels, 5.0 to 7.0, whatever the stored corner says.
    mask = np.zeros((2, 2), dtype=bool)
    mask[0, 0] = True
    shape = Shape(
        shape_type="mask", points=np.array([[5.0, 5.0], [5.0, 5.0]]), mask=mask
    )

    extent = _painted_extent(fill_mask=False, outline=True, shape=shape)

    assert extent == (49, 49, 71, 71)


def test_mask_alignment_hit_extent() -> None:
    shape = _one_pixel_mask()
    xs = [
        x
        for x in (4.0 + 0.05 * i for i in range(51))
        if is_hit_by_point(
            shape=shape,
            point=np.array([x, 5.0]),
            scale=_ALIGNMENT_SCALE,
            point_size=8,
            epsilon=0.0,
        )
    ]
    # The hit area matches the fill and the outline: 5.0 up to 6.0.
    assert (round(xs[0], 2), round(xs[-1], 2)) == (5.0, 5.95)


def test_marker_stack_lifts_the_hovered_shape_below_the_selection() -> None:
    chosen, locked, first, lifted, last = (_polygon(label=None) for _ in range(5))
    locked.locked = True

    stack = marker_stack(
        shapes=[chosen, locked, first, lifted, last],
        selected=[chosen, locked],
        lifted=lifted,
    )

    assert stack == [locked, first, last, lifted, chosen]


@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize(
    ("shape_type", "points", "point_size", "point_type", "scale"),
    [
        pytest.param(
            "point", ((20.3, 20.0),), 8, "square", 1.33, id="square_faint_edge"
        ),
        pytest.param("point", ((20.37, 20.81),), 8, "round", 0.9, id="round"),
        pytest.param(
            "oriented_rectangle",
            ((30, 40), (50, 40), (50, 42), (30, 42)),
            0,
            "round",
            0.5,
            id="orientation_arrow_cap",
        ),
    ],
)
def test_marker_coverages_read_each_pixel_the_markers_paint(
    *,
    monkeypatch: pytest.MonkeyPatch,
    shape_type: ShapeType,
    points: tuple[tuple[float, float], ...],
    point_size: int,
    point_type: Literal["square", "round"],
    scale: float,
) -> None:
    monkeypatch.setattr(_shape_render, "_paint_outline_and_fill", lambda **_: None)
    shape = Shape(
        shape_type=shape_type, points=np.array(points, dtype=np.float64), closed=True
    )
    context = ShapeRenderContext(
        scale=scale,
        palette=Palette.from_rgb(rgb=(0, 255, 0)),
        point_size=point_size,
        point_type=point_type,
        selected=False,
        fill=False,
        highlight=None,
        rotation_highlight=None,
    )
    side = 60
    image = QtGui.QImage(side, side, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(image)
    painter.setRenderHints(RENDER_HINTS)
    render_shape(painter=painter, shape=shape, context=context)
    painter.end()

    def composite(x: int, y: int) -> float:
        return 1 - math.prod(
            1 - coverage
            for _, coverage in marker_coverages(
                shape=shape,
                context=context,
                world=QtGui.QTransform(),
                device_pixel=QtCore.QPoint(x, y),
                ratio=1.0,
            )
        )

    mismatches = [
        (x, y, image.pixelColor(x, y).alpha(), coverage)
        for x, y in itertools.product(range(side), repeat=2)
        if round((coverage := composite(x, y)) * 255) != image.pixelColor(x, y).alpha()
    ]
    assert mismatches == []
