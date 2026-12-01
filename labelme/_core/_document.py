from __future__ import annotations

import dataclasses
from collections.abc import Callable
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NewType

from ._annotation_file import Annotation
from ._shape import ShapeDict
from ._shape import ShapeId
from ._shape import shape_dicts_equal

Revision = NewType("Revision", int)


@dataclass(frozen=True)
class History[T]:
    entries: tuple[tuple[Revision, T], ...]
    depth: int
    next_revision: Revision

    @classmethod
    def start(cls, *, value: T, depth: int) -> History[T]:
        return cls(
            entries=((Revision(0), value),),
            depth=max(depth, 1),
            next_revision=Revision(1),
        )

    @property
    def current(self) -> T:
        return self.entries[-1][1]

    @property
    def revision(self) -> Revision:
        return self.entries[-1][0]

    def can_undo(self) -> bool:
        return len(self.entries) > 1

    def push(self, *, value: T) -> History[T]:
        entries = (*self.entries, (self.next_revision, value))
        return dataclasses.replace(
            self,
            entries=entries[-self.depth :],
            next_revision=Revision(self.next_revision + 1),
        )

    def undo(self) -> History[T]:
        if not self.can_undo():
            raise ValueError("nothing to undo")
        return dataclasses.replace(self, entries=self.entries[:-1])

    def map(self, *, transform: Callable[[T], T]) -> History[T]:
        return dataclasses.replace(
            self,
            entries=tuple(
                (revision, transform(value)) for revision, value in self.entries
            ),
        )

    def restart(self, *, value: T) -> History[T]:
        return dataclasses.replace(
            self,
            entries=((self.next_revision, value),),
            next_revision=Revision(self.next_revision + 1),
        )


@dataclass(frozen=True)
class Snapshot:
    annotation: Annotation
    shape_ids: tuple[ShapeId, ...]


@dataclass(frozen=True)
class SavedRevision:
    revision: Revision
    in_annotation_file: bool


@dataclass(frozen=True)
class Document:
    image_path: str
    annotation_file_path: str | None
    history: History[Snapshot]
    saved: SavedRevision | None
    writing: bool = False
    discarded: bool = False

    @property
    def annotation(self) -> Annotation:
        return self.history.current.annotation

    @property
    def shape_ids(self) -> tuple[ShapeId, ...]:
        return self.history.current.shape_ids

    @property
    def revision(self) -> Revision:
        return self.history.revision

    def has_unsaved_changes(self) -> bool:
        if self.discarded:
            return False
        return (
            self.writing
            or self.saved is None
            or self.history.revision != self.saved.revision
        )

    def can_undo(self) -> bool:
        return self.history.can_undo()

    def _holds_shapes(self, *, shapes: list[ShapeDict]) -> bool:
        held = self.annotation.shapes
        return held is shapes or (
            len(held) == len(shapes)
            and all(
                shape_dicts_equal(a=a, b=b) for a, b in zip(held, shapes, strict=True)
            )
        )

    def apply(self, *, snapshot: Snapshot) -> Document:
        annotation = snapshot.annotation
        current = self.annotation
        if (
            snapshot.shape_ids == self.shape_ids
            and annotation.flags == current.flags
            and annotation.image_path == current.image_path
            and annotation.image_data == current.image_data
            and annotation.other_data == current.other_data
            and self._holds_shapes(shapes=annotation.shapes)
        ):
            return self
        return dataclasses.replace(
            self, history=self.history.push(value=snapshot), discarded=False
        )

    def undo(self) -> Document:
        return dataclasses.replace(self, history=self.history.undo(), discarded=False)

    def restart(self, *, snapshot: Snapshot) -> Document:
        history = self.history.restart(value=snapshot)
        return dataclasses.replace(
            self,
            history=history,
            saved=SavedRevision(revision=history.revision, in_annotation_file=False),
            discarded=False,
        )

    def add_flags(self, *, keys: Iterable[str]) -> Document:
        added = dict.fromkeys(keys, False)
        return dataclasses.replace(
            self,
            history=self.history.map(
                transform=lambda snapshot: dataclasses.replace(
                    snapshot,
                    annotation=dataclasses.replace(
                        snapshot.annotation, flags=added | snapshot.annotation.flags
                    ),
                )
            ),
        )

    def discard(self) -> Document:
        return dataclasses.replace(self, discarded=True)

    def prepare_save(self, *, path: str) -> Document:
        if (
            path == self.annotation_file_path
            and self.saved is not None
            and self.saved.in_annotation_file
        ):
            return self
        return dataclasses.replace(self, saved=None)

    def start_write(self) -> Document:
        return dataclasses.replace(self, writing=True)

    def write_succeeded(self, *, path: str, revision: Revision) -> Document:
        return dataclasses.replace(
            self,
            annotation_file_path=path,
            saved=SavedRevision(revision=revision, in_annotation_file=True),
        )

    def write_failed(self, *, revision: Revision) -> Document:
        if self.saved is None or self.saved.revision != revision:
            return self
        return dataclasses.replace(self, saved=None)

    def writes_settled(self) -> Document:
        return dataclasses.replace(self, writing=False)
