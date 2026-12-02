import json
import sqlite3
from dataclasses import asdict, dataclass

from source.recordings import Recording


@dataclass(frozen=True)
class QueueCommitment:
    number: int
    release_id: str
    edition_id: str
    recording: Recording
    start: int
    end: int
    correction_id: str | None


class PlaybackQueue:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def commit(
        self, show_id: str, release_id: str, edition_id: str, recording: Recording,
        start: int, correction_id: str | None,
    ) -> QueueCommitment:
        next_number = self.db.execute(
            'SELECT COALESCE(MAX(number), 0) + 1 FROM queue WHERE show_id = ?', (show_id,),
        ).fetchone()[0]
        end = start + len(recording.units)
        self.db.execute(
            'INSERT INTO queue (show_id, number, release_id, edition_id, recording, start, end, correction_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (show_id, next_number, release_id, edition_id, json.dumps(asdict(recording), ensure_ascii=False),
             start, end, correction_id),
        )
        return QueueCommitment(next_number, release_id, edition_id, recording, start, end, correction_id)

    def head(self, show_id: str) -> QueueCommitment | None:
        row = self.db.execute(
            'SELECT * FROM queue WHERE show_id = ? AND fulfilled = 0 ORDER BY number LIMIT 1', (show_id,),
        ).fetchone()
        return None if row is None else self._commitment(row)

    def fulfill(self, show_id: str, number: int) -> None:
        updated = self.db.execute(
            'UPDATE queue SET fulfilled = 1 WHERE show_id = ? AND number = ? AND fulfilled = 0',
            (show_id, number),
        )
        if not updated.rowcount:
            raise RuntimeError('排播承诺已兑现或不存在')

    def committed_frontier(self, show_id: str) -> int:
        return self.db.execute(
            'SELECT COALESCE(MAX(end), 0) FROM queue WHERE show_id = ?', (show_id,),
        ).fetchone()[0]

    def list_pending(self, show_id: str) -> tuple[QueueCommitment, ...]:
        rows = self.db.execute(
            'SELECT * FROM queue WHERE show_id = ? AND fulfilled = 0 ORDER BY number', (show_id,),
        )
        return tuple(self._commitment(row) for row in rows)

    @staticmethod
    def _commitment(row: sqlite3.Row) -> QueueCommitment:
        return QueueCommitment(
            row['number'], row['release_id'], row['edition_id'],
            Recording.from_payload(json.loads(row['recording'])),
            row['start'], row['end'], row['correction_id'],
        )
