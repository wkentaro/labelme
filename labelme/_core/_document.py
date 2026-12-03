from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass

from ._annotation_file import Annotation
from ._history import History
from ._history import Revision
from ._history import can_undo_history
from ._history import history_revision
from ._history import history_value
from ._history import map_history
from ._history import push_history
from ._history import restart_history
from ._history import undo_history
from ._shape import Shape
from ._shape import shapes_equal


@dataclass(frozen=True)
class Document:
    image_path: str
    annotation_file_path: str | None
    history: History[Annotation]
    saved: Revision | None
    writing: bool = False
    discarded: bool = False


def document_annotation(*, document: Document) -> Annotation:
    return history_value(history=document.history)


def document_revision(*, document: Document) -> Revision:
    return history_revision(history=document.history)


def has_unsaved_changes(*, document: Document) -> bool:
    if document.discarded:
        return False
    return document.writing or document_revision(document=document) != document.saved


def can_undo_document(*, document: Document) -> bool:
    return can_undo_history(history=document.history)


def _holds_shapes(*, document: Document, shapes: tuple[Shape, ...]) -> bool:
    held = document_annotation(document=document).shapes
    return held is shapes or (
        len(held) == len(shapes)
        and all(shapes_equal(a=a, b=b) for a, b in zip(held, shapes, strict=True))
    )


def apply_annotation(*, document: Document, annotation: Annotation) -> Document:
    current = document_annotation(document=document)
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
        history=push_history(history=document.history, value=annotation),
        discarded=False,
    )


def undo_document(*, document: Document) -> Document:
    return dataclasses.replace(
        document, history=undo_history(history=document.history), discarded=False
    )


def restart_document(*, document: Document, annotation: Annotation) -> Document:
    history = restart_history(history=document.history, value=annotation)
    return dataclasses.replace(
        document,
        history=history,
        saved=history_revision(history=history),
        discarded=False,
    )


def add_flags(*, document: Document, keys: Iterable[str]) -> Document:
    added = dict.fromkeys(keys, False)
    history = map_history(
        history=document.history,
        transform=lambda annotation: dataclasses.replace(
            annotation, flags=added | annotation.flags
        ),
    )
    return dataclasses.replace(document, history=history)


def discard_document(*, document: Document) -> Document:
    return dataclasses.replace(document, discarded=True)


def start_write(*, document: Document) -> Document:
    return dataclasses.replace(document, writing=True)


def write_succeeded(*, document: Document, path: str, revision: Revision) -> Document:
    return dataclasses.replace(document, annotation_file_path=path, saved=revision)


def write_failed(*, document: Document) -> Document:
    return dataclasses.replace(document, saved=None, discarded=False)


def writes_settled(*, document: Document) -> Document:
    return dataclasses.replace(document, writing=False)
