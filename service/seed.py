import json
from dataclasses import dataclass
from pathlib import Path

from edit.proof import WorkingEdition, WorkingEditionStore
from edit.releases import ReleaseService
from service.databases import EditorDatabase
from source.intake import RecordingIntake
from source.scripts import ScriptStore


_SAMPLE_PATH = Path(__file__).resolve().parents[1] / 'samples' / 'workday.json'


@dataclass(frozen=True)
class SampleLoadResult:
    sample_id: str
    releases: dict[str, str]
    installed: bool


def load_workday_sample(editor: EditorDatabase) -> SampleLoadResult:
    with _SAMPLE_PATH.open(encoding='utf-8') as stream:
        sample = json.load(stream)
    sample_id = sample['sample_id']
    with editor.write() as db:
        previous = db.execute('SELECT release_ids FROM samples WHERE sample_id = ?', (sample_id,)).fetchone()
        if previous is not None:
            return SampleLoadResult(sample_id, json.loads(previous['release_ids']), False)
        script = sample['script']
        ScriptStore(db).register(script['script_id'], script['units'])
        intake = RecordingIntake(db)
        for recording in sample['recordings']:
            intake.register({'script_id': script['script_id'], **recording})
        editions = WorkingEditionStore(db)
        for edition in sample['editions']:
            editions.save(WorkingEdition(edition['edition_id'], script['script_id'], edition['title']))
        releases = ReleaseService(db)
        released = {}
        for edition_id, ids in sample['releases'].items():
            released[edition_id] = releases.freeze(edition_id, ids).release_id
        db.execute('INSERT INTO samples VALUES (?, ?)', (sample_id, json.dumps(released)))
        return SampleLoadResult(sample_id, released, True)
