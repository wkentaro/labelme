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
    writing: bool = False
    discarded: bool = False
    missing_image_path: str | None = None


def annotation(*, document: Document) -> Annotation:
    return _history.value(history=document.history)


def revision(*, document: Document) -> Revision:
    return _history.revision(history=document.history)


def has_unsaved_changes(*, document: Document) -> bool:
    if document.discarded:
        return False
    return document.writing or revision(document=document) != document.saved


def can_undo(*, document: Document) -> bool:
    return _history.can_undo(history=document.history)


def _holds_shapes(*, document: Document, shapes: tuple[Shape, ...]) -> bool:
    held = annotation(document=document).shapes
    return held is shapes or (
        len(held) == len(shapes)
        and all(_shape.equal(a=a, b=b) for a, b in zip(held, shapes, strict=True))
    )


def apply(*, document: Document, annotation: Annotation) -> Document:
    current = _history.value(history=document.history)
    if (
        annotation.flags == current.flags
        and annotation.image_path == current.image_path
        and annotation.image_data == current.image_data
        and annotation.other_data == current.other_data
        and _holds_shapes(document=document, shapes=annotation.shapes)
    ):
        return document
    return dataclasses.replace(
        document,
        history=_history.push(history=document.history, value=annotation),
        discarded=False,
    )


def undo(*, document: Document) -> Document:
    return dataclasses.replace(
        document, history=_history.undo(history=document.history), discarded=False
    )


def restart(*, document: Document, annotation: Annotation) -> Document:
    history = _history.restart(history=document.history, value=annotation)
    return dataclasses.replace(
        document,
        history=history,
        saved=_history.revision(history=history),
        discarded=False,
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


def discard(*, document: Document) -> Document:
    return dataclasses.replace(document, discarded=True)


def start_write(*, document: Document) -> Document:
    return dataclasses.replace(document, writing=True)


def write_succeeded(*, document: Document, path: str, revision: Revision) -> Document:
    return dataclasses.replace(document, annotation_file_path=path, saved=revision)


def write_failed(*, document: Document) -> Document:
    return dataclasses.replace(document, saved=None, discarded=False)


def writes_settled(*, document: Document) -> Document:
    return dataclasses.replace(document, writing=False)
