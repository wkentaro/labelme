from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import NewType

from ._annotation_file import Annotation
from ._shape import ShapeDict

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

    def restart(self, *, value: T) -> History[T]:
        return dataclasses.replace(
            self,
            entries=((self.next_revision, value),),
            next_revision=Revision(self.next_revision + 1),
        )


@dataclass(frozen=True)
class FileContents:
    # What an Annotation File holds, as a save writes it. A None path is an
    # Image that has no file.
    path: str | None
    shapes: list[ShapeDict]
    flags: dict[str, bool]


@dataclass(frozen=True)
class Document:
    image_path: str
    annotation_file_path: str | None
    annotation: Annotation
    saved: FileContents
