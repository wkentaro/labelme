from __future__ import annotations

from labelme._core._save_state import Failed
from labelme._core._save_state import Idle
from labelme._core._save_state import Saved
from labelme._core._save_state import SaveState
from labelme._core._save_state import SaveTarget
from labelme._core._save_state import Saving
from labelme._core._save_state import Unsaved


def test_a_new_save_state_is_idle_with_no_target_or_retry() -> None:
    state = SaveState()

    assert state == SaveState(target=None, status=Idle())
    assert state.retry_path is None


def test_a_failed_write_offers_retry_at_its_path() -> None:
    state = SaveState().saving(path="a.json").failed(path="a.json", error="denied")

    assert state.status == Failed(path="a.json", error="denied", requests=1)
    assert state.retry_path == "a.json"


def test_retry_hides_while_saving_and_returns_with_a_later_edit() -> None:
    failed = SaveState().failed(path="a.json", error="denied")

    saving = failed.saving(path="a.json")
    edited = saving.edited()

    assert saving.retry_path is None
    assert edited.status == Unsaved(
        failure=Failed(path="a.json", error="denied", requests=0)
    )
    assert edited.retry_path == "a.json"


def test_a_successful_write_resolves_the_failure() -> None:
    state = SaveState().failed(path="a.json", error="denied").saving(path="b.json")

    saved = state.saved(path="b.json")

    assert saved.status == Saved(path="b.json")
    assert saved.edited().retry_path is None


def test_clearing_drops_the_failure_and_keeps_the_target() -> None:
    target = SaveTarget(path="a.json", overwrite_confirmed=True)
    state = SaveState(target=target).failed(path="a.json", error="denied")

    cleared = state.cleared()

    assert cleared == SaveState(target=target, status=Idle())
    assert cleared.edited().retry_path is None


def test_an_edit_without_a_failure_offers_no_retry() -> None:
    state = SaveState().saving(path="a.json").edited()

    assert state.status == Unsaved(failure=None)
    assert state.retry_path is None
    assert state.saving(path="a.json").status == Saving(path="a.json", failure=None)


def test_retry_writes_where_the_save_failed_not_the_default_target() -> None:
    target = SaveTarget(path="a.json", overwrite_confirmed=False)

    state = SaveState(target=target).failed(path="b.json", error="denied")

    assert state.retry_path == "b.json"
    assert state.edited().retry_path == "b.json"


def test_only_a_write_requested_after_the_failure_resolves_it() -> None:
    before = SaveState().saving(path="a.json")
    failed = before.failed(path="a.json", error="denied").edited()
    after = failed.saving(path="a.json").edited()

    assert failed.wrote(request_number=before.requests) == failed
    assert after.wrote(request_number=before.requests) == after
    assert after.wrote(request_number=after.requests).status == Unsaved(failure=None)


def test_a_write_resolves_the_failure_while_another_write_is_saving() -> None:
    retry = SaveState().failed(path="a.json", error="denied").saving(path="a.json")
    queued = retry.saving(path="a.json")

    resolved = queued.wrote(request_number=retry.requests)

    assert resolved.status == Saving(path="a.json", failure=None)
    assert resolved.edited().retry_path is None
