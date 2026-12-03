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

    @property
    def failure(self) -> Failed | None:
        match self.status:
            case Failed():
                return self.status
            case Unsaved(failure=failure) | Saving(failure=failure):
                return failure
            case Idle() | Saved():
                return None

    @property
    def retry_path(self) -> str | None:
        failure = self.failure
        if failure is None or isinstance(self.status, Saving):
            return None
        return failure.path

    def cleared(self) -> SaveState:
        return dataclasses.replace(self, status=Idle())

    def edited(self) -> SaveState:
        return dataclasses.replace(self, status=Unsaved(failure=self.failure))

    def saving(self, *, path: str) -> SaveState:
        return dataclasses.replace(
            self,
            status=Saving(path=path, failure=self.failure),
            requests=self.requests + 1,
        )

    def saved(self, *, path: str) -> SaveState:
        return dataclasses.replace(self, status=Saved(path=path))

    def wrote(self, *, request_number: int) -> SaveState:
        failure = self.failure
        if failure is None or request_number <= failure.requests:
            return self
        match self.status:
            case Unsaved() | Saving():
                return dataclasses.replace(
                    self, status=dataclasses.replace(self.status, failure=None)
                )
            case Idle() | Saved() | Failed():
                return self

    def failed(self, *, path: str, error: str) -> SaveState:
        return dataclasses.replace(
            self,
            status=Failed(path=path, error=error, requests=self.requests),
        )
