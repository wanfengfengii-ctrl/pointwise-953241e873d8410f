from collections.abc import Iterable
from dataclasses import dataclass

from play.played import PlayedSegment
from review.archive import ClosedReview, ReviewArchive
from review.duration import summarize_played_duration
from service.databases import PlaybackDatabase


@dataclass(frozen=True)
class ListeningEntry:
    sequence: int
    release_id: str
    edition_id: str
    recording_id: str
    source: str
    units: tuple[str, ...]
    duration_ms: int
    start_ms: int
    end_ms: int


def build_listening_entries(played: Iterable[PlayedSegment]) -> tuple[tuple[ListeningEntry, ...], int]:
    ordered = sorted(played, key=lambda segment: segment.sequence)
    timing = summarize_played_duration(ordered)
    entries = tuple(
        ListeningEntry(
            segment.sequence, segment.release_id, segment.edition_id, segment.recording.recording_id,
            segment.recording.source, segment.recording.units, segment.recording.duration_ms, start, end,
        )
        for segment, (start, end) in zip(ordered, timing.intervals, strict=True)
    )
    return entries, timing.total_ms


class ListeningReader:
    def __init__(self, database: PlaybackDatabase):
        self.database = database

    def read(self, close_id: str) -> ClosedReview:
        with self.database.read() as db:
            return ReviewArchive(db).get(close_id)
