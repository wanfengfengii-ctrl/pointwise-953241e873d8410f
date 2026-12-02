from dataclasses import asdict

from play.played import PlayedLedger
from play.queue import PlaybackQueue
from review.archive import ClosedReview, ReviewArchive
from review.coverage import check_played_coverage
from review.listening import build_listening_entries
from service.databases import PlaybackDatabase
from show.lifecycle import SessionStore
from source.units import BusinessError


class ShowCloser:
    def __init__(self, database: PlaybackDatabase):
        self.database = database

    def close(self, show_id: str) -> ClosedReview:
        with self.database.write() as db:
            sessions = SessionStore(db)
            archive = ReviewArchive(db)
            show = sessions.get(show_id)
            if show.close_id is not None:
                return archive.get(show.close_id)
            played = PlayedLedger(db).list_for_show(show_id)
            coverage = check_played_coverage(sessions.get_release(show.release_id).units, played)
            pending = PlaybackQueue(db).head(show_id)
            if not coverage.complete or pending is not None:
                raise BusinessError(
                    409, 'incomplete_playback', coverage=asdict(coverage),
                    first_pending=None if pending is None else pending.number,
                )
            entries, total_ms = build_listening_entries(played)
            review = ClosedReview(
                f'close-{show_id}', show_id, coverage.actual, tuple(asdict(entry) for entry in entries), total_ms,
            )
            archive.save(review)
            sessions.mark_closed(show_id, review.close_id)
            return review
