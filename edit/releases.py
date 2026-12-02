import json
import sqlite3
from dataclasses import asdict, dataclass

from edit.proof import ProofService
from source.recordings import Recording
from source.units import BusinessError, identifier


@dataclass(frozen=True)
class FrozenRelease:
    release_id: str
    edition_id: str
    script_id: str
    title: str
    units: tuple[str, ...]
    recordings: tuple[Recording, ...]
    total_ms: int

    @classmethod
    def from_payload(cls, payload: dict) -> 'FrozenRelease':
        return cls(
            payload['release_id'], payload['edition_id'], payload['script_id'], payload['title'],
            tuple(payload['units']), tuple(Recording.from_payload(item) for item in payload['recordings']),
            payload['total_ms'],
        )

    def recordings_by_start(self) -> dict[int, Recording]:
        by_start = {}
        position = 0
        for recording in self.recordings:
            by_start[position] = recording
            position += len(recording.units)
        return by_start


class ReleaseService:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.proofs = ProofService(db)

    def freeze(self, edition_id: str, recording_ids) -> FrozenRelease:
        proof = self.proofs.check(edition_id, recording_ids)
        if proof.issues:
            raise BusinessError(422, 'proof_failed', proof=proof.to_payload())
        serial = self.db.execute('SELECT COALESCE(MAX(serial), 0) + 1 FROM releases').fetchone()[0]
        release = FrozenRelease(
            f'r-{serial}', proof.edition.edition_id, proof.edition.script_id, proof.edition.title,
            proof.target, proof.recordings, proof.total_ms,
        )
        self.db.execute(
            'INSERT INTO releases VALUES (?, ?, ?)',
            (serial, release.release_id, json.dumps(asdict(release), ensure_ascii=False)),
        )
        return release

    def get(self, release_id: str) -> FrozenRelease:
        release_id = identifier(release_id, 'release_id')
        row = self.db.execute('SELECT snapshot FROM releases WHERE release_id = ?', (release_id,)).fetchone()
        if row is None:
            raise BusinessError(404, 'release_not_found', release_id=release_id)
        return FrozenRelease.from_payload(json.loads(row['snapshot']))
