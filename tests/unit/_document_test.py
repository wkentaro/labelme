from __future__ import annotations

import dataclasses
from collections.abc import Sequence

import numpy as np
import pytest

from labelme._core._annotation_file import Annotation
from labelme._core._document import Document
from labelme._core._document import History
from labelme._core._shape import Shape


def test_history_starts_at_its_value_with_nothing_to_undo() -> None:
    history = History.start(value="loaded", depth=10)

    assert history.current == "loaded"
    assert not history.can_undo()


def test_history_undo_returns_to_the_previous_value_and_revision() -> None:
    loaded = History.start(value="loaded", depth=10)

    history = loaded.push(value="edited").undo()

    assert history.current == "loaded"
    assert history.revision == loaded.revision


def test_history_never_reuses_an_undone_revision() -> None:
    edited = History.start(value="loaded", depth=10).push(value="edited")

    redone = edited.undo().push(value="edited")

    assert redone.current == edited.current
    assert redone.revision != edited.revision


def test_history_keeps_depth_entries_with_the_current_one() -> None:
    history = History.start(value=0, depth=3)
    for value in range(1, 6):
        history = history.push(value=value)

    undone = [history.current]
    while history.can_undo():
        history = history.undo()
        undone.append(history.current)

    assert undone == [5, 4, 3]


@pytest.mark.parametrize("depth", [0, 1])
def test_history_without_depth_keeps_only_the_current_value(*, depth: int) -> None:
    history = History.start(value="loaded", depth=depth).push(value="edited")

    assert history.current == "edited"
    assert not history.can_undo()


def test_history_restart_drops_the_undo_steps_under_a_new_revision() -> None:
    edited = History.start(value="loaded", depth=10).push(value="edited")

    restarted = edited.restart(value="emptied")

    assert restarted.current == "emptied"
    assert not restarted.can_undo()
    assert restarted.revision not in (edited.revision, edited.undo().revision)


def test_history_undo_without_a_step_raises() -> None:
    with pytest.raises(ValueError, match="nothing to undo"):
        History.start(value="loaded", depth=10).undo()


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
    return dataclasses.replace(document.annotation, shapes=tuple(shapes))


def _loaded(*shapes: Shape) -> Document:
    history = History.start(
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
        saved=history.revision,
    )


def _edited(*, document: Document, x: float) -> Document:
    (shape,) = document.annotation.shapes
    moved = dataclasses.replace(shape, points=np.array([[x, 0.0], [x + 1.0, 1.0]]))
    return document.apply(annotation=_with_shapes(document=document, shapes=[moved]))


def test_document_opens_clean() -> None:
    assert not _loaded(_shape()).has_unsaved_changes()


def test_document_undo_to_the_saved_revision_is_clean() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    assert edited.has_unsaved_changes()
    assert not edited.undo().has_unsaved_changes()


def test_document_edited_back_to_the_saved_content_stays_unsaved() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)
    document = _edited(document=edited, x=0.0)

    assert document.has_unsaved_changes()


def test_document_writing_is_unsaved_until_the_writes_settle() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    written = edited.start_write().write_succeeded(
        path="a.json", revision=edited.revision
    )

    assert written.has_unsaved_changes()
    assert not written.writes_settled().has_unsaved_changes()


def test_document_undo_during_a_write_stays_unsaved() -> None:
    loaded = _loaded(_shape())

    writing = _edited(document=loaded, x=5.0).start_write().undo()

    assert writing.revision == loaded.revision
    assert writing.has_unsaved_changes()


def test_document_edited_during_a_write_stays_unsaved_after_it() -> None:
    writing = _edited(document=_loaded(_shape()), x=5.0).start_write()
    written_revision = writing.revision

    document = (
        _edited(document=writing, x=9.0)
        .write_succeeded(path="a.json", revision=written_revision)
        .writes_settled()
    )

    assert document.has_unsaved_changes()
    assert not document.undo().has_unsaved_changes()


def test_document_undo_after_a_failed_write_stays_unsaved() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    failed = edited.start_write().write_failed().writes_settled()

    assert failed.has_unsaved_changes()
    assert failed.undo().has_unsaved_changes()


def test_document_a_failed_write_of_the_saved_revision_leaves_it_unsaved() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)
    written = edited.start_write().write_succeeded(
        path="a.json", revision=edited.revision
    )

    failed = written.write_failed().writes_settled()

    assert failed.has_unsaved_changes()
    assert _edited(document=failed, x=9.0).undo().has_unsaved_changes()


def test_document_a_failed_write_of_a_superseded_revision_leaves_it_unsaved() -> None:
    loaded = _loaded(_shape())

    failed = _edited(document=loaded, x=5.0).start_write().undo().write_failed()

    assert failed.revision == loaded.revision
    assert failed.writes_settled().has_unsaved_changes()


def test_document_only_a_successful_write_clears_a_failed_one() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    written = (
        edited.start_write()
        .write_failed()
        .write_succeeded(path="a.json", revision=edited.revision)
        .writes_settled()
    )

    assert not written.has_unsaved_changes()


def test_document_a_write_elsewhere_makes_its_target_the_file() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    written = edited.write_succeeded(path="b.json", revision=edited.revision)

    assert written.annotation_file_path == "b.json"
    assert not written.has_unsaved_changes()
    assert written.undo().has_unsaved_changes()


def test_document_added_flags_reach_every_revision_without_unsaved_changes() -> None:
    loaded = _loaded(_shape())
    edited = _edited(document=loaded, x=5.0)

    document = edited.add_flags(keys=["blurry", "occluded"])

    assert document.annotation.flags == {"blurry": False, "occluded": False}
    assert document.revision == edited.revision
    undone = document.undo()
    assert undone.annotation.flags == {"blurry": False, "occluded": False}
    assert not undone.has_unsaved_changes()


def test_document_discard_keeps_what_the_file_holds() -> None:
    discarded = _edited(document=_loaded(_shape()), x=5.0).discard()

    assert not discarded.has_unsaved_changes()
    assert not discarded.undo().has_unsaved_changes()


def test_document_an_edit_after_discard_is_unsaved() -> None:
    discarded = _edited(document=_loaded(_shape()), x=5.0).discard()

    assert _edited(document=discarded, x=9.0).has_unsaved_changes()


def test_document_undo_after_discard_to_an_unsaved_revision_is_unsaved() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    discarded = _edited(document=edited, x=9.0).discard()

    assert discarded.undo().has_unsaved_changes()


def test_document_a_failed_write_after_discard_is_unsaved() -> None:
    discarded = _edited(document=_loaded(_shape()), x=5.0).discard()

    assert discarded.write_failed().has_unsaved_changes()


def test_document_a_write_after_discard_and_restart_is_unsaved() -> None:
    discarded = _edited(document=_loaded(_shape()), x=5.0).discard()
    restarted = discarded.restart(
        annotation=_with_shapes(document=discarded, shapes=[])
    )

    writing = restarted.start_write()

    assert writing.has_unsaved_changes()
    assert not writing.writes_settled().has_unsaved_changes()


def test_document_added_flags_keep_the_value_an_annotation_holds() -> None:
    loaded = _loaded(_shape())
    flagged = dataclasses.replace(loaded.annotation, flags={"blurry": True})
    document = loaded.apply(annotation=flagged)

    document = document.add_flags(keys=["blurry"])

    assert document.annotation.flags == {"blurry": True}


def test_document_restart_is_clean_with_nothing_to_undo() -> None:
    edited = _edited(document=_loaded(_shape()), x=5.0)

    restarted = edited.restart(annotation=_with_shapes(document=edited, shapes=[]))

    assert restarted.annotation.shapes == ()
    assert not restarted.has_unsaved_changes()
    assert not restarted.can_undo()


def test_document_skips_identical_shapes_including_masks() -> None:
    mask = np.array([[True, False]])
    document = _loaded(_shape(), _shape(mask=mask))
    rectangle, masked = document.annotation.shapes

    same = document.apply(
        annotation=_with_shapes(
            document=document,
            shapes=[
                dataclasses.replace(rectangle),
                dataclasses.replace(masked, mask=mask.copy()),
            ],
        )
    )
    edited = document.apply(
        annotation=_with_shapes(
            document=document,
            shapes=[rectangle, dataclasses.replace(masked, mask=~mask)],
        )
    )

    assert not same.can_undo()
    assert not same.has_unsaved_changes()
    assert edited.can_undo()
    assert edited.has_unsaved_changes()


def test_document_a_shape_with_a_new_id_is_an_edit() -> None:
    document = _loaded(_shape())
    (shape,) = document.annotation.shapes

    replaced = document.apply(
        annotation=_with_shapes(document=document, shapes=[shape.duplicate()])
    )

    assert replaced.can_undo()
    assert replaced.has_unsaved_changes()


def test_document_apply_shares_unchanged_shapes_between_entries() -> None:
    document = _loaded(_shape(), _shape(x=5.0))
    kept, moved = document.annotation.shapes

    edited = document.apply(
        annotation=_with_shapes(
            document=document,
            shapes=[kept, moved.with_vertex_moved(i=0, pos=(6.0, 0.0))],
        )
    )

    assert edited.annotation.shapes[0] is kept
    assert edited.undo().annotation.shapes[0] is kept
    assert edited.annotation.shapes[1] is not moved
    assert edited.undo().annotation.shapes[1] is moved
