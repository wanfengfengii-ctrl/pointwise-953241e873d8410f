"""厅端 SQLite 存取：双厅场配置、原件与待件请求。"""
import json
import sqlite3

from edit.releases import FrozenRelease
from show.lifecycle import SessionStore
from source.units import BusinessError

class RendezvousStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def get_show(self, show_id: str) -> sqlite3.Row | None:
        return self.db.execute(
            'SELECT * FROM rendezvous_shows WHERE show_id = ?', (show_id,),
        ).fetchone()

    def require_show(self, show_id: str) -> sqlite3.Row:
        row = self.get_show(show_id)
        if row is None:
            raise BusinessError(404, 'rendezvous_show_not_found', show_id=show_id)
        return row

    def create_show(self, show_id: str, hall: str, policy: str, stops, secret: str, packet) -> None:
        self.db.execute(
            'INSERT INTO rendezvous_shows (show_id, hall, policy, stops, secret, packet) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (show_id, hall, policy, json.dumps(list(stops)), secret,
             json.dumps(packet, ensure_ascii=False, sort_keys=True)),
        )

    def list_pieces(self, show_id: str) -> tuple[sqlite3.Row, ...]:
        return tuple(self.db.execute(
            'SELECT * FROM rendezvous_pieces WHERE show_id = ? ORDER BY kind, segment, hall', (show_id,),
        ))

    def get_piece(self, show_id: str, piece_id: str) -> sqlite3.Row | None:
        return self.db.execute(
            'SELECT * FROM rendezvous_pieces WHERE show_id = ? AND piece_id = ?', (show_id, piece_id),
        ).fetchone()

    def add_piece(self, show_id: str, envelope: dict, body: dict) -> bool:
        inserted = self.db.execute(
            'INSERT INTO rendezvous_pieces (piece_id, show_id, kind, segment, hall, envelope) '
            'VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(show_id, piece_id) DO NOTHING',
            (body['piece_id'], show_id, body['kind'], body['segment'], body['hall'],
             json.dumps(envelope, ensure_ascii=False, sort_keys=True)),
        )
        return bool(inserted.rowcount)

    def get_request(self, show_id: str, request_id: str) -> sqlite3.Row | None:
        return self.db.execute(
            'SELECT * FROM rendezvous_requests WHERE show_id = ? AND request_id = ?',
            (show_id, request_id),
        ).fetchone()

    def save_request(self, show_id: str, request_id: str, status: str, envelope: dict, body: dict) -> None:
        self.db.execute(
            'INSERT INTO rendezvous_requests (show_id, request_id, status, piece_id, envelope) '
            'VALUES (?, ?, ?, ?, ?) ON CONFLICT(show_id, request_id) DO UPDATE SET '
            'status = excluded.status, piece_id = excluded.piece_id, envelope = excluded.envelope',
            (show_id, request_id, status, body['piece_id'],
             json.dumps(envelope, ensure_ascii=False, sort_keys=True)),
        )

    def held_piece_ids(self, show_id: str) -> set[str]:
        return {row['piece_id'] for row in self.list_pieces(show_id)}

    def release(self, release_id: str) -> FrozenRelease:
        return SessionStore(self.db).get_release(release_id)
