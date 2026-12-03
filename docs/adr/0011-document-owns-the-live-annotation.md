# The Document owns the live Annotation, and unsaved changes follow the save point

The open Image's Annotation and its undo history live in one Qt-free, frozen
`Document` (`labelme/_core/_document.py`). The canvas, Shape List, and Flags
dock render the Document's current Annotation and report each finished edit.
The window applies the edit, replaces its Document, and shows the unsaved
changes in the title and the Save action. The widgets do not hold the
Annotation.

The Document has unsaved changes when its current revision differs from the
revision the Annotation File holds. Labelme never compares Annotation contents
to decide this. It follows the clean-state rule of Qt's `QUndoStack`
(`setClean`) and AppKit's `NSDocument` change count.

## The rule

Each entry in the undo history carries a `Revision`. Revisions only grow, so
an undone revision is never reused. `Document.saved` names the revision the
Annotation File holds, or is `None` when Labelme no longer knows what the file
holds. `has_unsaved_changes` is true when the Document is not discarded and
either a write is in flight or the current revision is not `saved`.

- Opening an Image sets `saved` to its first revision. Shapes carried over
  from the previous Image leave `saved` at `None`, because no file holds them.
- A successful write sets `saved` to the revision it wrote, even when the user
  has edited since.
- Any failed write sets `saved` to `None`, so only a load, Delete File, or a
  later successful write makes the Document clean again.
- Delete File restarts the history at a new revision that is clean and has no
  undo steps.
- Discard hides unsaved changes until the next edit or Undo.
- `writing` stays true while the writer has work in flight. Undo during a
  write therefore keeps unsaved changes and Auto Save writes again.

An edit equal to the current Annotation adds no revision. Toggling an image
Flag is an undo step. Hiding or showing a Shape is not. The window keeps the
hidden Shapes as a set of `ShapeId`s outside the history.

## Considered options

- **Compare the live Annotation with what was saved** (rejected). Before this
  design, every edit set a dirty flag, and Undo cleared it when the canvas
  Shapes, the Flags dock, and the save destination matched a `FileContents`
  copy of the last save. On `main` at `61175c61`, each case below needed its
  own handling, and a comparison alone gets it wrong:
  - Moving a Shape and moving it back by hand stays unsaved, as in Qt and
    AppKit. A comparison calls it clean.
  - A failed Save As followed by Undo stays unsaved. A comparison calls it
    clean, though the Save As target holds nothing.
  - Discard followed by a load that opens nothing is clean while the edits
    are still shown. A comparison calls it unsaved, because the shown edits
    differ from the file.
  - Undo while Auto Save is writing must stay unsaved and write again, or the
    file keeps the step just undone. `undo_shape_edit` held a
    `not self._save_writer.is_busy` guard for this, and removing it still
    passed the whole test suite.
  - Loading normalizes the Annotation (configured Flags, Shape Flag defaults
    from `label_flags`) and may carry image data, so neither the Annotation
    as read nor an empty Annotation is a correct baseline.
  - `==` on a dataclass that holds numpy arrays raises `ValueError`, so a
    comparison needs a hand-written equality for every field.

  A revision mark answers each case from one rule. The tests in
  `tests/unit/_document_test.py` and the e2e tests in
  `tests/e2e/unsaved_changes_test.py`, `save_error_handling_test.py`, and
  `background_save_test.py` pin them.
- **Keep the widgets as the source of truth** (rejected). ADR 0002 deferred
  making the Annotation the live aggregate root. Keeping the widgets in charge
  needed a backup copy of the Shapes for undo and a separate saved copy for
  unsaved changes, and image Flag toggles had no undo.

## Consequences

- A Document whose Annotation matches the file by content can still have
  unsaved changes. Moving a Shape back by hand is an edit, and Undo is the way
  back to the save point.
- Every change that should be undoable goes through `apply_annotation`. A
  widget that changes the Annotation on its own bypasses both undo and unsaved
  changes.
- Because `Shape` is a frozen value with a `ShapeId`, history entries share
  every Shape an edit did not touch.
- Content comparison remains in one place only: `apply_annotation` uses it to
  drop an edit that changes nothing. It never decides unsaved changes.
