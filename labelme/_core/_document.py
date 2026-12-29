from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass

from . import _history
from . import _shape
from ._annotation_file import Annotation
from ._history import History
from ._history import Revision
from ._shape import Shape


@dataclass(frozen=True)
class Document:
    image_path: str
    annotation_file_path: str | None
    history: History[Annotation]
    saved: Revision | None
    # The saved revision can fall out of Undo history before a Discard.
    saved_shapes: tuple[Shape, ...]
    writing: bool = False


def annotation(*, document: Document) -> Annotation:
    return _history.value(history=document.history)


def revision(*, document: Document) -> Revision:
    return _history.revision(history=document.history)


def has_unsaved_changes(*, document: Document) -> bool:
    return document.writing or revision(document=document) != document.saved


def can_undo(*, document: Document) -> bool:
    return _history.can_undo(history=document.history)


def holds_shapes(*, document: Document, shapes: tuple[Shape, ...]) -> bool:
    held = annotation(document=document).shapes
    return held is shapes or (
        len(held) == len(shapes)
        and all(
            _unchanged(before=before, after=after)
            for before, after in zip(held, shapes, strict=True)
        )
    )


def _unchanged(*, before: Shape, after: Shape) -> bool:
    if before is after:
        return True
    return (
        before.id,
        before.label,
        before.group_id,
        before.shape_type,
        before.flags,
        before.description,
        before.locked,
        before.other_data,
    ) == (
        after.id,
        after.label,
        after.group_id,
        after.shape_type,
        after.flags,
        after.description,
        after.locked,
        after.other_data,
    ) and _shape.geometries_equal(a=before, b=after)


def apply(*, document: Document, annotation: Annotation) -> Document:
    current = _history.value(history=document.history)
    if (
        annotation.flags == current.flags
        and annotation.image_path == current.image_path
        and annotation.image_data == current.image_data
        and annotation.other_data == current.other_data
        and holds_shapes(document=document, shapes=annotation.shapes)
    ):
        return document
    return dataclasses.replace(
        document,
        history=_history.push(history=document.history, value=annotation),
    )


def undo(*, document: Document) -> Document:
    return dataclasses.replace(
        document, history=_history.undo(history=document.history)
    )


def restart(*, document: Document, annotation: Annotation) -> Document:
    history = _history.restart(history=document.history, value=annotation)
    return dataclasses.replace(
        document,
        history=history,
        saved=_history.revision(history=history),
        saved_shapes=annotation.shapes,
    )


def add_flags(*, document: Document, keys: Iterable[str]) -> Document:
    added = dict.fromkeys(keys, False)
    history = _history.map(
        history=document.history,
        transform=lambda annotation: dataclasses.replace(
            annotation, flags=added | annotation.flags
        ),
    )
    return dataclasses.replace(document, history=history)


def start_write(*, document: Document) -> Document:
    return dataclasses.replace(document, writing=True)


def write_succeeded(
    *,
    document: Document,
    path: str,
    revision: Revision | None,
    shapes: tuple[Shape, ...],
) -> Document:
    return dataclasses.replace(
        document, annotation_file_path=path, saved=revision, saved_shapes=shapes
    )


def write_failed(*, document: Document) -> Document:
    return dataclasses.replace(document, saved=None)


def writes_settled(*, document: Document) -> Document:
    return dataclasses.replace(document, writing=False)
