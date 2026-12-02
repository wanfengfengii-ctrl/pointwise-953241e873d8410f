from dataclasses import dataclass

from play.played import PlayedLedger, PlayedSegment
from play.queue import PlaybackQueue, QueueCommitment
from service.databases import PlaybackDatabase
from show.lifecycle import SessionStore


@dataclass(frozen=True)
class ShowProgress:
    show_id: str
    release_id: str
    state: str
    close_id: str | None
    playing_release_id: str
    committed_units: int
    played_units: int
    pending: tuple[QueueCommitment, ...]
    played: tuple[PlayedSegment, ...]


class ShowStatusReader:
    def __init__(self, database: PlaybackDatabase):
        self.database = database

    def read(self, show_id: str) -> ShowProgress:
        with self.database.read() as db:
            show = SessionStore(db).get(show_id)
            queue = PlaybackQueue(db)
            played = PlayedLedger(db).list_for_show(show_id)
            last = played[-1] if played else None
            return ShowProgress(
                show.show_id, show.release_id, show.state, show.close_id,
                last.release_id if last else show.release_id,
                queue.committed_frontier(show_id), last.end if last else 0,
                queue.list_pending(show_id), played,
            )
