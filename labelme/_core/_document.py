from __future__ import annotations

import dataclasses
from collections.abc import Callable
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NewType

from ._annotation_file import Annotation
from ._shape import Shape
from ._shape import shapes_equal

Revision = NewType("Revision", int)


@dataclass(frozen=True)
class History[T]:
    entries: tuple[tuple[Revision, T], ...]
    depth: int
    next_revision: Revision


def start_history[T](*, value: T, depth: int) -> History[T]:
    return History(
        entries=((Revision(0), value),),
        depth=max(depth, 1),
        next_revision=Revision(1),
    )


def history_value[T](*, history: History[T]) -> T:
    return history.entries[-1][1]


def history_revision[T](*, history: History[T]) -> Revision:
    return history.entries[-1][0]


def can_undo_history[T](*, history: History[T]) -> bool:
    return len(history.entries) > 1


def push_history[T](*, history: History[T], value: T) -> History[T]:
    entries = (*history.entries, (history.next_revision, value))
    return dataclasses.replace(
        history,
        entries=entries[-history.depth :],
        next_revision=Revision(history.next_revision + 1),
    )


def undo_history[T](*, history: History[T]) -> History[T]:
    if not can_undo_history(history=history):
        raise ValueError("nothing to undo")
    return dataclasses.replace(history, entries=history.entries[:-1])


def map_history[T](*, history: History[T], transform: Callable[[T], T]) -> History[T]:
    return dataclasses.replace(
        history,
        entries=tuple(
            (revision, transform(value)) for revision, value in history.entries
        ),
    )


def restart_history[T](*, history: History[T], value: T) -> History[T]:
    return dataclasses.replace(
        history,
        entries=((history.next_revision, value),),
        next_revision=Revision(history.next_revision + 1),
    )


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


def _with_flags_added(*, annotation: Annotation, added: dict[str, bool]) -> Annotation:
    return dataclasses.replace(annotation, flags=added | annotation.flags)


def add_flags(*, document: Document, keys: Iterable[str]) -> Document:
    added = dict.fromkeys(keys, False)
    history = map_history(
        history=document.history,
        transform=lambda annotation: _with_flags_added(
            annotation=annotation, added=added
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
