import json
import sqlite3
from dataclasses import dataclass

from source.units import BusinessError


@dataclass(frozen=True)
class Recording:
    recording_id: str
    script_id: str
    duration_ms: int
    units: tuple[str, ...]
    source: str

    @classmethod
    def from_payload(cls, data: dict) -> 'Recording':
        return cls(
            data['recording_id'], data['script_id'], data['duration_ms'],
            tuple(data['units']), data['source'],
        )


class RecordingStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def get(self, recording_id: str) -> Recording:
        row = self.db.execute(
            'SELECT * FROM recordings WHERE recording_id = ?', (recording_id,),
        ).fetchone()
        if row is None:
            raise BusinessError(404, 'recording_not_found', recording_id=recording_id)
        return Recording.from_payload({**dict(row), 'units': json.loads(row['units'])})

    def insert(self, recording: Recording) -> Recording:
        inserted = self.db.execute(
            'INSERT INTO recordings VALUES (?, ?, ?, ?, ?) ON CONFLICT(recording_id) DO NOTHING',
            (recording.recording_id, recording.script_id, recording.duration_ms,
             json.dumps(recording.units, ensure_ascii=False), recording.source),
        )
        if not inserted.rowcount:
            raise BusinessError(409, 'recording_exists', recording_id=recording.recording_id)
        return recording
