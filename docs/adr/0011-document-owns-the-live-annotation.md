# The Document owns the live Annotation, and unsaved changes follow the save point

The open Image's Annotation and its undo history live in one Qt-free, frozen
`Document` (`labelme/_core/_document.py`). The canvas, Shape List, and Flags
dock render the Document's current Annotation and report each finished edit.
The window applies the edit, replaces its Document, and shows the unsaved
changes in the title and the Save action. The widgets do not hold the
Annotation.

Unsaved changes follow a save point, the revision Labelme counts as clean.
Labelme never compares Annotation contents to decide them. This is the
clean-state rule of Qt's `QUndoStack` (`setClean`) and AppKit's `NSDocument`
change count.

## The rule

Each entry in the undo history carries a `Revision`. Revisions only grow, so
an undone revision is never reused. Three `Document` fields decide unsaved
changes:

- `saved` is the save point, or `None` when no revision is clean.
- `writing` is true while the writer has work in flight.
- `discarded` is set by a Discard.

`_document.has_unsaved_changes` is false while `discarded` is set. Otherwise it is true
when `writing` is set or the current revision is not `saved`.

The functions in `labelme/_core/_document.py` change these fields:

- `_document.apply` pushes a new revision and clears `discarded`. For an
  Annotation equal to the current one it returns the Document unchanged.
- `_document.undo` drops the newest revision and clears `discarded`. Undo back
  to `saved` while `writing` is set keeps unsaved changes, so Auto Save writes
  again.
- `_document.write_succeeded` sets `saved` to the revision it wrote, even when the user
  has edited since.
- `_document.write_failed` sets `saved` to `None` and clears `discarded`, even with no
  edit. No Undo returns to a clean revision after that.
- `_document.restart`, used by Delete File, restarts the history at a new
  revision with no undo steps and sets `saved` to it.
- `_document.discard` sets `discarded` and leaves `saved` as it was.
- `_document.start_write` and `_document.writes_settled` set and clear `writing`.

The window builds a new `Document` when it opens an Image. `saved` starts at
the first revision, with or without an Annotation File, or at `None` when Keep
Previous Annotation carries Shapes over, because no file holds them.

Toggling an image Flag is an undo step. Hiding or showing a Shape is
not. The window keeps the hidden Shapes as a set of `ShapeId`s outside the
history.

## Considered options

- **Compare the live Annotation with what was saved** (rejected). On `main`
  at `61175c61`, every edit set a dirty flag. Undo cleared it when no write
  was in flight and the canvas Shapes, the Flags dock, and the save
  destination matched a `FileContents` copy recorded at load, at Delete
  File, and at each successful write. Each case below needs a rule of its
  own under a comparison:

  - Moving a Shape and moving it back by hand stays unsaved, as in Qt and
    AppKit. A comparison calls it clean.
  - A failed save stays unsaved, and Undo does not make it clean. The old
    design never set the dirty flag on a failed save, so a failed save with no
    edit left the title and Save action clean. After an edit, a failed Save As
    over the Annotation File it last loaded or saved, and Undo, the old
    design was clean.
  - After an edit, a failed Save As to a new path, and Undo, a comparison of
    contents alone calls the Document clean, though the new path never
    received the Annotation. The old design added the save-destination check
    for this case.
  - A Discard that leaves the edits shown is clean. A comparison calls it
    unsaved, because the shown edits differ from the file.
  - Undo while Auto Save is writing must stay unsaved and write again, or the
    file keeps the step just undone. The old design needed the in-flight
    check for this case.
  - Loading normalizes the Annotation (configured Flags, Shape Flag defaults
    from `label_flags`) and may carry image data, so neither the Annotation
    as read nor an empty Annotation is a correct baseline.
  - `Shape` holds NumPy arrays and sets `eq=False`, so `==` compares Shapes
    by identity. A content comparison has to go through the hand-written
    `_shape.equal`.

  A revision mark answers each case from one rule. The tests in
  `tests/unit/_document_test.py` and the e2e tests in
  `tests/e2e/unsaved_changes_test.py`, `save_error_handling_test.py`, and
  `background_save_test.py` pin them.

- **Keep the widgets as the source of truth** (rejected). ADR 0002 deferred
  making the Annotation the live aggregate root. Keeping the widgets in charge
  needed a backup copy of the Shapes for undo and a separate saved copy for
  unsaved changes, and image Flag toggles had no undo.

## Consequences

- Labelme asks about unsaved changes only once it has read the next Image,
  right before it replaces or closes the Document, so a Discard always ends
  with the Document gone.
- A Document whose Annotation matches the file by content can still have
  unsaved changes. Moving a Shape back by hand is an edit. Undo returns to the
  save point only while that revision is still in the undo history.
- Every change that should be undoable goes through `_document.apply`. A
  widget that changes the Annotation on its own bypasses both undo and unsaved
  changes.
- Because `Shape` is a frozen value with a `ShapeId`, history entries share
  every Shape an edit did not touch.
- Content comparison remains in one place only: `_document.apply` uses it to
  drop an edit that changes nothing. It never decides unsaved changes.
