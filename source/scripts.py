import json
import sqlite3
from dataclasses import dataclass

from source.units import BusinessError, UnitOrder, identifier


@dataclass(frozen=True)
class Script:
    script_id: str
    order: UnitOrder


class ScriptStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def get(self, script_id: str) -> Script:
        row = self.db.execute('SELECT units FROM scripts WHERE script_id = ?', (script_id,)).fetchone()
        if row is None:
            raise BusinessError(404, 'script_not_found', script_id=script_id)
        return Script(script_id, UnitOrder.from_ids(json.loads(row['units'])))

    def register(self, script_id: str, units) -> Script:
        script_id = identifier(script_id, 'script_id')
        order = UnitOrder.from_ids(units)
        inserted = self.db.execute(
            'INSERT INTO scripts VALUES (?, ?) ON CONFLICT(script_id) DO NOTHING',
            (script_id, json.dumps(order.ids, ensure_ascii=False)),
        )
        if not inserted.rowcount:
            raise BusinessError(409, 'script_exists', script_id=script_id)
        return Script(script_id, order)
