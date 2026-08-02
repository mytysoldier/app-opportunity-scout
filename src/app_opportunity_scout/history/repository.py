"""Deterministic local storage for non-sensitive market snapshots."""

import json
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from app_opportunity_scout.domain.models import SnapshotV1


class HistoryStorageError(RuntimeError):
    """Raised when a snapshot cannot safely be saved or loaded."""


class HistoryRepository:
    """Store snapshots under SCOUT_DATA_DIR without any Git operations."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir

    def save(self, snapshot: SnapshotV1) -> Path:
        """Write a stable same-day snapshot, replacing a prior run for that date."""
        path = self._path_for(snapshot.snapshot_date)
        payload = _stable_snapshot(snapshot).model_dump(mode="json")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except OSError as error:
            raise HistoryStorageError("Unable to save history snapshot") from error
        return path

    def load_before(self, snapshot_date: date) -> tuple[SnapshotV1, ...]:
        """Load valid snapshots before a date, ordered oldest to newest."""
        snapshots_dir = self._data_dir / "snapshots"
        try:
            paths = sorted(snapshots_dir.glob("*/*.json"))
        except OSError as error:
            raise HistoryStorageError("Unable to read history snapshots") from error

        snapshots: list[SnapshotV1] = []
        for path in paths:
            try:
                snapshot = SnapshotV1.model_validate_json(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValidationError) as error:
                raise HistoryStorageError("Unable to read history snapshot") from error
            if snapshot.snapshot_date < snapshot_date:
                snapshots.append(snapshot)
        return tuple(sorted(snapshots, key=lambda snapshot: snapshot.snapshot_date))

    def _path_for(self, snapshot_date: date) -> Path:
        filename = f"{snapshot_date.isoformat()}.json"
        return self._data_dir / "snapshots" / str(snapshot_date.year) / filename


def _stable_snapshot(snapshot: SnapshotV1) -> SnapshotV1:
    return snapshot.model_copy(
        update={
            "source_results": tuple(
                sorted(snapshot.source_results, key=lambda result: result.source)
            ),
            "items": tuple(sorted(snapshot.items, key=lambda item: item.key)),
        }
    )
