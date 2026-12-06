"""--resume --rerun-failures: which ended episodes a resumed run plays again (6 Dec 2026)."""

from __future__ import annotations

from neuroagent_schemas import ClinicalEpisode
from neuroagent_schemas.actions import RunFailed

from neuroagent.evaluation.benchmark import _environment_failure


def _ended(reason: str, message: str = "") -> ClinicalEpisode:
    return ClinicalEpisode(events=[RunFailed(turn=3, reason=reason, message=message)])


def test_environment_errors_always_rerun():
    assert _environment_failure(_ended("environment_error"))


def test_cost_cap_and_timeout_only_on_request():
    cap = _ended("budget_exhausted", "cost exceeded USD 15000.00")
    timeout = _ended("model_error", "APITimeoutError: Request timed out.")
    assert not _environment_failure(cap) and not _environment_failure(timeout)
    assert _environment_failure(cap, frozenset({"cost_cap"}))
    assert _environment_failure(timeout, frozenset({"timeout"}))
    assert not _environment_failure(timeout, frozenset({"cost_cap"}))


def test_model_failures_never_rerun():
    every = frozenset({"cost_cap", "timeout"})
    assert not _environment_failure(_ended("invalid_action", "too many invalid actions"), every)
    assert not _environment_failure(_ended("budget_exhausted", "turn budget"), every)
    assert not _environment_failure(_ended("model_error", "BadRequestError: 400"), every)
