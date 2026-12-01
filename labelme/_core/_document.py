from __future__ import annotations

from dataclasses import dataclass

from ._annotation_file import Annotation
from ._shape import ShapeDict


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
