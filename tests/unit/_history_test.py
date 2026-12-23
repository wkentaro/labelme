from __future__ import annotations

import pytest

from labelme._core import _history


def test_history_starts_at_its_value_with_nothing_to_undo() -> None:
    history = _history.start(value="loaded", depth=10)

    assert _history.value(history=history) == "loaded"
    assert not _history.can_undo(history=history)


def test_history_undo_returns_to_the_previous_value_and_revision() -> None:
    loaded = _history.start(value="loaded", depth=10)

    history = _history.undo(history=_history.push(history=loaded, value="edited"))

    assert _history.value(history=history) == "loaded"
    assert _history.revision(history=history) == _history.revision(history=loaded)


def test_history_never_reuses_an_undone_revision() -> None:
    edited = _history.push(
        history=_history.start(value="loaded", depth=10), value="edited"
    )

    redone = _history.push(history=_history.undo(history=edited), value="edited")

    assert _history.value(history=redone) == _history.value(history=edited)
    assert _history.revision(history=redone) != _history.revision(history=edited)


def test_history_keeps_depth_entries_with_the_current_one() -> None:
    history = _history.start(value=0, depth=3)
    for value in range(1, 6):
        history = _history.push(history=history, value=value)

    undone = [_history.value(history=history)]
    while _history.can_undo(history=history):
        history = _history.undo(history=history)
        undone.append(_history.value(history=history))

    assert undone == [5, 4, 3]


def test_history_without_a_limit_keeps_every_entry() -> None:
    history = _history.start(value=0, depth=None)
    for value in range(1, 50):
        history = _history.push(history=history, value=value)

    while _history.can_undo(history=history):
        history = _history.undo(history=history)

    assert _history.value(history=history) == 0
    assert len(history.entries) == 1


@pytest.mark.parametrize("depth", [0, 1])
def test_history_without_depth_keeps_only_the_current_value(*, depth: int) -> None:
    history = _history.push(
        history=_history.start(value="loaded", depth=depth), value="edited"
    )

    assert _history.value(history=history) == "edited"
    assert not _history.can_undo(history=history)


def test_history_restart_drops_the_undo_steps_under_a_new_revision() -> None:
    edited = _history.push(
        history=_history.start(value="loaded", depth=10), value="edited"
    )

    restarted = _history.restart(history=edited, value="emptied")

    assert _history.value(history=restarted) == "emptied"
    assert not _history.can_undo(history=restarted)
    assert _history.revision(history=restarted) not in (
        _history.revision(history=edited),
        _history.revision(history=_history.undo(history=edited)),
    )


def test_history_undo_without_a_step_raises() -> None:
    with pytest.raises(ValueError, match="nothing to undo"):
        _history.undo(history=_history.start(value="loaded", depth=10))
