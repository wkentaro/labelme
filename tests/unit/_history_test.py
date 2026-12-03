from __future__ import annotations

import pytest

from labelme._core._history import can_undo_history
from labelme._core._history import history_revision
from labelme._core._history import history_value
from labelme._core._history import push_history
from labelme._core._history import restart_history
from labelme._core._history import start_history
from labelme._core._history import undo_history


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
