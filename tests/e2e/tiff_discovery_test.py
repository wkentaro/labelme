from __future__ import annotations

from pathlib import Path

import PIL.Image
import pytest
from PySide6 import QtCore
from PySide6 import QtGui
from PySide6 import QtWidgets
from pytestqt.qtbot import QtBot

from .conftest import MainWinFactory
from .conftest import open_document
from .conftest import show_window_and_wait_for_imagedata
from .drag_and_drop_test import _drag_enter_accepted
from .drag_and_drop_test import _make_drop_mime
from .drag_and_drop_test import _send_drop


@pytest.mark.parametrize("suffix", [".tif", ".tiff"])
@pytest.mark.parametrize("entry", ["folder", "dialog", "drop"])
def test_discover_tiff_without_qt_plugin(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    suffix: str,
    entry: str,
) -> None:
    """Discover and open TIFFs through each file-picker path without a Qt codec."""
    image_path = tmp_path / f"image{suffix.upper()}"
    PIL.Image.new("RGBA", (32, 24), (34, 123, 210, 255)).save(image_path, format="TIFF")
    monkeypatch.setattr(
        QtGui.QImageReader,
        "supportedImageFormats",
        lambda: [QtCore.QByteArray(b"png")],
    )

    if entry == "folder":
        win = main_win(file_or_dir=tmp_path)
    else:
        win = main_win()
        win.show()
        qtbot.waitUntil(win.isVisible)
        if entry == "dialog":

            def select_file(
                _parent: QtWidgets.QWidget,
                _caption: str,
                _directory: str,
                filters: str,
                /,
            ) -> tuple[str, str]:
                """Select the TIFF only if the dialog advertises both suffixes."""
                assert "*.tif" in filters
                assert "*.tiff" in filters
                assert "*.png" in filters
                assert "*.json" in filters
                return str(image_path), ""

            monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", select_file)
            win._open_file_with_dialog()
        else:
            mime = _make_drop_mime(paths=[image_path])
            assert _drag_enter_accepted(win=win, mime=mime)
            _send_drop(win=win, mime=mime)

    assert win.image_list == [str(image_path)]
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    assert open_document(win).image_path == str(image_path)
    assert win._image.size() == QtCore.QSize(32, 24)
    assert win._image.pixelColor(0, 0) == QtGui.QColor(34, 123, 210)
