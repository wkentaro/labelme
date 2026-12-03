from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass
from typing import NewType

Revision = NewType("Revision", int)


@dataclass(frozen=True)
class History[T]:
    entries: tuple[tuple[Revision, T], ...]
    depth: int
    next_revision: Revision


def start_history[T](*, value: T, depth: int) -> History[T]:
    return History(
        entries=((Revision(0), value),),
        depth=max(depth, 1),
        next_revision=Revision(1),
    )


def history_value[T](*, history: History[T]) -> T:
    return history.entries[-1][1]


def history_revision[T](*, history: History[T]) -> Revision:
    return history.entries[-1][0]


def can_undo_history[T](*, history: History[T]) -> bool:
    return len(history.entries) > 1


def push_history[T](*, history: History[T], value: T) -> History[T]:
    entries = (*history.entries, (history.next_revision, value))
    return dataclasses.replace(
        history,
        entries=entries[-history.depth :],
        next_revision=Revision(history.next_revision + 1),
    )


def undo_history[T](*, history: History[T]) -> History[T]:
    if not can_undo_history(history=history):
        raise ValueError("nothing to undo")
    return dataclasses.replace(history, entries=history.entries[:-1])


def map_history[T](*, history: History[T], transform: Callable[[T], T]) -> History[T]:
    return dataclasses.replace(
        history,
        entries=tuple(
            (revision, transform(value)) for revision, value in history.entries
        ),
    )


def restart_history[T](*, history: History[T], value: T) -> History[T]:
    return dataclasses.replace(
        history,
        entries=((history.next_revision, value),),
        next_revision=Revision(history.next_revision + 1),
    )
