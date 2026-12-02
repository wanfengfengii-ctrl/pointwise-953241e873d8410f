from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from play.played import PlayedSegment


@dataclass(frozen=True)
class CoverageCheck:
    expected: tuple[str, ...]
    actual: tuple[str, ...]
    missing: tuple[str, ...]
    repeated: tuple[str, ...]
    unexpected: tuple[str, ...]
    ordered: bool

    @property
    def complete(self) -> bool:
        return self.actual == self.expected


def check_played_coverage(expected: tuple[str, ...], played: Iterable[PlayedSegment]) -> CoverageCheck:
    actual = tuple(
        unit for item in sorted(played, key=lambda item: item.sequence) for unit in item.recording.units
    )
    counts = Counter(actual)
    expected_set = set(expected)
    first_expected = tuple(unit for unit in counts if unit in expected_set)
    ordered = first_expected == tuple(unit for unit in expected if unit in counts)
    return CoverageCheck(
        expected, actual, tuple(unit for unit in expected if not counts[unit]),
        tuple(unit for unit, count in counts.items() if count > 1),
        tuple(unit for unit in counts if unit not in expected_set), ordered,
    )
