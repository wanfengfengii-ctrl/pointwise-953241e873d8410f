import sqlite3
from collections import Counter
from dataclasses import asdict, dataclass

from source.recordings import Recording, RecordingStore
from source.scripts import ScriptStore
from source.units import BusinessError, identifier, identifier_list


@dataclass(frozen=True)
class WorkingEdition:
    edition_id: str
    script_id: str
    title: str


class WorkingEditionStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def get(self, edition_id: str) -> WorkingEdition:
        row = self.db.execute('SELECT * FROM editions WHERE edition_id = ?', (edition_id,)).fetchone()
        if row is None:
            raise BusinessError(404, 'edition_not_found', edition_id=edition_id)
        return WorkingEdition(**dict(row))

    def save(self, edition: WorkingEdition) -> WorkingEdition:
        identifier(edition.edition_id, 'edition_id')
        identifier(edition.script_id, 'script_id')
        if not isinstance(edition.title, str) or not edition.title.strip():
            raise BusinessError(400, 'invalid_edition_title')
        ScriptStore(self.db).get(edition.script_id)
        self.db.execute(
            'INSERT INTO editions VALUES (?, ?, ?) ON CONFLICT(edition_id) DO UPDATE '
            'SET script_id = excluded.script_id, title = excluded.title',
            (edition.edition_id, edition.script_id, edition.title),
        )
        return edition


@dataclass(frozen=True)
class ProofIssue:
    kind: str
    unit: str | None = None
    expected_unit: str | None = None
    recording_id: str | None = None


@dataclass(frozen=True)
class ProofResult:
    edition: WorkingEdition
    target: tuple[str, ...]
    recordings: tuple[Recording, ...]
    coverage: tuple[str, ...]
    total_ms: int
    issues: tuple[ProofIssue, ...]

    def to_payload(self) -> dict:
        return {
            **asdict(self.edition),
            'target': self.target,
            'recording_ids': [recording.recording_id for recording in self.recordings],
            'coverage': self.coverage,
            'total_ms': self.total_ms,
            'issues': [
                {key: value for key, value in asdict(issue).items() if value is not None}
                for issue in self.issues
            ],
        }


class ProofService:
    def __init__(self, db: sqlite3.Connection):
        self.editions = WorkingEditionStore(db)
        self.scripts = ScriptStore(db)
        self.recordings = RecordingStore(db)

    def check(self, edition_id: str, recording_ids) -> ProofResult:
        edition = self.editions.get(identifier(edition_id, 'edition_id'))
        recording_ids = identifier_list(recording_ids, 'recording_ids')
        target = self.scripts.get(edition.script_id).order.ids
        recordings = tuple(self.recordings.get(recording_id) for recording_id in recording_ids)
        coverage = tuple(unit for recording in recordings for unit in recording.units)
        local_coverage = tuple(
            unit for recording in recordings if recording.script_id == edition.script_id
            for unit in recording.units
        )
        issues = [
            ProofIssue('foreign_recording', recording_id=recording.recording_id)
            for recording in recordings if recording.script_id != edition.script_id
        ]
        counts = Counter(local_coverage)
        for unit in target:
            if counts[unit] == 0:
                issues.append(ProofIssue('missing', unit=unit))
            elif counts[unit] > 1:
                issues.append(ProofIssue('repeated', unit=unit))
        for actual, expected in zip(dict.fromkeys(local_coverage), (unit for unit in target if counts[unit])):
            if actual != expected:
                issues.append(ProofIssue('out_of_order', unit=actual, expected_unit=expected))
        return ProofResult(
            edition, target, recordings, coverage,
            sum(recording.duration_ms for recording in recordings), tuple(issues),
        )
