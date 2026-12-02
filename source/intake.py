import sqlite3

from source.recordings import Recording, RecordingStore
from source.scripts import ScriptStore
from source.units import BusinessError, identifier, identifier_list, required_fields


class RecordingIntake:
    def __init__(self, db: sqlite3.Connection):
        self.scripts = ScriptStore(db)
        self.recordings = RecordingStore(db)

    def register(self, payload: dict) -> Recording:
        required_fields(payload, 'script_id', 'recording_id', 'duration_ms', 'units', 'source')
        script_id = identifier(payload['script_id'], 'script_id')
        recording_id = identifier(payload['recording_id'], 'recording_id')
        duration = payload['duration_ms']
        if type(duration) is not int or not 0 < duration <= 2**63 - 1:
            raise BusinessError(400, 'invalid_duration_ms')
        source = payload['source']
        if not isinstance(source, str) or not source.strip() or any(
            0xD800 <= ord(character) <= 0xDFFF for character in source
        ):
            raise BusinessError(400, 'invalid_recording_source')
        units = identifier_list(payload['units'], 'units')
        self.scripts.get(script_id).order.recording_span(units)
        return self.recordings.insert(Recording(recording_id, script_id, duration, units, source))
