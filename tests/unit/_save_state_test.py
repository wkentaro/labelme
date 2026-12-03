from __future__ import annotations

from labelme._core import _save_state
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
    assert _save_state.retry_path(save_state=state) is None


def test_a_failed_write_offers_retry_at_its_path() -> None:
    state = _save_state.failed(
        save_state=_save_state.started(save_state=SaveState(), path="a.json"),
        path="a.json",
        error="denied",
    )

    assert state.status == Failed(path="a.json", error="denied", requests=1)
    assert _save_state.retry_path(save_state=state) == "a.json"


def test_retry_hides_while_saving_and_returns_with_a_later_edit() -> None:
    failed = _save_state.failed(save_state=SaveState(), path="a.json", error="denied")

    saving = _save_state.started(save_state=failed, path="a.json")
    edited = _save_state.edited(save_state=saving)

    assert _save_state.retry_path(save_state=saving) is None
    assert edited.status == Unsaved(
        failure=Failed(path="a.json", error="denied", requests=0)
    )
    assert _save_state.retry_path(save_state=edited) == "a.json"


def test_a_successful_write_resolves_the_failure() -> None:
    state = _save_state.started(
        save_state=_save_state.failed(
            save_state=SaveState(), path="a.json", error="denied"
        ),
        path="b.json",
    )

    saved = _save_state.succeeded(save_state=state, path="b.json")

    assert saved.status == Saved(path="b.json")
    assert (
        _save_state.retry_path(save_state=_save_state.edited(save_state=saved)) is None
    )


def test_clearing_drops_the_failure_and_keeps_the_target() -> None:
    target = SaveTarget(path="a.json", overwrite_confirmed=True)
    state = _save_state.failed(
        save_state=SaveState(target=target), path="a.json", error="denied"
    )

    cleared = _save_state.cleared(save_state=state)

    assert cleared == SaveState(target=target, status=Idle())
    assert (
        _save_state.retry_path(save_state=_save_state.edited(save_state=cleared))
        is None
    )


def test_an_edit_without_a_failure_offers_no_retry() -> None:
    state = _save_state.edited(
        save_state=_save_state.started(save_state=SaveState(), path="a.json")
    )

    assert state.status == Unsaved(failure=None)
    assert _save_state.retry_path(save_state=state) is None
    assert _save_state.started(save_state=state, path="a.json").status == Saving(
        path="a.json", failure=None
    )


def test_retry_writes_where_the_save_failed_not_the_default_target() -> None:
    target = SaveTarget(path="a.json", overwrite_confirmed=False)

    state = _save_state.failed(
        save_state=SaveState(target=target), path="b.json", error="denied"
    )

    assert _save_state.retry_path(save_state=state) == "b.json"
    assert (
        _save_state.retry_path(save_state=_save_state.edited(save_state=state))
        == "b.json"
    )


def test_only_a_write_requested_after_the_failure_resolves_it() -> None:
    before = _save_state.started(save_state=SaveState(), path="a.json")
    failed = _save_state.edited(
        save_state=_save_state.failed(save_state=before, path="a.json", error="denied")
    )
    after = _save_state.edited(
        save_state=_save_state.started(save_state=failed, path="a.json")
    )

    assert (
        _save_state.written(save_state=failed, request_number=before.requests) == failed
    )
    assert (
        _save_state.written(save_state=after, request_number=before.requests) == after
    )
    assert _save_state.written(
        save_state=after, request_number=after.requests
    ).status == Unsaved(failure=None)


def test_a_write_resolves_the_failure_while_another_write_is_saving() -> None:
    retry = _save_state.started(
        save_state=_save_state.failed(
            save_state=SaveState(), path="a.json", error="denied"
        ),
        path="a.json",
    )
    queued = _save_state.started(save_state=retry, path="a.json")

    resolved = _save_state.written(save_state=queued, request_number=retry.requests)

    assert resolved.status == Saving(path="a.json", failure=None)
    assert (
        _save_state.retry_path(save_state=_save_state.edited(save_state=resolved))
        is None
    )
