from __future__ import annotations

import dataclasses
from collections.abc import Sequence

import numpy as np
import pytest

from labelme._core._annotation_file import Annotation
from labelme._core._document import Document
from labelme._core._document import add_flags
from labelme._core._document import apply_annotation
from labelme._core._document import can_undo_document
from labelme._core._document import can_undo_history
from labelme._core._document import discard_document
from labelme._core._document import document_annotation
from labelme._core._document import document_revision
from labelme._core._document import has_unsaved_changes
from labelme._core._document import history_revision
from labelme._core._document import history_value
from labelme._core._document import push_history
from labelme._core._document import restart_document
from labelme._core._document import restart_history
from labelme._core._document import start_history
from labelme._core._document import start_write
from labelme._core._document import undo_document
from labelme._core._document import undo_history
from labelme._core._document import write_failed
from labelme._core._document import write_succeeded
from labelme._core._document import writes_settled
from labelme._core._shape import Shape
from labelme._core._shape import duplicate_shape
from labelme._core._shape import with_vertex_moved


def test_history_starts_at_its_value_with_nothing_to_undo() -> None:
    history = start_history(value="loaded", depth=10)

    assert history_value(history=history) == "loaded"
    assert not can_undo_history(history=history)


def test_history_undo_returns_to_the_previous_value_and_revision() -> None:
    loaded = start_history(value="loaded", depth=10)

    history = undo_history(history=push_history(history=loaded, value="edited"))

    assert history_value(history=history) == "loaded"
    assert history_revision(history=history) == history_revision(history=loaded)


def test_history_never_reuses_an_undone_revision() -> None:
    edited = push_history(
        history=start_history(value="loaded", depth=10), value="edited"
    )

    redone = push_history(history=undo_history(history=edited), value="edited")

    assert history_value(history=redone) == history_value(history=edited)
    assert history_revision(history=redone) != history_revision(history=edited)


def test_history_keeps_depth_entries_with_the_current_one() -> None:
    history = start_history(value=0, depth=3)
    for value in range(1, 6):
        history = push_history(history=history, value=value)

    undone = [history_value(history=history)]
    while can_undo_history(history=history):
        history = undo_history(history=history)
        undone.append(history_value(history=history))

    assert undone == [5, 4, 3]


@pytest.mark.parametrize("depth", [0, 1])
def test_history_without_depth_keeps_only_the_current_value(*, depth: int) -> None:
    history = push_history(
        history=start_history(value="loaded", depth=depth), value="edited"
    )

    assert history_value(history=history) == "edited"
    assert not can_undo_history(history=history)


def test_history_restart_drops_the_undo_steps_under_a_new_revision() -> None:
    edited = push_history(
        history=start_history(value="loaded", depth=10), value="edited"
    )

    restarted = restart_history(history=edited, value="emptied")

    assert history_value(history=restarted) == "emptied"
    assert not can_undo_history(history=restarted)
    assert history_revision(history=restarted) not in (
        history_revision(history=edited),
        history_revision(history=undo_history(history=edited)),
    )


def test_history_undo_without_a_step_raises() -> None:
    with pytest.raises(ValueError, match="nothing to undo"):
        undo_history(history=start_history(value="loaded", depth=10))


def _shape(*, x: float = 0.0, mask: np.ndarray | None = None) -> Shape:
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
        document_annotation(document=document), shapes=tuple(shapes)
    )


def _loaded(*shapes: Shape) -> Document:
    history = start_history(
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
        saved=history_revision(history=history),
    )


def _edited(*, document: Document, x: float) -> Document:
    (shape,) = document_annotation(document=document).shapes
    moved = dataclasses.replace(shape, points=np.array([[x, 0.0], [x + 1.0, 1.0]]))
    return apply_annotation(
        document=document, annotation=_with_shapes(document=document, shapes=[moved])
    )


def test_document_opens_clean() -> None:
    assert not has_unsaved_changes(document=_loaded(_shape()))


def test_document_undo_to_the_saved_revision_is_clean() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    assert has_unsaved_changes(document=edited)
    assert not has_unsaved_changes(document=undo_document(document=edited))


def test_document_edited_back_to_the_saved_content_stays_unsaved() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)
    document = _edited(document=edited, x=0.0)

    assert has_unsaved_changes(document=document)


def test_document_writing_is_unsaved_until_the_writes_settle() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    written = write_succeeded(
        document=start_write(document=edited),
        path="a.json",
        revision=document_revision(document=edited),
    )

    assert has_unsaved_changes(document=written)
    assert not has_unsaved_changes(document=writes_settled(document=written))


def test_document_undo_during_a_write_stays_unsaved() -> None:
    loaded = _loaded(_shape())

    writing = undo_document(
        document=start_write(document=_edited(document=loaded, x=5.0))
    )

    assert document_revision(document=writing) == document_revision(document=loaded)
    assert has_unsaved_changes(document=writing)


def test_document_edited_during_a_write_stays_unsaved_after_it() -> None:
    writing = start_write(document=_edited(document=_loaded(_shape()), x=5.0))
    written_revision = document_revision(document=writing)

    document = writes_settled(
        document=write_succeeded(
            document=_edited(document=writing, x=9.0),
            path="a.json",
            revision=written_revision,
        )
    )

    assert has_unsaved_changes(document=document)
    assert not has_unsaved_changes(document=undo_document(document=document))


def test_document_undo_after_a_failed_write_stays_unsaved() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    failed = writes_settled(
        document=write_failed(document=start_write(document=edited))
    )

    assert has_unsaved_changes(document=failed)
    assert has_unsaved_changes(document=undo_document(document=failed))


def test_document_a_failed_write_of_the_saved_revision_leaves_it_unsaved() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)
    written = write_succeeded(
        document=start_write(document=edited),
        path="a.json",
        revision=document_revision(document=edited),
    )

    failed = writes_settled(document=write_failed(document=written))

    assert has_unsaved_changes(document=failed)
    assert has_unsaved_changes(
        document=undo_document(document=_edited(document=failed, x=9.0))
    )


def test_document_a_failed_write_of_a_superseded_revision_leaves_it_unsaved() -> None:
    loaded = _loaded(_shape())

    failed = write_failed(
        document=undo_document(
            document=start_write(document=_edited(document=loaded, x=5.0))
        )
    )

    assert document_revision(document=failed) == document_revision(document=loaded)
    assert has_unsaved_changes(document=writes_settled(document=failed))


def test_document_only_a_successful_write_clears_a_failed_one() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    written = writes_settled(
        document=write_succeeded(
            document=write_failed(document=start_write(document=edited)),
            path="a.json",
            revision=document_revision(document=edited),
        )
    )

    assert not has_unsaved_changes(document=written)


def test_document_a_write_elsewhere_makes_its_target_the_file() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    written = write_succeeded(
        document=edited, path="b.json", revision=document_revision(document=edited)
    )

    assert written.annotation_file_path == "b.json"
    assert not has_unsaved_changes(document=written)
    assert has_unsaved_changes(document=undo_document(document=written))


def test_document_added_flags_reach_every_revision_without_unsaved_changes() -> None:
    loaded = _loaded(_shape())
    edited = _edited(document=loaded, x=5.0)

    document = add_flags(document=edited, keys=["blurry", "occluded"])

    assert document_annotation(document=document).flags == {
        "blurry": False,
        "occluded": False,
    }
    assert document_revision(document=document) == document_revision(document=edited)
    undone = undo_document(document=document)
    assert document_annotation(document=undone).flags == {
        "blurry": False,
        "occluded": False,
    }
    assert not has_unsaved_changes(document=undone)


def test_document_discard_keeps_what_the_file_holds() -> None:
    discarded = discard_document(document=_edited(document=_loaded(_shape()), x=5.0))

    assert not has_unsaved_changes(document=discarded)
    assert not has_unsaved_changes(document=undo_document(document=discarded))


def test_document_an_edit_after_discard_is_unsaved() -> None:
    discarded = discard_document(document=_edited(document=_loaded(_shape()), x=5.0))

    assert has_unsaved_changes(document=_edited(document=discarded, x=9.0))


def test_document_undo_after_discard_to_an_unsaved_revision_is_unsaved() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    discarded = discard_document(document=_edited(document=edited, x=9.0))

    assert has_unsaved_changes(document=undo_document(document=discarded))


def test_document_a_failed_write_after_discard_is_unsaved() -> None:
    discarded = discard_document(document=_edited(document=_loaded(_shape()), x=5.0))

    assert has_unsaved_changes(document=write_failed(document=discarded))


def test_document_a_write_after_discard_and_restart_is_unsaved() -> None:
    discarded = discard_document(document=_edited(document=_loaded(_shape()), x=5.0))
    restarted = restart_document(
        document=discarded, annotation=_with_shapes(document=discarded, shapes=[])
    )

    writing = start_write(document=restarted)

    assert has_unsaved_changes(document=writing)
    assert not has_unsaved_changes(document=writes_settled(document=writing))


def test_document_added_flags_keep_the_value_an_annotation_holds() -> None:
    loaded = _loaded(_shape())
    flagged = dataclasses.replace(
        document_annotation(document=loaded), flags={"blurry": True}
    )
    document = apply_annotation(document=loaded, annotation=flagged)

    document = add_flags(document=document, keys=["blurry"])

    assert document_annotation(document=document).flags == {"blurry": True}


def test_document_restart_is_clean_with_nothing_to_undo() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    restarted = restart_document(
        document=edited, annotation=_with_shapes(document=edited, shapes=[])
    )

    assert document_annotation(document=restarted).shapes == ()
    assert not has_unsaved_changes(document=restarted)
    assert not can_undo_document(document=restarted)


def test_document_skips_identical_shapes_including_masks() -> None:
    mask = np.array([[True, False]])
    document = _loaded(_shape(), _shape(mask=mask))
    rectangle, masked = document_annotation(document=document).shapes

    same = apply_annotation(
        document=document,
        annotation=_with_shapes(
            document=document,
            shapes=[
                dataclasses.replace(rectangle),
                dataclasses.replace(masked, mask=mask.copy()),
            ],
        ),
    )
    edited = apply_annotation(
        document=document,
        annotation=_with_shapes(
            document=document,
            shapes=[rectangle, dataclasses.replace(masked, mask=~mask)],
        ),
    )

    assert not can_undo_document(document=same)
    assert not has_unsaved_changes(document=same)
    assert can_undo_document(document=edited)
    assert has_unsaved_changes(document=edited)


def test_document_a_shape_with_a_new_id_is_an_edit() -> None:
    document = _loaded(_shape())
    (shape,) = document_annotation(document=document).shapes

    replaced = apply_annotation(
        document=document,
        annotation=_with_shapes(
            document=document, shapes=[duplicate_shape(shape=shape)]
        ),
    )

    assert can_undo_document(document=replaced)
    assert has_unsaved_changes(document=replaced)


def test_document_apply_shares_unchanged_shapes_between_entries() -> None:
    document = _loaded(_shape(), _shape(x=5.0))
    kept, moved = document_annotation(document=document).shapes

    edited = apply_annotation(
        document=document,
        annotation=_with_shapes(
            document=document,
            shapes=[kept, with_vertex_moved(shape=moved, i=0, pos=(6.0, 0.0))],
        ),
    )

    assert document_annotation(document=edited).shapes[0] is kept
    assert (
        document_annotation(document=undo_document(document=edited)).shapes[0] is kept
    )
    assert document_annotation(document=edited).shapes[1] is not moved
    assert (
        document_annotation(document=undo_document(document=edited)).shapes[1] is moved
    )
