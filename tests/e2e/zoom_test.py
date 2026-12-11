from __future__ import annotations

from pathlib import Path
from typing import Final

import numpy as np
import PIL.Image
import pytest
from PySide6 import QtGui
from PySide6 import QtWidgets
from PySide6.QtCore import QPoint
from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._app import _ZoomMode

from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import drag_canvas
from .conftest import image_to_widget_pos
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata

_VIEWPORT_ZOOM: Final[int] = 300


@pytest.fixture()
def _win(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
) -> MainWindow:
    TEST_FILE_NAME: Final[str] = "annotated/2011_000003.json"

    win = main_win(
        file_or_dir=str(data_path / TEST_FILE_NAME),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    return win


def test_zoom_control_exposes_accessible_name(*, _win: MainWindow) -> None:
    interface = QtGui.QAccessible.queryAccessibleInterface(
        _win._canvas_widgets.zoom_widget
    )
    assert interface.text(QtGui.QAccessible.Text.Name) == _win.tr("Zoom")


def _wait_for_fitted_image(*, qtbot: QtBot, win: MainWindow) -> None:
    def check() -> None:
        canvas = win._canvas_widgets.canvas
        viewport = win._canvas_widgets.scroll_area.viewport().size()
        width = canvas.pixmap.width() * canvas.scale
        height = canvas.pixmap.height() * canvas.scale
        assert width <= viewport.width() + 1
        assert height <= viewport.height() + 1
        assert min(abs(width - viewport.width()), abs(height - viewport.height())) < 2

    qtbot.waitUntil(check)


@pytest.mark.parametrize("open_at_startup", [True, False])
def test_open_image_fits_settled_viewport(
    *, main_win: MainWinFactory, qtbot: QtBot, data_path: Path, open_at_startup: bool
) -> None:
    path = str(data_path / "raw/2011_000003.jpg")
    win = main_win(file_or_dir=path if open_at_startup else None, size=None)
    qtbot.waitExposed(win)
    if not open_at_startup:
        win._load_from_file_or_dir(file_or_dir=path)
    assert win._zoom_mode == _ZoomMode.FIT_WINDOW
    _wait_for_fitted_image(qtbot=qtbot, win=win)


@pytest.mark.parametrize("mode", list(_ZoomMode))
def test_resize_preserves_zoom_mode(
    *, main_win: MainWinFactory, qtbot: QtBot, data_path: Path, mode: _ZoomMode
) -> None:
    win = main_win(file_or_dir=str(data_path / "raw/2011_000003.jpg"))
    qtbot.waitExposed(win)
    win._switch_zoom_mode(mode=mode)
    canvas = win._canvas_widgets.canvas
    if mode == _ZoomMode.MANUAL_ZOOM:
        win._set_zoom(value=300, pos=None)
        canvas.pan_view(step=QPointF(17, 23))
    offset = canvas.get_view_offset()
    scroll_area = win._canvas_widgets.scroll_area
    old_size = scroll_area.size()
    win.resize(win.width() + 150, win.height() + 100)
    qtbot.waitUntil(lambda: scroll_area.size() != old_size)
    if mode == _ZoomMode.MANUAL_ZOOM:
        assert canvas.scale == 3
        assert canvas.get_view_offset() == offset
    else:
        _wait_for_fitted_image(qtbot=qtbot, win=win)

    old_size = scroll_area.size()
    win.resizeDocks([win._docks.file_dock], [350], Qt.Orientation.Horizontal)
    qtbot.waitUntil(lambda: scroll_area.size() != old_size)
    assert win._zoom_mode == mode
    if mode == _ZoomMode.MANUAL_ZOOM:
        assert canvas.scale == 3
        assert canvas.get_view_offset() == offset
    else:
        _wait_for_fitted_image(qtbot=qtbot, win=win)


@pytest.mark.parametrize("mode", [_ZoomMode.FIT_WINDOW, _ZoomMode.FIT_SELECTION])
@pytest.mark.parametrize("keep_prev_scale", [True, False])
def test_navigation_recalculates_fit_mode(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    tmp_path: Path,
    mode: _ZoomMode,
    keep_prev_scale: bool,
) -> None:
    for name, width, height in [("landscape", 800, 400), ("portrait", 400, 800)]:
        image = QtGui.QImage(width, height, QtGui.QImage.Format.Format_RGB32)
        image.fill(0)
        assert image.save(str(tmp_path / f"{name}.png"))
    win = main_win(
        file_or_dir=str(tmp_path),
        config_overrides={"keep_prev_scale": keep_prev_scale},
    )
    qtbot.waitExposed(win)
    win._switch_zoom_mode(mode=mode)
    win._open_next_image()
    if keep_prev_scale:
        assert win._zoom_mode == mode
        _wait_for_fitted_image(qtbot=qtbot, win=win)
    win._switch_zoom_mode(mode=mode)
    win.resize(win.width() + 150, win.height() + 100)
    _wait_for_fitted_image(qtbot=qtbot, win=win)
    win._open_prev_image()
    assert win._zoom_mode == mode
    _wait_for_fitted_image(qtbot=qtbot, win=win)


def test_zoom_fit_window(
    *,
    qtbot: QtBot,
    _win: MainWindow,
    pause: bool,
) -> None:
    _win.set_fit_window_mode(True)

    zoom_value = _win._canvas_widgets.zoom_widget.value()
    assert zoom_value != 100
    assert zoom_value > 0
    assert _win._zoom_mode == _ZoomMode.FIT_WINDOW

    close_or_pause(qtbot=qtbot, widget=_win, pause=pause)


def test_huge_image_fits_and_zooms_out_below_one_percent(
    *, main_win: MainWinFactory, qtbot: QtBot, tmp_path: Path
) -> None:
    path = tmp_path / "huge.png"
    PIL.Image.new("L", (200_000, 8)).save(path)
    win = main_win(file_or_dir=str(path))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    zoom_widget = win._canvas_widgets.zoom_widget

    _wait_for_fitted_image(qtbot=qtbot, win=win)
    fit = zoom_widget.value()
    assert fit < 1

    for _ in range(20):
        win._add_zoom(steps=-1, pos=None)
    assert zoom_widget.value() == pytest.approx(fit / 2)

    scroll_area = win._canvas_widgets.scroll_area
    for grow in (300, -300):
        old_size = scroll_area.size()
        win.resize(win.width() + grow, win.height())
        qtbot.waitUntil(lambda old_size=old_size: scroll_area.size() != old_size)
        half_fit = win._fit_window_scale() * 100 / 2
        assert zoom_widget.minimum() == pytest.approx(half_fit)
        before = zoom_widget.value()
        win._add_zoom(steps=-1, pos=None)
        assert zoom_widget.value() <= before


def test_manual_zoom_only_scrolls_the_overflowing_axis(
    *,
    qtbot: QtBot,
    _win: MainWindow,
    pause: bool,
) -> None:
    _win._set_zoom_to_original()
    _win._set_zoom(value=110, pos=None)

    scroll_bars = _win._canvas_widgets.scroll_bars
    qtbot.waitUntil(
        lambda: scroll_bars[Qt.Orientation.Horizontal].maximum() > 0
        and scroll_bars[Qt.Orientation.Vertical].maximum() == 0
    )
    assert scroll_bars[Qt.Orientation.Vertical].maximum() == 0

    close_or_pause(qtbot=qtbot, widget=_win, pause=pause)


def test_zoom_to_original(
    *,
    qtbot: QtBot,
    _win: MainWindow,
    pause: bool,
) -> None:
    _win.set_fit_window_mode(True)
    assert _win._canvas_widgets.zoom_widget.value() != 100

    _win._set_zoom_to_original()

    assert _win._canvas_widgets.zoom_widget.value() == 100
    assert _win._zoom_mode == _ZoomMode.MANUAL_ZOOM

    close_or_pause(qtbot=qtbot, widget=_win, pause=pause)


def test_zoom_step_keeps_fractional_precision(
    *,
    qtbot: QtBot,
    _win: MainWindow,
    pause: bool,
) -> None:
    _win._canvas_widgets.zoom_widget.setValue(105)
    _win._add_zoom(steps=1, pos=None)
    # 105 * 1.1 = 115.5; the old integer widget clamped this up to 116.
    assert _win._canvas_widgets.zoom_widget.value() == pytest.approx(115.5)

    close_or_pause(qtbot=qtbot, widget=_win, pause=pause)


def test_zoom_in_then_out_returns_to_the_start(*, _win: MainWindow) -> None:
    _win._canvas_widgets.zoom_widget.setValue(105)
    _win._add_zoom(steps=1, pos=None)
    _win._add_zoom(steps=-1, pos=None)
    assert _win._canvas_widgets.zoom_widget.value() == pytest.approx(105)


@pytest.mark.parametrize(
    ("delta", "factor"), [(120, 1.1), (-120, 1 / 1.1), (30, 1.1**0.25)]
)
def test_wheel_zoom_scales_with_the_scroll_delta(
    *, _win: MainWindow, delta: int, factor: float
) -> None:
    _win._canvas_widgets.zoom_widget.setValue(100)
    _win._zoom_requested(delta, QPointF())
    assert _win._canvas_widgets.zoom_widget.value() == pytest.approx(100 * factor)


def _set_scroll_bars_to_fraction(
    *,
    qtbot: QtBot,
    win: MainWindow,
    numerator: int,
    denominator: int,
) -> dict[Qt.Orientation, int]:
    scroll_bars = win._canvas_widgets.scroll_bars
    qtbot.waitUntil(lambda: all(bar.maximum() > 0 for bar in scroll_bars.values()))

    values: dict[Qt.Orientation, int] = {}
    for orientation, bar in scroll_bars.items():
        value = bar.maximum() * numerator // denominator
        assert value > 0
        bar.setValue(value)
        values[orientation] = value
    return values


def _wait_for_viewport(
    *,
    qtbot: QtBot,
    win: MainWindow,
    scroll_values: dict[Qt.Orientation, int],
    zoom_value: float,
) -> None:
    scroll_bars = win._canvas_widgets.scroll_bars
    qtbot.waitUntil(
        lambda: win._canvas_widgets.zoom_widget.value() == zoom_value
        and all(
            scroll_bars[orientation].value() == expected
            for orientation, expected in scroll_values.items()
        )
    )
    assert win._canvas_widgets.zoom_widget.value() == zoom_value
    for orientation, expected in scroll_values.items():
        assert scroll_bars[orientation].value() == expected


@pytest.fixture(name="scrolled_win")
def _make_scrolled_win(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
) -> tuple[MainWindow, dict[Qt.Orientation, int]]:
    win = main_win(
        file_or_dir=str(data_path / "raw/2011_000003.jpg"),
        config_overrides={"keep_prev_scale": True},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    win._set_zoom_to_original()
    win._set_zoom(value=_VIEWPORT_ZOOM, pos=None)
    scroll_values = _set_scroll_bars_to_fraction(
        qtbot=qtbot,
        win=win,
        numerator=1,
        denominator=3,
    )
    return win, scroll_values


@pytest.mark.parametrize("keep_prev_scale", [True, False])
def test_navigation_chooses_viewport_by_keep_previous_scale(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
    keep_prev_scale: bool,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "raw"),
        config_overrides={"keep_prev_scale": keep_prev_scale},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    canvas = win._canvas_widgets.canvas
    win._set_zoom_to_original()
    win._set_zoom(value=_VIEWPORT_ZOOM, pos=None)
    scroll_bars = win._canvas_widgets.scroll_bars
    first_scroll_values = _set_scroll_bars_to_fraction(
        qtbot=qtbot,
        win=win,
        numerator=1,
        denominator=3,
    )
    canvas.pan_view(step=QPointF(17, 23))
    first_view_offset = canvas.get_view_offset()

    first_image_path = win._image_path
    assert first_image_path is not None
    win._open_next_image()
    qtbot.waitUntil(lambda: win._image_path != first_image_path)

    if keep_prev_scale:
        _wait_for_viewport(
            qtbot=qtbot,
            win=win,
            scroll_values=first_scroll_values,
            zoom_value=_VIEWPORT_ZOOM,
        )
        assert canvas.get_view_offset() == first_view_offset
    else:
        qtbot.waitUntil(
            lambda: win._zoom_mode == _ZoomMode.FIT_WINDOW
            and all(bar.value() == bar.minimum() for bar in scroll_bars.values())
        )
        assert win._zoom_mode == _ZoomMode.FIT_WINDOW
        assert win._canvas_widgets.zoom_widget.value() != 300
        for bar in scroll_bars.values():
            assert bar.value() == bar.minimum()
        assert canvas.get_view_offset().isNull()

    win._set_zoom_to_original()
    win._set_zoom(value=350, pos=None)
    second_scroll_values = _set_scroll_bars_to_fraction(
        qtbot=qtbot,
        win=win,
        numerator=2,
        denominator=3,
    )
    canvas.pan_view(step=QPointF(-31, -19))
    second_view_offset = canvas.get_view_offset()
    assert second_scroll_values != first_scroll_values
    assert second_view_offset != first_view_offset

    win._open_prev_image()
    qtbot.waitUntil(lambda: win._image_path == first_image_path)
    expected_zoom = 350 if keep_prev_scale else _VIEWPORT_ZOOM
    expected_scroll_values = (
        second_scroll_values if keep_prev_scale else first_scroll_values
    )
    expected_view_offset = second_view_offset if keep_prev_scale else first_view_offset
    _wait_for_viewport(
        qtbot=qtbot,
        win=win,
        scroll_values=expected_scroll_values,
        zoom_value=expected_zoom,
    )
    assert win._zoom_mode == _ZoomMode.MANUAL_ZOOM
    assert canvas.get_view_offset() == expected_view_offset

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_navigation_restores_view_offset_with_retained_brightness(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "raw"),
        config_overrides={
            "keep_prev_scale": True,
            "keep_prev_brightness_contrast": True,
        },
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    canvas = win._canvas_widgets.canvas
    canvas.pan_view(step=QPointF(17, 23))
    expected_view_offset = canvas.get_view_offset()
    first_image_path = win._image_path
    assert first_image_path is not None
    win._brightness_contrast_values[first_image_path] = (150, 100)

    win._open_next_image()
    qtbot.waitUntil(lambda: win._image_path != first_image_path)

    assert canvas.get_view_offset() == expected_view_offset

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize("mode", [_ZoomMode.FIT_WINDOW])
@pytest.mark.parametrize("keep_prev_scale", [True, False])
def test_navigation_restores_fitted_view_position(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    tmp_path: Path,
    mode: _ZoomMode,
    keep_prev_scale: bool,
) -> None:
    image = QtGui.QImage(400, 800, QtGui.QImage.Format.Format_RGB32)
    image.fill(0)
    for name in ["a.png", "b.png"]:
        assert image.save(str(tmp_path / name))
    win = main_win(
        file_or_dir=str(tmp_path),
        config_overrides={"keep_prev_scale": keep_prev_scale},
    )
    qtbot.waitExposed(win)
    win._switch_zoom_mode(mode=mode)
    canvas = win._canvas_widgets.canvas
    vertical_bar = win._canvas_widgets.scroll_bars[Qt.Orientation.Vertical]
    canvas.pan_view(step=QPointF(17, 23))
    expected_scroll = vertical_bar.value()
    expected_offset = canvas.get_view_offset()

    win._open_next_image()
    if keep_prev_scale:
        assert vertical_bar.value() == expected_scroll
        assert canvas.get_view_offset() == expected_offset
    win._open_prev_image()
    assert win._zoom_mode == mode
    assert vertical_bar.value() == expected_scroll
    assert canvas.get_view_offset() == expected_offset


def test_navigation_restores_viewport_after_layout_settles(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    tmp_path: Path,
    pause: bool,
) -> None:
    for name, size in [("a.png", (1000, 1500)), ("b.png", (1200, 800))]:
        image = QtGui.QImage(*size, QtGui.QImage.Format.Format_RGB32)
        image.fill(0)
        assert image.save(str(tmp_path / name))
    win = main_win(
        file_or_dir=str(tmp_path),
        config_overrides={"keep_prev_scale": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    win._set_zoom_to_original()
    v_bar = win._canvas_widgets.scroll_bars[Qt.Orientation.Vertical]
    qtbot.waitUntil(lambda: v_bar.maximum() > 0)
    v_bar.setValue(v_bar.maximum() * 2 // 3)
    with qtbot.waitSignal(v_bar.rangeChanged):
        win._add_zoom(steps=-1, pos=None)

    first_image_path = win._image_path
    assert first_image_path is not None
    expected_scroll_values = {
        orientation: bar.value()
        for orientation, bar in win._canvas_widgets.scroll_bars.items()
    }
    expected_view_offset = win._canvas_widgets.canvas.get_view_offset()

    win._open_next_image()
    qtbot.waitUntil(lambda: win._image_path != first_image_path)
    win._open_prev_image()
    qtbot.waitUntil(lambda: win._image_path == first_image_path)
    qtbot.waitUntil(
        lambda: win._canvas_widgets.canvas.size()
        == win._canvas_widgets.canvas.sizeHint()
        and all(
            win._canvas_widgets.scroll_bars[orientation].value() == expected
            for orientation, expected in expected_scroll_values.items()
        )
        and win._canvas_widgets.canvas.get_view_offset() == expected_view_offset
    )

    for orientation, expected in expected_scroll_values.items():
        assert win._canvas_widgets.scroll_bars[orientation].value() == expected
    assert win._canvas_widgets.canvas.get_view_offset() == expected_view_offset

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_open_file_keeps_previous_viewport(
    *,
    scrolled_win: tuple[MainWindow, dict[Qt.Orientation, int]],
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
) -> None:
    win, expected_scroll_values = scrolled_win
    next_image_path = str(data_path / "raw/2011_000006.jpg")

    win._load_from_file_or_dir(file_or_dir=next_image_path)
    qtbot.waitUntil(lambda: win._image_path == next_image_path)
    _wait_for_viewport(
        qtbot=qtbot,
        win=win,
        scroll_values=expected_scroll_values,
        zoom_value=_VIEWPORT_ZOOM,
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_file_search_keeps_previous_viewport(
    *,
    scrolled_win: tuple[MainWindow, dict[Qt.Orientation, int]],
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
) -> None:
    win, expected_scroll_values = scrolled_win
    next_image_path = str(data_path / "raw/2011_000006.jpg")

    win._docks.file_search.setText("2011_000006")
    win._open_next_image()
    qtbot.waitUntil(lambda: win._image_path == next_image_path)
    _wait_for_viewport(
        qtbot=qtbot,
        win=win,
        scroll_values=expected_scroll_values,
        zoom_value=_VIEWPORT_ZOOM,
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize("next_image_name", ["2011_000003.jpg", "2011_000006.jpg"])
def test_close_and_open_restores_viewport(
    *,
    scrolled_win: tuple[MainWindow, dict[Qt.Orientation, int]],
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
    next_image_name: str,
) -> None:
    win, expected_scroll_values = scrolled_win
    next_image_path = str(data_path / "raw" / next_image_name)

    win.close_file()
    win._load_from_file_or_dir(file_or_dir=next_image_path)
    qtbot.waitUntil(lambda: win._image_path == next_image_path)
    _wait_for_viewport(
        qtbot=qtbot,
        win=win,
        scroll_values=expected_scroll_values,
        zoom_value=_VIEWPORT_ZOOM,
    )

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def _make_wheel_event(
    *,
    pos: QPointF,
    angle_delta: QPoint,
    modifiers: Qt.KeyboardModifier,
    phase: Qt.ScrollPhase,
) -> QtGui.QWheelEvent:
    # PySide6's QWheelEvent constructor takes positional args;
    # the 8-arg form matches the modern Qt6 signature.
    return QtGui.QWheelEvent(
        pos,
        pos,
        QPoint(0, 0),
        angle_delta,
        Qt.MouseButton.NoButton,
        modifiers,
        phase,
        False,  # noqa: FBT003 -- QWheelEvent takes inverted positionally
    )


@pytest.mark.parametrize(
    ("modifiers", "angle_delta", "signal_attr", "expected_orientation"),
    [
        pytest.param(
            Qt.KeyboardModifier.ControlModifier,
            QPoint(0, 120),
            "zoom_request",
            None,
            id="ctrl_zoom",
        ),
        pytest.param(
            Qt.KeyboardModifier.NoModifier,
            QPoint(0, 120),
            "scroll_request",
            Qt.Orientation.Vertical,
            id="plain_scroll",
        ),
        pytest.param(
            Qt.KeyboardModifier.ShiftModifier,
            QPoint(0, 120),
            "scroll_request",
            Qt.Orientation.Horizontal,
            id="shift_horizontal_scroll",
        ),
    ],
)
def test_canvas_wheel_event_dispatches_signal(
    *,
    qtbot: QtBot,
    _win: MainWindow,
    pause: bool,
    modifiers: Qt.KeyboardModifier,
    angle_delta: QPoint,
    signal_attr: str,
    expected_orientation: Qt.Orientation | None,
) -> None:
    canvas = _win._canvas_widgets.canvas
    captured: list[tuple[object, ...]] = []
    signal = getattr(canvas, signal_attr)
    signal.connect(lambda *args: captured.append(args))

    canvas.wheelEvent(
        _make_wheel_event(
            pos=QPointF(canvas.width() / 2, canvas.height() / 2),
            angle_delta=angle_delta,
            modifiers=modifiers,
            phase=Qt.ScrollPhase.NoScrollPhase,
        )
    )

    assert captured, f"{signal_attr} was not emitted"
    if expected_orientation is not None:
        # The plain-scroll branch emits an empty horizontal step (delta.x() == 0)
        # before the real vertical one, so filter to non-zero deltas. There must
        # be exactly one non-zero emission, on the expected axis, carrying the
        # full angle_delta.y(). Anything looser would silently pass if the
        # canvas dropped the real emission and only kept the zero step.
        non_zero = [args for args in captured if args[0] != 0]
        assert len(non_zero) == 1, (
            f"{signal_attr} expected exactly one non-zero emission, got {non_zero!r}"
        )
        assert non_zero[0] == (angle_delta.y(), expected_orientation)

    close_or_pause(qtbot=qtbot, widget=_win, pause=pause)


@pytest.mark.parametrize(
    ("angle_delta", "phase"),
    [
        pytest.param(QPoint(), Qt.ScrollPhase.ScrollBegin, id="scroll_begin"),
        pytest.param(
            QPoint(120, 0),
            Qt.ScrollPhase.NoScrollPhase,
            id="horizontal_only",
        ),
    ],
)
def test_canvas_wheel_event_ignores_non_vertical_zoom(
    *,
    qtbot: QtBot,
    _win: MainWindow,
    pause: bool,
    angle_delta: QPoint,
    phase: Qt.ScrollPhase,
) -> None:
    canvas = _win._canvas_widgets.canvas

    with qtbot.assertNotEmitted(canvas.zoom_request):
        canvas.wheelEvent(
            _make_wheel_event(
                pos=QPointF(canvas.width() / 2, canvas.height() / 2),
                angle_delta=angle_delta,
                modifiers=Qt.KeyboardModifier.ControlModifier,
                phase=phase,
            )
        )

    close_or_pause(qtbot=qtbot, widget=_win, pause=pause)


@pytest.mark.parametrize(
    ("angle_delta", "repetitions"),
    [
        pytest.param(120, 1, id="zoom_in"),
        pytest.param(-120, 12, id="repeated_zoom_out"),
    ],
)
def test_ctrl_wheel_keeps_image_point_under_cursor(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
    angle_delta: int,
    repetitions: int,
) -> None:
    win = main_win(file_or_dir=str(data_path / "raw/2011_000003.jpg"))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    viewport = canvas._scroll_viewport()
    assert viewport is not None

    image_pos = QPointF(canvas.pixmap.width() * 0.8, canvas.pixmap.height() / 2)
    cursor = QPointF(
        canvas.mapTo(viewport, image_to_widget_pos(canvas=canvas, image_pos=image_pos))
    ) + QPointF(0.25, 0.75)

    def _get_image_point_under_cursor() -> QPointF:
        return canvas.transform_widget_point_to_image(
            point=canvas.mapFrom(viewport, cursor)
        )

    before = _get_image_point_under_cursor()
    for _ in range(repetitions):
        old_scale = canvas.scale
        QtWidgets.QApplication.sendEvent(
            canvas,
            _make_wheel_event(
                pos=canvas.mapFrom(viewport, cursor),
                angle_delta=QPoint(0, angle_delta),
                modifiers=Qt.KeyboardModifier.ControlModifier,
                phase=Qt.ScrollPhase.NoScrollPhase,
            ),
        )
        qtbot.waitUntil(
            lambda: canvas.scale != old_scale and canvas.size() == canvas.sizeHint()
        )

        after = _get_image_point_under_cursor()
        assert after.x() == pytest.approx(before.x(), abs=0.01)
        assert after.y() == pytest.approx(before.y(), abs=0.01)

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize("mode", [_ZoomMode.MANUAL_ZOOM, _ZoomMode.FIT_WINDOW])
def test_percentage_entry_preserves_mode_and_updates_canvas(
    *,
    qtbot: QtBot,
    _win: MainWindow,
    mode: _ZoomMode,
) -> None:
    _win._switch_zoom_mode(mode=mode)
    widget = _win._canvas_widgets.zoom_widget
    widget.setFocus()
    widget.selectAll()
    scales: list[float] = []
    widget.valueChanged.connect(
        lambda: scales.append(_win._canvas_widgets.canvas.scale)
    )

    qtbot.keyClicks(widget, "125.5")
    assert scales == []
    qtbot.keyClick(widget, Qt.Key.Key_Return)
    assert scales == pytest.approx([1.255])
    assert _win._zoom_mode == mode


def _to_viewport(*, win: MainWindow, image_pos: QPointF) -> QPointF:
    canvas = win._canvas_widgets.canvas
    viewport = win._canvas_widgets.scroll_area.viewport()
    return QPointF(
        canvas.mapTo(viewport, canvas.transform_image_point_to_widget(point=image_pos))
    )


def _check_fits_selection(*, win: MainWindow) -> None:
    bounds = win._canvas_widgets.canvas.get_selected_shapes_bounds()
    assert bounds is not None
    viewport = win._canvas_widgets.scroll_area.viewport().rect()
    top_left = _to_viewport(win=win, image_pos=bounds.topLeft())
    bottom_right = _to_viewport(win=win, image_pos=bounds.bottomRight())
    center = _to_viewport(win=win, image_pos=bounds.center())
    assert abs(center.x() - viewport.center().x()) < 2
    assert abs(center.y() - viewport.center().y()) < 2
    assert top_left.x() > 0 and top_left.y() > 0
    assert bottom_right.x() < viewport.width()
    assert bottom_right.y() < viewport.height()
    # Padded, but the selection still fills most of one viewport axis.
    assert (
        max(
            (bottom_right.x() - top_left.x()) / viewport.width(),
            (bottom_right.y() - top_left.y()) / viewport.height(),
        )
        > 0.5
    )


def _wait_for_fit_selection(*, qtbot: QtBot, win: MainWindow) -> None:
    # Scrollbars settle after a layout pass, which shrinks the viewport.
    qtbot.waitUntil(lambda: _check_fits_selection(win=win))


def test_fit_selection_follows_selection(*, qtbot: QtBot, _win: MainWindow) -> None:
    canvas = _win._canvas_widgets.canvas
    fit_window_scale = canvas.scale
    _win.set_fit_selection_mode(True)
    assert _win._actions.fit_selection.isChecked()
    assert not _win._actions.fit_window.isChecked()
    # Nothing is selected yet, so the whole image stays in view.
    assert canvas.scale == fit_window_scale

    for shape in canvas.shapes:
        canvas.select_shapes(shapes=[shape])
        assert canvas.scale > fit_window_scale
        _wait_for_fit_selection(qtbot=qtbot, win=_win)

    canvas.select_shapes(shapes=canvas.shapes[:2])
    _wait_for_fit_selection(qtbot=qtbot, win=_win)


def test_fit_selection_follows_label_list_arrow_keys(
    *, qtbot: QtBot, _win: MainWindow
) -> None:
    canvas = _win._canvas_widgets.canvas
    label_list = _win._docks.label_list
    _win.set_fit_selection_mode(True)
    canvas.select_shapes(shapes=[canvas.shapes[0]])
    label_list.setFocus()

    qtbot.keyClick(label_list, Qt.Key.Key_Down)

    assert canvas.selected_shapes == [canvas.shapes[1]]
    _wait_for_fit_selection(qtbot=qtbot, win=_win)


def test_fit_selection_centers_shape_at_image_edge(
    *, qtbot: QtBot, _win: MainWindow
) -> None:
    canvas = _win._canvas_widgets.canvas
    shape = canvas.shapes[0]
    shape.points = np.array([[0, 0], [120, 0], [120, 90], [0, 90]], dtype=float)
    _win.set_fit_selection_mode(True)

    canvas.select_shapes(shapes=[shape])

    _wait_for_fit_selection(qtbot=qtbot, win=_win)
    # Scrolling alone cannot center a corner shape.
    assert not canvas.get_view_offset().isNull()


def test_fit_selection_keeps_view_when_selection_clears(*, _win: MainWindow) -> None:
    canvas = _win._canvas_widgets.canvas
    _win.set_fit_selection_mode(True)
    canvas.select_shapes(shapes=[canvas.shapes[0]])
    scale = canvas.scale
    offset = canvas.get_view_offset()
    scroll_values = [bar.value() for bar in _win._canvas_widgets.scroll_bars.values()]

    canvas.deselect_shape()

    assert canvas.scale == scale
    assert canvas.get_view_offset() == offset
    assert [
        bar.value() for bar in _win._canvas_widgets.scroll_bars.values()
    ] == scroll_values


def test_fit_selection_fits_clicked_shape_on_release(
    *, qtbot: QtBot, _win: MainWindow
) -> None:
    _win.set_fit_selection_mode(True)

    select_shape(qtbot=qtbot, canvas=_win._canvas_widgets.canvas, shape_index=1)

    _wait_for_fit_selection(qtbot=qtbot, win=_win)


def test_fit_selection_waits_for_double_click_on_small_shape(
    *, qtbot: QtBot, _win: MainWindow
) -> None:
    canvas = _win._canvas_widgets.canvas
    shape = canvas.shapes[0]
    shape.points = np.array([[2, 2], [62, 2], [62, 47], [2, 47]], dtype=float)
    canvas.shape_double_clicked.disconnect(_win._edit_label)
    double_clicks: list[None] = []
    canvas.shape_double_clicked.connect(lambda: double_clicks.append(None))
    _win.set_fit_selection_mode(True)
    pos = image_to_widget_pos(canvas=canvas, image_pos=QPointF(32, 24))
    qtbot.mouseMove(canvas, pos=pos)

    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.wait(30)
    qtbot.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
    # QTest sends no release after the double-click event; a real one does.
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=pos)

    assert double_clicks == [None]
    assert canvas.selected_shapes == [shape]
    _wait_for_fit_selection(qtbot=qtbot, win=_win)


def test_fit_selection_double_click_in_multi_selection_edits_clicked_shape(
    *, qtbot: QtBot, _win: MainWindow
) -> None:
    canvas = _win._canvas_widgets.canvas
    first, second = canvas.shapes[0], canvas.shapes[1]
    _win.set_fit_selection_mode(True)
    canvas.select_shapes(shapes=[first, second])
    _wait_for_fit_selection(qtbot=qtbot, win=_win)
    canvas.shape_double_clicked.disconnect(_win._edit_label)
    edited: list[list] = []
    canvas.shape_double_clicked.connect(
        lambda: edited.append(list(canvas.selected_shapes))
    )
    pos = image_to_widget_pos(
        canvas=canvas, image_pos=QPointF(*first.points.mean(axis=0))
    )
    qtbot.mouseMove(canvas, pos=pos)

    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.wait(30)
    qtbot.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
    # QTest sends no release after the double-click event; a real one does.
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=pos)

    assert edited == [[first]]
    _wait_for_fit_selection(qtbot=qtbot, win=_win)


def test_fit_selection_keeps_view_while_dragging_new_selection(
    *, qtbot: QtBot, _win: MainWindow
) -> None:
    canvas = _win._canvas_widgets.canvas
    _win.set_fit_selection_mode(True)
    scale = canvas.scale
    shape = canvas.shapes[1]
    points_before = shape.points.copy()
    start = image_to_widget_pos(
        canvas=canvas, image_pos=QPointF(*shape.points.mean(axis=0))
    )

    drag_canvas(
        qtbot=qtbot,
        canvas=canvas,
        button=Qt.MouseButton.LeftButton,
        start=start,
        end=start + QPoint(20, 10),
    )
    qtbot.waitUntil(lambda: not _win._is_canvas_pointer_active)

    assert canvas.selected_shapes == [shape]
    assert not np.array_equal(shape.points, points_before)
    assert canvas.scale == scale


def test_manual_zoom_leaves_fit_selection(*, _win: MainWindow) -> None:
    canvas = _win._canvas_widgets.canvas
    _win.set_fit_selection_mode(True)
    canvas.select_shapes(shapes=[canvas.shapes[0]])

    _win._add_zoom(steps=1, pos=None)
    scale = canvas.scale
    canvas.select_shapes(shapes=[canvas.shapes[1]])

    assert _win._zoom_mode == _ZoomMode.MANUAL_ZOOM
    assert not _win._actions.fit_selection.isChecked()
    assert canvas.scale == scale


@pytest.mark.parametrize("keep_prev_scale", [True, False])
def test_fit_selection_shows_whole_image_after_navigation(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    keep_prev_scale: bool,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated"),
        config_overrides={"keep_prev_scale": keep_prev_scale},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    win.set_fit_selection_mode(True)
    canvas.select_shapes(shapes=[canvas.shapes[0]])
    _wait_for_fit_selection(qtbot=qtbot, win=win)

    win._open_next_image()
    # Keep Previous Zoom decides the mode on an unvisited image, as for Fit
    # to Width.
    assert win._zoom_mode == (
        _ZoomMode.FIT_SELECTION if keep_prev_scale else _ZoomMode.FIT_WINDOW
    )
    _wait_for_fitted_image(qtbot=qtbot, win=win)
    assert canvas.get_view_offset().isNull()
    win.set_fit_selection_mode(True)
    canvas.select_shapes(shapes=[canvas.shapes[0]])
    _wait_for_fit_selection(qtbot=qtbot, win=win)

    win._open_prev_image()
    assert win._zoom_mode == _ZoomMode.FIT_SELECTION
    _wait_for_fitted_image(qtbot=qtbot, win=win)
    assert canvas.get_view_offset().isNull()


def test_zoom_control_names_mode_and_shows_fit_buttons(*, _win: MainWindow) -> None:
    caption = _win._zoom_mode_label
    fit_buttons = {
        button.defaultAction(): button
        for button in _win._actions.zoom_widget_action.defaultWidget().findChildren(
            QtWidgets.QToolButton
        )
    }
    window_button = fit_buttons[_win._actions.fit_window]
    selection_button = fit_buttons[_win._actions.fit_selection]
    assert caption.text() == "Fit to Window"
    assert window_button.isChecked() and not selection_button.isChecked()

    selection_button.click()
    assert _win._zoom_mode == _ZoomMode.FIT_SELECTION
    assert caption.text() == "Fit to Selection"
    assert selection_button.isChecked() and not window_button.isChecked()

    _win._add_zoom(steps=1, pos=None)
    assert caption.text() == "Zoom"
    assert not window_button.isChecked() and not selection_button.isChecked()


def test_deep_zoom_up_to_6400_percent(*, _win: MainWindow) -> None:
    _win._set_zoom_to_original()
    _win._set_zoom(value=6400, pos=None)
    assert _win._canvas_widgets.zoom_widget.value() == 6400
    assert _win._canvas_widgets.canvas.scale == pytest.approx(64.0)


def test_crisp_pixels_and_pixel_grid_at_deep_zoom(
    *, main_win: MainWinFactory, qtbot: QtBot, tmp_path: Path
) -> None:
    # 2x1 checkerboard: left pixel black, right pixel white.
    img = QtGui.QImage(2, 1, QtGui.QImage.Format.Format_RGB32)
    img.setPixelColor(0, 0, QtGui.QColor(0, 0, 0))
    img.setPixelColor(1, 0, QtGui.QColor(255, 255, 255))
    path = tmp_path / "checker.png"
    assert img.save(str(path))

    win = main_win(file_or_dir=str(path))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas

    # At 400% (below 800% grid threshold): pixels are crisp (nearest-neighbor), no grid.
    win._set_zoom_to_original()
    win._set_zoom(value=400, pos=None)
    qtbot.waitUntil(lambda: canvas.scale == pytest.approx(4.0))
    rendered = canvas.grab().toImage()
    # Pixel (0, 0) center and right edge inside pixel 0 should stay pure black.
    p0 = canvas.transform_image_point_to_widget(point=QPointF(0.75, 0.5))
    p1 = canvas.transform_image_point_to_widget(point=QPointF(1.25, 0.5))
    assert rendered.pixelColor(int(p0.x()), int(p0.y())).red() == 0
    assert rendered.pixelColor(int(p1.x()), int(p1.y())).red() == 255

    # At 1600% (>= 800%): pixel grid line is drawn on the x=1 boundary.
    win._set_zoom(value=1600, pos=None)
    qtbot.waitUntil(lambda: canvas.scale == pytest.approx(16.0))
    rendered_grid = canvas.grab().toImage()
    boundary = canvas.transform_image_point_to_widget(point=QPointF(1.0, 0.5))
    # Blended gray grid line over white pixel edge is neither pure black nor pure white.
    boundary_r = rendered_grid.pixelColor(int(boundary.x()), int(boundary.y())).red()
    assert 0 < boundary_r < 255


def test_snap_to_pixel_automatic_above_threshold_and_toggleable(
    *, _win: MainWindow
) -> None:
    canvas = _win._canvas_widgets.canvas
    assert _win._actions.snap_to_pixel.isChecked()

    # Below 800% threshold: fractional point is preserved.
    _win._set_zoom_to_original()
    _win._set_zoom(value=400, pos=None)
    raw = QPointF(10.3, 20.7)
    assert canvas._snap_point_to_pixel(pos=raw) == raw

    # At 800% and above: automatically snaps to nearest integer pixel boundary.
    _win._set_zoom(value=800, pos=None)
    assert canvas._snap_point_to_pixel(pos=raw) == QPointF(10.0, 21.0)

    # Toggling Snap to Pixel off disables snapping even at deep zoom.
    _win._actions.snap_to_pixel.trigger()
    assert not _win._actions.snap_to_pixel.isChecked()
    assert canvas._snap_point_to_pixel(pos=raw) == raw
