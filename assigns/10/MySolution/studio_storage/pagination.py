"""Paginate immutable snapshots and bind every cursor to an owner and resource."""

from dataclasses import dataclass, field
from threading import Lock
from time import monotonic
from uuid import uuid4

from .errors import invalid_request

type Scope = tuple[str | None, str]


@dataclass(frozen=True, slots=True)
class SnapshotLimits:
    ttl: int = 600
    per_owner: int = 4
    total: int = 16


@dataclass(eq=False, slots=True)
class _Snapshot[Record]:
    scope: Scope
    items: tuple[Record, ...]
    created_at: float
    tokens: dict[tuple[int, int], str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Cursor[Record]:
    snapshot: _Snapshot[Record]
    size: int
    offset: int


class Paginator[Record]:
    def __init__(self, limits: SnapshotLimits | None = None) -> None:
        self._limits = limits
        self._lock = Lock()
        self._latest: dict[Scope, _Snapshot[Record]] = {}
        self._snapshots: dict[_Snapshot[Record], None] = {}
        self._cursors: dict[str, _Cursor[Record]] = {}

    def first_page(
        self, scope: Scope, items: tuple[Record, ...], size: int,
    ) -> tuple[tuple[Record, ...], str | None]:
        if len(items) <= size:
            return items, None
        with self._lock:
            now = monotonic()
            if self._limits is None:
                # Retain the original Assign09 behavior for the in-memory baseline.
                snapshot = self._latest.get(scope)
                if snapshot is None or snapshot.items != items:
                    snapshot = _Snapshot(scope, items, now)
                    self._latest[scope] = snapshot
            else:
                self._expire(now, self._limits)
                owner = scope[0]
                owned = [snapshot for snapshot in self._snapshots if snapshot.scope[0] == owner]
                if len(owned) >= self._limits.per_owner:
                    self._evict(owned[0])
                if len(self._snapshots) >= self._limits.total:
                    self._evict(next(iter(self._snapshots)))
                snapshot = _Snapshot(scope, items, now)
                self._snapshots[snapshot] = None
            return self._page(snapshot, size, 0)

    def continue_page(
        self, scope: Scope, token: str, size: int | None,
    ) -> tuple[tuple[Record, ...], str | None]:
        with self._lock:
            if self._limits is not None:
                self._expire(monotonic(), self._limits)
            cursor = self._cursors.get(token)
            if cursor is None or cursor.snapshot.scope != scope:
                raise invalid_request("cursor is unknown for this resource.")
            if size is not None and size != cursor.size:
                raise invalid_request("limit must match the cursor's original page size.")
            return self._page(cursor.snapshot, cursor.size, cursor.offset)

    def _expire(self, now: float, limits: SnapshotLimits) -> None:
        for snapshot in tuple(self._snapshots):
            if now - snapshot.created_at < limits.ttl:
                break
            self._evict(snapshot)

    def _evict(self, snapshot: _Snapshot[Record]) -> None:
        del self._snapshots[snapshot]
        for token in snapshot.tokens.values():
            del self._cursors[token]

    def _page(
        self, snapshot: _Snapshot[Record], size: int, offset: int,
    ) -> tuple[tuple[Record, ...], str | None]:
        end = offset + size
        items = snapshot.items[offset:end]
        if end >= len(snapshot.items):
            return items, None

        position = (size, end)
        token = snapshot.tokens.get(position)
        if token is None:
            token = uuid4().hex
            self._cursors[token] = _Cursor(snapshot, size, end)
            snapshot.tokens[position] = token
        return items, token
