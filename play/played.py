import json
import sqlite3
from dataclasses import asdict, dataclass

from play.queue import QueueCommitment
from source.recordings import Recording


@dataclass(frozen=True)
class PlayedSegment:
    sequence: int
    queue_number: int
    release_id: str
    edition_id: str
    recording: Recording
    start: int
    end: int
    correction_id: str | None


class PlayedLedger:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def append(self, show_id: str, commitment: QueueCommitment) -> PlayedSegment:
        sequence = self.db.execute(
            'SELECT COALESCE(MAX(sequence), 0) + 1 FROM played WHERE show_id = ?', (show_id,),
        ).fetchone()[0]
        self.db.execute(
            'INSERT INTO played VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (show_id, sequence, commitment.number, commitment.release_id, commitment.edition_id,
             json.dumps(asdict(commitment.recording), ensure_ascii=False),
             commitment.start, commitment.end, commitment.correction_id),
        )
        return PlayedSegment(
            sequence, commitment.number, commitment.release_id, commitment.edition_id,
            commitment.recording, commitment.start, commitment.end, commitment.correction_id,
        )

    def list_for_show(self, show_id: str) -> tuple[PlayedSegment, ...]:
        rows = self.db.execute('SELECT * FROM played WHERE show_id = ? ORDER BY sequence', (show_id,))
        return tuple(self._segment(row) for row in rows)

    def find_correction_fact(self, show_id: str, request_id: str, release_id: str) -> PlayedSegment | None:
        row = self.db.execute(
            'SELECT * FROM played WHERE show_id = ? AND correction_id = ? AND release_id = ? '
            'ORDER BY sequence LIMIT 1', (show_id, request_id, release_id),
        ).fetchone()
        return None if row is None else self._segment(row)

    @staticmethod
    def _segment(row: sqlite3.Row) -> PlayedSegment:
        return PlayedSegment(
            row['sequence'], row['queue_number'], row['release_id'], row['edition_id'],
            Recording.from_payload(json.loads(row['recording'])), row['start'], row['end'], row['correction_id'],
        )
