# Core state types hold fields; module functions change them

A state type in `labelme/_core` is a frozen dataclass that holds fields only.
Each read and each transition is a module-level function with keyword-only
arguments that takes the instance and returns a value or a new instance, as in
Elm or Effect. For example, `undo_document(document=...)` returns the Document
after Undo, `with_vertex_moved(shape=..., i=..., pos=...)` returns the moved
Shape, and `save_started(save_state=..., path=...)` returns the next
SaveState. `Document`, `History`, `SaveState`, and `Shape` follow it, as the
geometry functions such as `nearest_vertex_index` and `image_extent` already
did.

## Considered options

- **Methods on the dataclass** (rejected). `Document`, `History`, `SaveState`,
  and `Shape` had methods until PR #3219, while the geometry code was already
  functions, so `_core` had two call styles for the same kind of code. One
  style lets a reader find every transition of a type as the functions in its
  module, and keyword-only arguments name each input at the call site.

## Consequences

- A dataclass may keep `__post_init__` to validate or normalize its fields.
  `Shape` uses it to check `shape_type` and to make its numpy arrays
  read-only.
- `MaskLogits` (`labelme/_core/_automation/_mask_logits.py`) still has methods
  and is the one known exception. New code should not copy it.
- Because a function returns a new instance, callers replace their reference,
  such as `self._document = undo_document(document=self._document)`. Nothing
  changes a state value in place.
