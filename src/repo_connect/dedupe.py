"""File-backed event-id deduplication for receivers."""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path


class DedupeError(RuntimeError):
    """Raised when dedupe state cannot be loaded or written."""


class FileDedupeStore:
    """Track seen event ids in a JSON file with optional TTL expiry."""

    def __init__(
        self,
        path: str | Path,
        *,
        ttl_seconds: float | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if ttl_seconds is not None and ttl_seconds < 0:
            raise DedupeError("ttl_seconds must be >= 0")
        self._path = Path(path)
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._seen: dict[str, float] = self._load()

    def _load(self) -> dict[str, float]:
        if not self._path.exists():
            return {}
        try:
            raw = self._path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError) as exc:
            raise DedupeError(f"cannot read dedupe state {self._path}: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("seen"), dict):
            raise DedupeError(f"invalid dedupe state format in {self._path}")
        seen: dict[str, float] = {}
        for event_id, timestamp in data["seen"].items():
            if not isinstance(event_id, str) or not isinstance(timestamp, (int, float)):
                raise DedupeError(f"invalid dedupe entry in {self._path}")
            seen[event_id] = float(timestamp)
        return seen

    def _prune(self) -> None:
        if self._ttl_seconds is None:
            return
        cutoff = self._clock() - self._ttl_seconds
        self._seen = {
            event_id: timestamp
            for event_id, timestamp in self._seen.items()
            if timestamp >= cutoff
        }

    def _save(self) -> None:
        parent = self._path.parent
        try:
            if parent != Path(".") and not parent.exists():
                parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".repo-connect-dedupe-", suffix=".tmp", dir=str(parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump({"version": 1, "seen": self._seen}, handle, sort_keys=True)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, self._path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except OSError as exc:
            raise DedupeError(f"cannot write dedupe state {self._path}: {exc}") from exc

    @staticmethod
    def _validate_event_id(event_id: str) -> None:
        if not isinstance(event_id, str) or not event_id:
            raise DedupeError("event id must be a non-empty string")

    def is_seen(self, event_id: str) -> bool:
        self._validate_event_id(event_id)
        self._prune()
        return event_id in self._seen

    def mark(self, event_id: str) -> None:
        self._validate_event_id(event_id)
        self._prune()
        self._seen[event_id] = self._clock()
        self._save()

    def check_and_mark(self, event_id: str) -> bool:
        """Return True and record the id if new; return False if duplicate."""
        self._validate_event_id(event_id)
        self._prune()
        if event_id in self._seen:
            return False
        self._seen[event_id] = self._clock()
        self._save()
        return True

    def seen_ids(self) -> tuple[str, ...]:
        self._prune()
        return tuple(sorted(self._seen))
