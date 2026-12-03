# Core state types hold fields; module functions change them

`Document`, `History`, `SaveState`, and `Shape` in `labelme/_core` are frozen
dataclasses that hold fields only. Each read and each transition is a
module-level function with keyword-only arguments that takes the instance and
returns a value or a new instance, as in Elm or Effect. For example,
`undo_document(document=...)` returns the Document after Undo,
`with_vertex_moved(shape=..., i=..., pos=...)` returns the moved Shape, and
`save_started(save_state=..., path=...)` returns the next SaveState.
`Annotation` and `SaveRequest` already held fields only, and the geometry
functions such as `nearest_vertex_index` and `image_extent` were already
functions. New state types in `_core` follow the same rule.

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
- Three types in `labelme/_core/_automation` do not follow it yet.
  `MaskLogits` has methods and fills a cache in place, `AiAssistSession` is a
  plain class with a `propose_shapes` method, and `Detection` is a mutable
  dataclass. New code should not copy them.
- A function returns the resulting value, the same instance when nothing
  changes, so callers always replace their reference,
  such as `self._document = undo_document(document=self._document)`. Nothing
  changes these values in place.
