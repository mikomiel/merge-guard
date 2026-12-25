"""How a merge executor reaches the gate that does the work.

:class:`GateOperations` is what an adapter offers. :class:`CheckedOperations` wraps
one adapter, checks what goes into it and what comes back, and adds nothing else.
It reads no forge and does not check the authority to write: the adapter does.
``docs/executor-operations.md`` has the contract. No command uses this module yet.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from .policy import Unusable, valid_sha

Record = Mapping[str, Any]

_REPOSITORY = re.compile(r"[a-z0-9]+(?:(?:-+|[.])[a-z0-9]+)*")


class GateOperations(Protocol):
    """The operations of one gate. ``repository`` is the key that the adapter knows."""

    def candidates(self, repository: str) -> Record: ...

    def inspect(self, repository: str, pull_request: int) -> Record: ...

    def consent_preserved(self, repository: str, pull_request: int, consented_head: str,
                          expected_head: str, expected_base: str) -> bool: ...

    def merge(self, repository: str, pull_request: int, expected_head: str,
              expected_base: str) -> Record: ...

    def refresh(self, repository: str, pull_request: int, expected_head: str,
                expected_base: str) -> Record: ...

    def mark_candidate(self, repository: str, pull_request: int, candidate: bool) -> Record: ...

    def queue_status(self, repository: str, descriptions: dict[int, tuple[str, str | None]],
                     published: dict[str, list[str]]) -> Record: ...


_OPERATIONS = sorted(name for name, member in vars(GateOperations).items()
                     if not name.startswith("_") and callable(member))


def _unusable_input(label: str) -> Unusable:
    # The value stays out of the text: it can come from an untrusted source.
    return Unusable(f"operations_input_unusable: {label}")


def _repository(value: Any) -> str:
    if not isinstance(value, str) or not _REPOSITORY.fullmatch(value):
        raise _unusable_input("repository")
    return value


def _number(value: Any) -> int:
    if type(value) is not int or value <= 0:
        raise _unusable_input("pull request")
    return value


def _sha(label: str, value: Any) -> str:
    if not isinstance(value, str) or not valid_sha(value.lower()):
        raise _unusable_input(label)
    return value.lower()


class CheckedOperations:
    """One adapter behind the input and answer checks. An adapter exception passes through."""

    def __init__(self, operations: GateOperations) -> None:
        self._members = {name: getattr(operations, name, None) for name in _OPERATIONS}
        absent = [name for name, member in self._members.items() if not callable(member)]
        if absent:
            raise Unusable(f"operations_incomplete: {', '.join(absent)}")

    def candidates(self, repository: str) -> Record:
        return self._record(GateOperations.candidates, _repository(repository))

    def inspect(self, repository: str, pull_request: int) -> Record:
        return self._record(GateOperations.inspect, _repository(repository), _number(pull_request))

    def consent_preserved(self, repository: str, pull_request: int, consented_head: str,
                          expected_head: str, expected_base: str) -> bool:
        answer = self._call(GateOperations.consent_preserved,
                            _repository(repository), _number(pull_request),
                            _sha("consented head", consented_head),
                            _sha("expected head", expected_head),
                            _sha("expected base", expected_base))
        return answer is True

    def merge(self, repository: str, pull_request: int, expected_head: str,
              expected_base: str) -> Record:
        return self._record(GateOperations.merge,
                            _repository(repository), _number(pull_request),
                            _sha("expected head", expected_head),
                            _sha("expected base", expected_base))

    def refresh(self, repository: str, pull_request: int, expected_head: str,
                expected_base: str) -> Record:
        return self._record(GateOperations.refresh,
                            _repository(repository), _number(pull_request),
                            _sha("expected head", expected_head),
                            _sha("expected base", expected_base))

    def mark_candidate(self, repository: str, pull_request: int, candidate: bool) -> Record:
        key, number = _repository(repository), _number(pull_request)
        if type(candidate) is not bool:
            raise _unusable_input("candidate")
        return self._record(GateOperations.mark_candidate, key, number, candidate)

    def queue_status(self, repository: str, descriptions: dict[int, tuple[str, str | None]],
                     published: dict[str, list[str]]) -> Record:
        key = _repository(repository)
        if not isinstance(descriptions, Mapping):
            raise _unusable_input("descriptions")
        for number in descriptions:
            _number(number)
        return self._record(GateOperations.queue_status, key, descriptions, published)

    def _call(self, declared: Callable[..., Any], *arguments: Any) -> Any:
        return self._members[declared.__name__](*arguments)

    def _record(self, declared: Callable[..., Any], *arguments: Any) -> Record:
        """The answer as a new dict. It has a real ``ok``, and a ``code`` when that is false.

        A write with an unreadable answer may have landed, so it is not a refusal.
        """
        answer = self._call(declared, *arguments)
        if isinstance(answer, Mapping):
            record = dict(answer)
            ok, code = record.get("ok"), record.get("code")
            if ok is True or (ok is False and isinstance(code, str) and code):
                return record
        raise Unusable(f"operations_answer_unusable: {declared.__name__}")
