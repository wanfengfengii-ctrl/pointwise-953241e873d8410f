import sqlite3
from dataclasses import dataclass

from edit.corrections import CorrectionOffer
from edit.receipts import CorrectionOutcome
from play.played import PlayedLedger
from play.queue import PlaybackQueue
from show.lifecycle import SessionStore, ShowSession
from source.recordings import Recording
from source.units import BusinessError


@dataclass(frozen=True)
class NextRecording:
    release_id: str
    edition_id: str
    recording: Recording
    start: int
    correction_id: str | None


class SpliceCoordinator:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.sessions = SessionStore(db)
        self.queue = PlaybackQueue(db)
        self.played = PlayedLedger(db)

    def submit(self, offer: CorrectionOffer) -> CorrectionOutcome:
        show = self.sessions.get(offer.show_id)
        previous = self._decision(show.show_id)
        if previous is not None:
            if (previous['request_id'], previous['old_release_id'], previous['new_release_id']) != (
                offer.request_id, offer.old_release_id, offer.new_release_id,
            ):
                raise BusinessError(409, 'playback_correction_conflict')
            return self._outcome(previous)
        if show.release_id != offer.old_release_id:
            raise BusinessError(409, 'wrong_scene_release', release_id=show.release_id)
        old = self.sessions.get_release(show.release_id)
        new = self.sessions.get_release(offer.new_release_id)
        frontier = self.queue.committed_frontier(show.show_id)
        old_starts = old.recordings_by_start()
        new_starts = new.recordings_by_start()
        cut = min(
            (point for point in offer.eligible_cuts if point >= frontier and point in old_starts and point in new_starts),
            default=None,
        )
        reason = None
        if show.state not in {'open', 'in_progress'}:
            cut = None
            reason = 'show_not_in_playback'
        elif cut is None:
            reason = 'no_splice_boundary'
        self.db.execute(
            'INSERT INTO splice_decisions VALUES (?, ?, ?, ?, ?, ?)',
            (show.show_id, offer.request_id, old.release_id, new.release_id, cut, reason),
        )
        return self._outcome(self._decision(show.show_id))

    def next_recording(self, show: ShowSession) -> NextRecording | None:
        position = self.queue.committed_frontier(show.show_id)
        choice = self._decision(show.show_id)
        release_id = show.release_id
        correction_id = None
        if choice is not None and choice['cut'] is not None and position >= choice['cut']:
            release_id = choice['new_release_id']
            correction_id = choice['request_id']
        release = self.sessions.get_release(release_id)
        recording = release.recordings_by_start().get(position)
        if recording is None:
            if position != len(release.units):
                raise RuntimeError('现场排播前沿不在完整录音边界')
            return None
        if choice is not None and choice['cut'] is not None and correction_id is None:
            if position + len(recording.units) > choice['cut']:
                raise RuntimeError('旧稿整段排播跨过已承诺接续位置')
        return NextRecording(release_id, release.edition_id, recording, position, correction_id)

    def outcome(self, show_id: str, request_id: str) -> CorrectionOutcome | None:
        decision = self._decision(show_id)
        if decision is None or decision['request_id'] != request_id:
            return None
        return self._outcome(decision)

    def _decision(self, show_id: str) -> sqlite3.Row | None:
        return self.db.execute('SELECT * FROM splice_decisions WHERE show_id = ?', (show_id,)).fetchone()

    def _outcome(self, decision: sqlite3.Row) -> CorrectionOutcome:
        show_id = decision['show_id']
        request_id = decision['request_id']
        old = decision['old_release_id']
        new = decision['new_release_id']
        if decision['reason'] is not None:
            return CorrectionOutcome(show_id, request_id, old, new, 'rejected', reason=decision['reason'])
        first = self.played.find_correction_fact(show_id, request_id, new)
        if first is None:
            return CorrectionOutcome(show_id, request_id, old, new, 'pending')
        if first.start != decision['cut']:
            raise RuntimeError('新稿首播位置不符合已承诺接续')
        return CorrectionOutcome(show_id, request_id, old, new, 'succeeded', first.start, first.sequence)
