from __future__ import annotations

import functools
from collections.abc import Iterator
from typing import Final
from typing import NamedTuple
from typing import cast
from typing import override

from PySide6 import QtCore
from PySide6 import QtGui
from PySide6 import QtWidgets
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QStyle

from .. import _utils
from .._core._shape import Shape
from .._core._shape import ShapeId

LABEL_COLOR_ROLE: Final = Qt.ItemDataRole.UserRole.value + 1
_LOCKED_ROLE: Final = Qt.ItemDataRole.UserRole.value + 2


def format_shape_label(*, shape: Shape) -> str:
    assert shape.label is not None
    text = shape.label
    if shape.group_id is not None:
        text += f" ({shape.group_id})"
    enabled_flags = [key for key, value in shape.flags.items() if value]
    if enabled_flags:
        text += f" [{', '.join(enabled_flags)}]"
    return text


_INVALID_MODEL_INDEX: Final = QtCore.QModelIndex()


@functools.cache
def _lock_icon() -> QtGui.QIcon:
    # Shared by every locked row, so the SVG is read and rasterized once.
    return _utils.new_icon(name="phosphor/lock.svg")


def _is_locked_row(*, index: QtCore.QModelIndex | QtCore.QPersistentModelIndex) -> bool:
    # The delegate also serves the unique label list, whose rows hold no Shape.
    return index.data(_LOCKED_ROLE) is True


class ColorSwatchDelegate(QtWidgets.QStyledItemDelegate):
    _PAD: Final = "\u2003"
    # The lock's slot; the thin space keeps the icon off the name.
    _LOCK_PAD: Final = "\u2003\u2009"

    @override
    def sizeHint(
        self,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex | QtCore.QPersistentModelIndex,
        /,
    ) -> QtCore.QSize:
        size = super().sizeHint(option, index)
        if isinstance(index.data(LABEL_COLOR_ROLE), QtGui.QColor):
            size.setWidth(
                size.width() + option.fontMetrics.horizontalAdvance(self._PAD)
            )
        if _is_locked_row(index=index):
            size.setWidth(
                size.width() + option.fontMetrics.horizontalAdvance(self._LOCK_PAD)
            )
        return size

    @override
    def paint(
        self,
        painter: QtGui.QPainter,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex | QtCore.QPersistentModelIndex,
        /,
    ) -> None:
        color = index.data(LABEL_COLOR_ROLE)
        if not isinstance(color, QtGui.QColor):
            super().paint(painter, option, index)
            return

        opt = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        locked = _is_locked_row(index=index)
        widget_style = (
            opt.widget.style() if opt.widget else QtWidgets.QApplication.style()
        )
        text_rect = widget_style.subElementRect(
            QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget
        )
        check_rect = widget_style.subElementRect(
            QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, opt.widget
        )
        center_y = (
            QtCore.QRectF(check_rect if check_rect.isValid() else text_rect)
            .center()
            .y()
        )
        text_margin = (
            widget_style.pixelMetric(
                QStyle.PixelMetric.PM_FocusFrameHMargin, None, opt.widget
            )
            + 1
        )
        # The swatch leads the text, so the colors form one column the eye can
        # scan. Em spaces reserve slots inside the text, after the checkbox,
        # for the swatch and then the lock, so the lock never shifts the
        # swatch. Both are painted here rather than drawn as glyphs or as a
        # decoration, which would also make the style pad the row taller.
        pad = self._PAD + (self._LOCK_PAD if locked else "")
        slot = opt.fontMetrics.horizontalAdvance(self._PAD)
        available_width = max(
            0,
            text_rect.width()
            - 2 * text_margin
            - opt.fontMetrics.horizontalAdvance(pad),
        )
        opt.text = pad + opt.fontMetrics.elidedText(
            opt.text, opt.textElideMode, available_width
        )
        widget_style.drawControl(
            QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget
        )

        # The ring keeps dark label colors visible against a dark background.
        diameter = opt.fontMetrics.ascent() * 0.6
        center = QtCore.QPointF(
            text_rect.left() + text_margin + diameter / 2,
            center_y,
        )
        ring = QtGui.QColor(opt.palette.color(QtGui.QPalette.ColorRole.Text))
        ring.setAlphaF(0.35)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setPen(QtGui.QPen(ring, 1))
        painter.setBrush(color)
        painter.drawEllipse(center, diameter / 2, diameter / 2)
        painter.restore()

        if not locked:
            return
        side = opt.fontMetrics.ascent()
        row_top = opt.rect.top()
        _lock_icon().paint(
            painter,
            QtCore.QRect(
                text_rect.left() + text_margin + slot,
                row_top + round(center_y - row_top - side / 2),
                side,
                side,
            ),
            mode=QtGui.QIcon.Mode.Selected
            if opt.state & QStyle.StateFlag.State_Selected
            else QtGui.QIcon.Mode.Normal,
        )


class LabelListWidgetItem(QtGui.QStandardItem):
    def __init__(
        self,
        *,
        text: str | None = None,
        shape: Shape | None = None,
        visible: bool = True,
    ) -> None:
        super().__init__()
        self.setText(text or "")
        if shape is not None:
            self.setData(shape.id, Qt.ItemDataRole.UserRole)
            self.setData(shape.locked, _LOCKED_ROLE)

        self.setCheckable(True)
        self.setCheckState(
            Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked
        )
        self.setEditable(False)
        # Shapes can only be reordered, so show insertion lines, not row targets.
        self.setDropEnabled(False)

    def clone(self) -> LabelListWidgetItem:
        item = LabelListWidgetItem(text=self.text())
        for role in (
            Qt.ItemDataRole.UserRole,
            Qt.ItemDataRole.CheckStateRole,
            LABEL_COLOR_ROLE,
            _LOCKED_ROLE,
        ):
            item.setData(self.data(role), role)
        return item

    def set_label(self, *, text: str, color: tuple[int, int, int]) -> None:
        self.setText(text)
        # The row elides long labels; hovering shows the whole name. Escape it,
        # or Qt renders a label like "<b>cat</b>" as markup.
        self.setToolTip(
            QtGui.Qt.convertFromPlainText(text, Qt.WhiteSpaceMode.WhiteSpacePre)
        )
        self.setData(QtGui.QColor(*color), LABEL_COLOR_ROLE)

    def shape_id(self) -> ShapeId | None:
        return self.data(Qt.ItemDataRole.UserRole)

    def __hash__(self) -> int:
        return id(self)

    def __repr__(self) -> str:
        return f'{self.__class__.__name__}("{self.text()}")'


class _ItemModel(QtGui.QStandardItemModel):
    item_dropped = QtCore.Signal()

    @override
    def removeRows(
        self,
        row: int,
        count: int,
        /,
        parent: QtCore.QModelIndex
        | QtCore.QPersistentModelIndex = _INVALID_MODEL_INDEX,
    ) -> bool:
        ret = super().removeRows(row, count, parent)
        self.item_dropped.emit()
        return ret


class _ItemSnapshot(NamedTuple):
    # A persistent index, not the item itself: the model owns the item and
    # deletes it on row removal, which would leave a dead wrapper here.
    index: QtCore.QPersistentModelIndex
    check_state: Qt.CheckState


class LabelListWidget(QtWidgets.QListView):
    _model: _ItemModel
    _press_snapshot: tuple[_ItemSnapshot, ...]

    item_double_clicked = QtCore.Signal(LabelListWidgetItem)
    item_selection_changed = QtCore.Signal(list, list)

    def __init__(self) -> None:
        super().__init__()

        self._model = _ItemModel()
        self._model.setItemPrototype(LabelListWidgetItem())
        self.setModel(self._model)

        self.setItemDelegate(ColorSwatchDelegate())
        # Long labels elide instead of scrolling the list sideways.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

        self.doubleClicked.connect(self._on_item_double_clicked)
        self.selectionModel().selectionChanged.connect(self._on_item_selection_changed)

        self._press_snapshot = ()

    @override
    def mousePressEvent(self, e: QtGui.QMouseEvent, /) -> None:
        self._press_snapshot = tuple(
            _ItemSnapshot(
                index=QtCore.QPersistentModelIndex(self._model.indexFromItem(item)),
                check_state=item.checkState(),
            )
            for item in self.selected_items()
        )
        super().mousePressEvent(e)

    @override
    def mouseReleaseEvent(self, e: QtGui.QMouseEvent, /) -> None:
        super().mouseReleaseEvent(e)

        # Restore the multi-selection only when a checkbox toggle collapsed it.
        # A plain row click should narrow the selection to one row.
        check_state_changed = False
        items_at_press: list[LabelListWidgetItem] = []
        for snap in self._press_snapshot:
            item = self._resolve_item(index=snap.index)
            if item is None:
                continue
            items_at_press.append(item)
            check_state_changed |= item.checkState() != snap.check_state
        if (
            check_state_changed
            and len(items_at_press) > 1
            and set(self.selected_items()) != set(items_at_press)
        ):
            self.selectionModel().clearSelection()
            for item in items_at_press:
                self.selectionModel().select(
                    self._model.indexFromItem(item),
                    QtCore.QItemSelectionModel.SelectionFlag.Select,
                )

        self._press_snapshot = ()

    @override
    def dropEvent(self, e: QtGui.QDropEvent, /) -> None:
        # Qt's default drop rebuilds the dragged rows from MIME data, which
        # swaps every moved shape for a copy the canvas does not hold. Moving
        # the item objects and accepting before the base handler runs tells it
        # the data is already in place, so it neither inserts nor removes rows.
        rows = sorted({index.row() for index in self.selectedIndexes()})
        target = self._resolve_drop_row(e=e)
        target -= sum(row < target for row in rows)
        taken = [self._model.takeRow(row) for row in reversed(rows)]
        for offset, row_items in enumerate(reversed(taken)):
            self._model.insertRow(target + offset, row_items)
        e.accept()
        super().dropEvent(e)
        self.item_dropped.emit()

    def _resolve_drop_row(self, *, e: QtGui.QDropEvent) -> int:
        index = self.indexAt(e.position().toPoint())
        if not index.isValid():
            return self._model.rowCount()
        above = QtWidgets.QAbstractItemView.DropIndicatorPosition.AboveItem
        if self.dropIndicatorPosition() == above:
            return index.row()
        # Landing on a row inserts after it instead of overwriting it (#783).
        return index.row() + 1

    def selection_at_press(self) -> tuple[LabelListWidgetItem, ...]:
        return tuple(
            item
            for snap in self._press_snapshot
            if (item := self._resolve_item(index=snap.index)) is not None
        )

    def _resolve_item(
        self, *, index: QtCore.QPersistentModelIndex
    ) -> LabelListWidgetItem | None:
        if not index.isValid():
            return None
        return cast(LabelListWidgetItem, self._model.itemFromIndex(index))

    def __len__(self) -> int:
        return self._model.rowCount()

    def __getitem__(self, i: int, /) -> LabelListWidgetItem:
        return cast(LabelListWidgetItem, self._model.item(i))

    def __iter__(self) -> Iterator[LabelListWidgetItem]:
        for i in range(len(self)):
            yield self[i]

    @property
    def item_dropped(self) -> QtCore.SignalInstance:
        return self._model.item_dropped

    @property
    def item_changed(self) -> QtCore.SignalInstance:
        return self._model.itemChanged

    def _on_item_selection_changed(
        self,
        selected: QtCore.QItemSelection,
        deselected: QtCore.QItemSelection,
        /,
    ) -> None:
        selected_items = [self._model.itemFromIndex(i) for i in selected.indexes()]
        deselected_items = [self._model.itemFromIndex(i) for i in deselected.indexes()]
        self.item_selection_changed.emit(selected_items, deselected_items)

    def _on_item_double_clicked(self, index: QtCore.QModelIndex, /) -> None:
        self.item_double_clicked.emit(self._model.itemFromIndex(index))

    def selected_items(self) -> list[LabelListWidgetItem]:
        return [
            cast(LabelListWidgetItem, self._model.itemFromIndex(i))
            for i in self.selectedIndexes()
        ]

    def scroll_to_item(self, *, item: LabelListWidgetItem) -> None:
        self.scrollTo(self._model.indexFromItem(item))

    def add_item(self, *, item: LabelListWidgetItem) -> None:
        if not isinstance(item, LabelListWidgetItem):
            raise TypeError("item must be LabelListWidgetItem")
        self._model.setItem(self._model.rowCount(), 0, item)

    def remove_item(self, *, item: LabelListWidgetItem) -> None:
        index = self._model.indexFromItem(item)
        self._model.removeRows(index.row(), 1)

    def select_item(self, *, item: LabelListWidgetItem) -> None:
        index = self._model.indexFromItem(item)
        self.selectionModel().select(
            index, QtCore.QItemSelectionModel.SelectionFlag.Select
        )

    def find_item(self, *, shape_id: ShapeId) -> LabelListWidgetItem:
        for row in range(self._model.rowCount()):
            item = self._model.item(row, 0)
            item = cast(LabelListWidgetItem, item)
            if item.shape_id() == shape_id:
                return item
        raise ValueError(f"cannot find shape: {shape_id}")

    def clear(self) -> None:
        self.clearSelection()
        self._model.clear()
