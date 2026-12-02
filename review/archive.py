import json
import sqlite3
from dataclasses import asdict, dataclass

from source.units import BusinessError


@dataclass(frozen=True)
class ClosedReview:
    close_id: str
    show_id: str
    coverage: tuple[str, ...]
    entries: tuple[dict, ...]
    total_ms: int


class ReviewArchive:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def save(self, review: ClosedReview) -> ClosedReview:
        self.db.execute(
            'INSERT INTO reviews VALUES (?, ?, ?)',
            (review.close_id, review.show_id, json.dumps(asdict(review), ensure_ascii=False)),
        )
        return review

    def get(self, close_id: str) -> ClosedReview:
        row = self.db.execute('SELECT snapshot FROM reviews WHERE close_id = ?', (close_id,)).fetchone()
        if row is None:
            raise BusinessError(404, 'review_not_found', close_id=close_id)
        payload = json.loads(row['snapshot'])
        return ClosedReview(
            payload['close_id'], payload['show_id'], tuple(payload['coverage']),
            tuple(payload['entries']), payload['total_ms'],
        )
