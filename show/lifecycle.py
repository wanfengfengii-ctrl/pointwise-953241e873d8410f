import json
import sqlite3
from dataclasses import asdict, dataclass

from edit.releases import FrozenRelease
from source.units import BusinessError


@dataclass(frozen=True)
class ShowSession:
    show_id: str
    release_id: str
    state: str
    close_id: str | None = None


class SessionStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def remember_release(self, release: FrozenRelease) -> None:
        snapshot = json.dumps(asdict(release), ensure_ascii=False, sort_keys=True)
        inserted = self.db.execute(
            'INSERT INTO show_releases VALUES (?, ?) ON CONFLICT(release_id) DO NOTHING',
            (release.release_id, snapshot),
        )
        if not inserted.rowcount:
            existing = self.db.execute(
                'SELECT snapshot FROM show_releases WHERE release_id = ?', (release.release_id,),
            ).fetchone()
            if existing['snapshot'] != snapshot:
                raise BusinessError(409, 'release_snapshot_conflict', release_id=release.release_id)

    def get_release(self, release_id: str) -> FrozenRelease:
        row = self.db.execute('SELECT snapshot FROM show_releases WHERE release_id = ?', (release_id,)).fetchone()
        if row is None:
            raise RuntimeError(f'现场缺少固定发行 {release_id}')
        return FrozenRelease.from_payload(json.loads(row['snapshot']))

    def create(self, show_id: str, release: FrozenRelease) -> ShowSession:
        self.remember_release(release)
        inserted = self.db.execute(
            "INSERT INTO shows (show_id, release_id, state) VALUES (?, ?, 'loaded') "
            'ON CONFLICT(show_id) DO NOTHING', (show_id, release.release_id),
        )
        if not inserted.rowcount:
            raise BusinessError(409, 'show_already_loaded', show_id=show_id)
        return ShowSession(show_id, release.release_id, 'loaded')

    def get(self, show_id: str) -> ShowSession:
        row = self.db.execute('SELECT * FROM shows WHERE show_id = ?', (show_id,)).fetchone()
        if row is None:
            raise BusinessError(404, 'show_not_found', show_id=show_id)
        return ShowSession(**dict(row))

    def mark_open(self, show_id: str) -> None:
        self.db.execute("UPDATE shows SET state = 'open' WHERE show_id = ? AND state = 'loaded'", (show_id,))

    def mark_in_progress(self, show_id: str) -> None:
        self.db.execute(
            "UPDATE shows SET state = 'in_progress' WHERE show_id = ? AND state = 'open'", (show_id,),
        )

    def mark_closed(self, show_id: str, close_id: str) -> None:
        updated = self.db.execute(
            "UPDATE shows SET state = 'closed', close_id = ? WHERE show_id = ? AND state = 'in_progress'",
            (close_id, show_id),
        )
        if not updated.rowcount:
            raise BusinessError(409, 'show_cannot_close', show_id=show_id)
