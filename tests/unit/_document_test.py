from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from typing import Any

import numpy as np
import pytest

from labelme._core import _document
from labelme._core import _history
from labelme._core import _shape
from labelme._core._annotation_file import Annotation
from labelme._core._document import Document
from labelme._core._shape import Shape


def _make_shape(*, x: float = 0.0, mask: np.ndarray | None = None) -> Shape:
    return Shape(
        label="cat",
        points=np.array([[x, 0.0], [x + 1.0, 1.0]]),
        shape_type="rectangle" if mask is None else "mask",
        flags={},
        description="",
        mask=mask,
    )


def _with_shapes(*, document: Document, shapes: Sequence[Shape]) -> Annotation:
    return dataclasses.replace(
        _document.annotation(document=document), shapes=tuple(shapes)
    )


def _loaded(*shapes: Shape) -> Document:
    history = _history.start(
        value=Annotation(
            image_path="a.jpg",
            image_data=b"",
            shapes=shapes,
            flags={"blurry": False},
            other_data={},
        ),
        depth=10,
    )
    return Document(
        image_path="a.jpg",
        annotation_file_path="a.json",
        history=history,
        saved=_history.revision(history=history),
        saved_shapes=shapes,
    )


def _edited(*, document: Document, x: float) -> Document:
    (shape,) = _document.annotation(document=document).shapes
    moved = dataclasses.replace(shape, points=np.array([[x, 0.0], [x + 1.0, 1.0]]))
    return _document.apply(
        document=document, annotation=_with_shapes(document=document, shapes=[moved])
    )


def test_document_opens_clean() -> None:
    assert not _document.has_unsaved_changes(document=_loaded(_make_shape()))


def test_document_undo_to_the_saved_revision_is_clean() -> None:
    edited = _edited(document=_loaded(_make_shape()), x=5.0)

    assert _document.has_unsaved_changes(document=edited)
    assert not _document.has_unsaved_changes(document=_document.undo(document=edited))


def test_document_edited_back_to_the_saved_content_stays_unsaved() -> None:
    edited = _edited(document=_loaded(_make_shape()), x=5.0)
    document = _edited(document=edited, x=0.0)

    assert _document.has_unsaved_changes(document=document)


def test_document_writing_is_unsaved_until_the_writes_settle() -> None:
    edited = _edited(document=_loaded(_make_shape()), x=5.0)

    written = _document.write_succeeded(
        document=_document.start_write(document=edited),
        path="a.json",
        revision=_document.revision(document=edited),
        shapes=_document.annotation(document=edited).shapes,
    )

    assert _document.has_unsaved_changes(document=written)
    assert not _document.has_unsaved_changes(
        document=_document.writes_settled(document=written)
    )


def test_document_undo_during_a_write_stays_unsaved() -> None:
    loaded = _loaded(_make_shape())

    writing = _document.undo(
        document=_document.start_write(document=_edited(document=loaded, x=5.0))
    )

    assert _document.revision(document=writing) == _document.revision(document=loaded)
    assert _document.has_unsaved_changes(document=writing)


def test_document_edited_during_a_write_stays_unsaved_after_it() -> None:
    writing = _document.start_write(
        document=_edited(document=_loaded(_make_shape()), x=5.0)
    )
    written_revision = _document.revision(document=writing)

    document = _document.writes_settled(
        document=_document.write_succeeded(
            document=_edited(document=writing, x=9.0),
            path="a.json",
            revision=written_revision,
            shapes=_document.annotation(document=writing).shapes,
        )
    )

    assert document.saved_shapes is _document.annotation(document=writing).shapes
    assert _document.has_unsaved_changes(document=document)
    assert not _document.has_unsaved_changes(document=_document.undo(document=document))


def test_document_undo_after_a_failed_write_stays_unsaved() -> None:
    edited = _edited(document=_loaded(_make_shape()), x=5.0)

    failed = _document.writes_settled(
        document=_document.write_failed(document=_document.start_write(document=edited))
    )

    assert failed.saved_shapes is edited.saved_shapes
    assert _document.has_unsaved_changes(document=failed)
    assert _document.has_unsaved_changes(document=_document.undo(document=failed))


def test_document_a_failed_write_of_the_saved_revision_leaves_it_unsaved() -> None:
    edited = _edited(document=_loaded(_make_shape()), x=5.0)
    written = _document.write_succeeded(
        document=_document.start_write(document=edited),
        path="a.json",
        revision=_document.revision(document=edited),
        shapes=_document.annotation(document=edited).shapes,
    )

    failed = _document.writes_settled(document=_document.write_failed(document=written))

    assert _document.has_unsaved_changes(document=failed)
    assert _document.has_unsaved_changes(
        document=_document.undo(document=_edited(document=failed, x=9.0))
    )


def test_document_a_failed_write_of_a_superseded_revision_leaves_it_unsaved() -> None:
    loaded = _loaded(_make_shape())

    failed = _document.write_failed(
        document=_document.undo(
            document=_document.start_write(document=_edited(document=loaded, x=5.0))
        )
    )

    assert _document.revision(document=failed) == _document.revision(document=loaded)
    assert _document.has_unsaved_changes(
        document=_document.writes_settled(document=failed)
    )


def test_document_only_a_successful_write_clears_a_failed_one() -> None:
    edited = _edited(document=_loaded(_make_shape()), x=5.0)

    written = _document.writes_settled(
        document=_document.write_succeeded(
            document=_document.write_failed(
                document=_document.start_write(document=edited)
            ),
            path="a.json",
            revision=_document.revision(document=edited),
            shapes=_document.annotation(document=edited).shapes,
        )
    )

    assert not _document.has_unsaved_changes(document=written)


def test_document_a_write_elsewhere_makes_its_target_the_file() -> None:
    edited = _edited(document=_loaded(_make_shape()), x=5.0)

    written = _document.write_succeeded(
        document=edited,
        path="b.json",
        revision=_document.revision(document=edited),
        shapes=_document.annotation(document=edited).shapes,
    )

    assert written.annotation_file_path == "b.json"
    assert not _document.has_unsaved_changes(document=written)
    assert _document.has_unsaved_changes(document=_document.undo(document=written))


def test_document_added_flags_reach_every_revision_without_unsaved_changes() -> None:
    loaded = _loaded(_make_shape())
    edited = _edited(document=loaded, x=5.0)

    document = _document.add_flags(document=edited, keys=["blurry", "occluded"])

    assert _document.annotation(document=document).flags == {
        "blurry": False,
        "occluded": False,
    }
    assert _document.revision(document=document) == _document.revision(document=edited)
    undone = _document.undo(document=document)
    assert _document.annotation(document=undone).flags == {
        "blurry": False,
        "occluded": False,
    }
    assert not _document.has_unsaved_changes(document=undone)


def test_document_added_flags_keep_the_value_an_annotation_holds() -> None:
    loaded = _loaded(_make_shape())
    flagged = dataclasses.replace(
        _document.annotation(document=loaded), flags={"blurry": True}
    )
    document = _document.apply(document=loaded, annotation=flagged)

    document = _document.add_flags(document=document, keys=["blurry"])

    assert _document.annotation(document=document).flags == {"blurry": True}


def test_document_restart_is_clean_with_nothing_to_undo() -> None:
    edited = _edited(document=_loaded(_make_shape()), x=5.0)

    restarted = _document.restart(
        document=edited, annotation=_with_shapes(document=edited, shapes=[])
    )

    assert _document.annotation(document=restarted).shapes == ()
    assert restarted.saved_shapes == ()
    assert not _document.has_unsaved_changes(document=restarted)
    assert not _document.can_undo(document=restarted)


def test_document_skips_identical_shapes_including_masks() -> None:
    mask = np.array([[True, False]])
    document = _loaded(_make_shape(), _make_shape(mask=mask))
    rectangle, masked = _document.annotation(document=document).shapes

    same = _document.apply(
        document=document,
        annotation=_with_shapes(
            document=document,
            shapes=[
                dataclasses.replace(rectangle),
                dataclasses.replace(masked, mask=mask.copy()),
            ],
        ),
    )
    edited = _document.apply(
        document=document,
        annotation=_with_shapes(
            document=document,
            shapes=[rectangle, dataclasses.replace(masked, mask=~mask)],
        ),
    )

    assert not _document.can_undo(document=same)
    assert not _document.has_unsaved_changes(document=same)
    assert _document.can_undo(document=edited)
    assert _document.has_unsaved_changes(document=edited)


def test_document_a_shape_with_a_new_id_is_an_edit() -> None:
    document = _loaded(_make_shape())
    (shape,) = _document.annotation(document=document).shapes

    replaced = _document.apply(
        document=document,
        annotation=_with_shapes(
            document=document, shapes=[_shape.duplicate(shape=shape)]
        ),
    )

    assert _document.can_undo(document=replaced)
    assert _document.has_unsaved_changes(document=replaced)


@pytest.mark.parametrize(
    "changes",
    [
        {"label": "dog"},
        {"group_id": 2},
        {"flags": {"occluded": False}},
        {"description": "other"},
        {"locked": False},
        {"other_data": {"score": 0.6}},
        {"points": np.array([(0.0, 0.0), (1.0, 2.0)], dtype=np.float64)},
        {"mask": np.array([[True, True], [False, True]])},
        {"mask": None},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_document_a_change_to_any_shape_field_is_an_edit(
    *, changes: dict[str, Any]
) -> None:
    document = _loaded(
        Shape(
            label="cat",
            group_id=1,
            shape_type="mask",
            flags={"occluded": True},
            description="note",
            mask=np.array([[True, False], [False, True]]),
            points=np.array([(0.0, 0.0), (1.0, 1.0)], dtype=np.float64),
            other_data={"score": 0.5},
            locked=True,
        )
    )
    (shape,) = _document.annotation(document=document).shapes

    edited = _document.apply(
        document=document,
        annotation=_with_shapes(
            document=document, shapes=[dataclasses.replace(shape, **changes)]
        ),
    )

    assert _document.can_undo(document=edited)
    assert _document.has_unsaved_changes(document=edited)


def test_document_apply_shares_unchanged_shapes_between_entries() -> None:
    document = _loaded(_make_shape(), _make_shape(x=5.0))
    kept, moved = _document.annotation(document=document).shapes

    edited = _document.apply(
        document=document,
        annotation=_with_shapes(
            document=document,
            shapes=[kept, _shape.with_vertex_moved(shape=moved, i=0, pos=(6.0, 0.0))],
        ),
    )

    assert _document.annotation(document=edited).shapes[0] is kept
    assert (
        _document.annotation(document=_document.undo(document=edited)).shapes[0] is kept
    )
    assert _document.annotation(document=edited).shapes[1] is not moved
    assert (
        _document.annotation(document=_document.undo(document=edited)).shapes[1]
        is moved
    )
