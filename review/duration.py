from collections.abc import Iterable
from dataclasses import dataclass

from play.played import PlayedSegment


@dataclass(frozen=True)
class ListeningTiming:
    total_ms: int
    intervals: tuple[tuple[int, int], ...]


def summarize_played_duration(played: Iterable[PlayedSegment]) -> ListeningTiming:
    position = 0
    intervals = []
    for segment in sorted(played, key=lambda item: item.sequence):
        end = position + segment.recording.duration_ms
        intervals.append((position, end))
        position = end
    return ListeningTiming(position, tuple(intervals))
