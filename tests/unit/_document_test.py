from __future__ import annotations

import pytest

from labelme._core._document import History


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
