# The Document owns the live Annotation, and unsaved changes follow the save point

The open Image's Annotation and its undo history live in one Qt-free, frozen
`Document` (`labelme/_core/_document.py`). The canvas, Shape List, and Flags
dock render the Document's current Annotation and report each finished edit.
The window applies the edit, replaces its Document, and shows the unsaved
changes in the title and the Save action. The widgets do not hold the
Annotation.

The Document has unsaved changes when its current revision is not its save
point, the revision Labelme counts as clean. Labelme never compares Annotation
contents to decide this. It follows the clean-state rule of Qt's `QUndoStack`
(`setClean`) and AppKit's `NSDocument` change count.

## The rule

Each entry in the undo history carries a `Revision`. Revisions only grow, so
an undone revision is never reused. `Document.saved` is the save point, or
`None` when no revision is clean. It does not need an Annotation File. A bare
Image and an Image after Delete File have one too. `has_unsaved_changes` is
false while `discarded` is set. Otherwise it is true when `writing` is set or
the current revision is not `saved`.

- Opening an Image sets `saved` to its first revision, with or without an
  Annotation File. Shapes carried over by Keep Previous Annotation leave
  `saved` at `None`, because no file holds them.
- A successful write sets `saved` to the revision it wrote, even when the user
  has edited since.
- A failed write sets `saved` to `None` and clears `discarded`, even with no
  edit. Only a load, Delete File, or a later successful write makes the
  Document clean again.
- Delete File restarts the history at a new revision that is clean and has no
  undo steps.
- `writing` stays true while the writer has work in flight. Undo back to
  `saved` during a write therefore keeps unsaved changes, and Auto Save writes
  again.
- Discard in the unsaved-changes prompt sets `discarded` when the prompt comes
  from opening a folder or dropping an Image, where the Document can stay open
  afterward. It leaves `saved` as it was. The next edit, Undo, or failed write
  clears `discarded`. Every other prompt relies on the load that follows to
  replace the Document. If that load fails, the old Document keeps its unsaved
  changes.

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
  - A failed Save As stays unsaved, with or without an edit or Undo. A
    comparison calls it clean when the shown Annotation matches the last
    save, though the Save As target did not receive it.
  - Discard while opening a folder with no Images is clean while the edits
    are still shown. A comparison calls it unsaved, because the shown edits
    differ from the file.
  - Undo while Auto Save is writing must stay unsaved and write again, or the
    file keeps the step just undone. `undo_shape_edit` held a
    `not self._save_writer.is_busy` guard for this, and removing it still
    passed the whole test suite.
  - Loading normalizes the Annotation (configured Flags, Shape Flag defaults
    from `label_flags`) and may carry image data, so neither the Annotation
    as read nor an empty Annotation is a correct baseline.
  - `Shape` holds NumPy arrays and sets `eq=False`, so `==` compares Shapes
    by identity. A content comparison has to go through the hand-written
    `shapes_equal`.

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
