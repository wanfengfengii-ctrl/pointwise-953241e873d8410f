import json
from dataclasses import asdict, dataclass

from play.played import PlayedLedger
from play.queue import PlaybackQueue
from play.splice import SpliceCoordinator
from service.databases import PlaybackDatabase
from show.lifecycle import SessionStore
from source.units import BusinessError, identifier


@dataclass(frozen=True)
class AdvanceCommand:
    operation_id: str
    action: str


@dataclass(frozen=True)
class AdvanceResult:
    show_id: str
    operation_id: str
    action: str
    segment: dict


class PlaybackAdvancer:
    def __init__(self, database: PlaybackDatabase, rendezvous=None):
        self.database = database
        self.rendezvous = rendezvous

    def advance(self, show_id: str, command: AdvanceCommand) -> AdvanceResult:
        operation_id = identifier(command.operation_id, 'operation_id')
        if command.action not in ('queue', 'play'):
            raise BusinessError(400, 'invalid_playback_action')
        with self.database.write() as db:
            sessions = SessionStore(db)
            show = sessions.get(show_id)
            saved = db.execute(
                'SELECT action, result FROM playback_operations WHERE show_id = ? AND operation_id = ?',
                (show_id, operation_id),
            ).fetchone()
            if saved is not None:
                if saved['action'] != command.action:
                    raise BusinessError(409, 'operation_parameters_conflict')
                return AdvanceResult(**json.loads(saved['result']))
            if show.state == 'closed':
                raise BusinessError(409, 'show_closed')
            queue = PlaybackQueue(db)
            if command.action == 'queue':
                if self.rendezvous is not None:
                    self.rendezvous.gate_queue(db, show_id)
                next_item = SpliceCoordinator(db).next_recording(show)
                if next_item is None:
                    raise BusinessError(409, 'no_recording_to_queue')
                segment = queue.commit(
                    show_id, next_item.release_id, next_item.edition_id, next_item.recording,
                    next_item.start, next_item.correction_id,
                )
                sessions.mark_open(show_id)
            else:
                commitment = queue.head(show_id)
                if commitment is None:
                    raise BusinessError(409, 'nothing_queued')
                played_segment = PlayedLedger(db).append(show_id, commitment)
                queue.fulfill(show_id, commitment.number)
                sessions.mark_in_progress(show_id)
                segment = played_segment
                if self.rendezvous is not None:
                    self.rendezvous.mint_completion(db, show_id, played_segment)
            result = AdvanceResult(show_id, operation_id, command.action, asdict(segment))
            db.execute(
                'INSERT INTO playback_operations VALUES (?, ?, ?, ?)',
                (show_id, operation_id, command.action, json.dumps(asdict(result), ensure_ascii=False)),
            )
            return result
