from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import TypeAlias


@dataclass(frozen=True)
class SaveTarget:
    path: str
    overwrite_confirmed: bool


@dataclass(frozen=True)
class Idle:
    pass


@dataclass(frozen=True)
class Failed:
    path: str
    error: str
    requests: int


@dataclass(frozen=True)
class Unsaved:
    failure: Failed | None


@dataclass(frozen=True)
class Saving:
    path: str
    failure: Failed | None


@dataclass(frozen=True)
class Saved:
    path: str


SaveStatus: TypeAlias = Idle | Unsaved | Saving | Saved | Failed


@dataclass(frozen=True)
class SaveState:
    target: SaveTarget | None = None
    status: SaveStatus = Idle()
    requests: int = 0


def save_failure(*, save_state: SaveState) -> Failed | None:
    match save_state.status:
        case Failed():
            return save_state.status
        case Unsaved(failure=failure) | Saving(failure=failure):
            return failure
        case Idle() | Saved():
            return None


def retry_path(*, save_state: SaveState) -> str | None:
    failure = save_failure(save_state=save_state)
    if failure is None or isinstance(save_state.status, Saving):
        return None
    return failure.path


def save_cleared(*, save_state: SaveState) -> SaveState:
    return dataclasses.replace(save_state, status=Idle())


def save_edited(*, save_state: SaveState) -> SaveState:
    return dataclasses.replace(
        save_state, status=Unsaved(failure=save_failure(save_state=save_state))
    )


def save_started(*, save_state: SaveState, path: str) -> SaveState:
    return dataclasses.replace(
        save_state,
        status=Saving(path=path, failure=save_failure(save_state=save_state)),
        requests=save_state.requests + 1,
    )


def save_succeeded(*, save_state: SaveState, path: str) -> SaveState:
    return dataclasses.replace(save_state, status=Saved(path=path))


def save_written(*, save_state: SaveState, request_number: int) -> SaveState:
    failure = save_failure(save_state=save_state)
    if failure is None or request_number <= failure.requests:
        return save_state
    match save_state.status:
        case Unsaved() | Saving():
            status = dataclasses.replace(save_state.status, failure=None)
            return dataclasses.replace(save_state, status=status)
        case Idle() | Saved() | Failed():
            return save_state


def save_failed(*, save_state: SaveState, path: str, error: str) -> SaveState:
    return dataclasses.replace(
        save_state,
        status=Failed(path=path, error=error, requests=save_state.requests),
    )
