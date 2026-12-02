import sqlite3
from contextlib import contextmanager
from pathlib import Path


EDITOR_SCHEMA = '''
CREATE TABLE IF NOT EXISTS scripts (
    script_id TEXT PRIMARY KEY,
    units TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recordings (
    recording_id TEXT PRIMARY KEY,
    script_id TEXT NOT NULL REFERENCES scripts(script_id),
    duration_ms INTEGER NOT NULL CHECK(duration_ms > 0),
    units TEXT NOT NULL,
    source TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS editions (
    edition_id TEXT PRIMARY KEY,
    script_id TEXT NOT NULL REFERENCES scripts(script_id),
    title TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS releases (
    serial INTEGER PRIMARY KEY,
    release_id TEXT NOT NULL UNIQUE,
    snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS correction_receipts (
    show_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    old_release_id TEXT NOT NULL REFERENCES releases(release_id),
    new_release_id TEXT NOT NULL REFERENCES releases(release_id),
    first_changed_unit TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending', 'succeeded', 'rejected')),
    cut INTEGER,
    first_sequence INTEGER,
    reason TEXT,
    CHECK (COALESCE(
        (status = 'pending' AND cut IS NULL AND first_sequence IS NULL AND reason IS NULL)
        OR (status = 'succeeded' AND cut >= 0 AND first_sequence > 0 AND reason IS NULL)
        OR (status = 'rejected' AND cut IS NULL AND first_sequence IS NULL AND reason IS NOT NULL), 0))
);
CREATE TABLE IF NOT EXISTS samples (
    sample_id TEXT PRIMARY KEY,
    release_ids TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rendezvous_issues (
    show_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    policy TEXT NOT NULL CHECK(policy IN ('local', 'hall-a')),
    stops TEXT NOT NULL,
    packet TEXT NOT NULL
);
'''

PLAYBACK_SCHEMA = '''
CREATE TABLE IF NOT EXISTS show_releases (
    release_id TEXT PRIMARY KEY,
    snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shows (
    show_id TEXT PRIMARY KEY,
    release_id TEXT NOT NULL REFERENCES show_releases(release_id),
    state TEXT NOT NULL CHECK(state IN ('loaded', 'open', 'in_progress', 'closed')),
    close_id TEXT UNIQUE,
    CHECK ((state = 'closed') = (close_id IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS splice_decisions (
    show_id TEXT PRIMARY KEY REFERENCES shows(show_id),
    request_id TEXT NOT NULL,
    old_release_id TEXT NOT NULL REFERENCES show_releases(release_id),
    new_release_id TEXT NOT NULL REFERENCES show_releases(release_id),
    cut INTEGER,
    reason TEXT,
    CHECK ((cut IS NOT NULL) <> (reason IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS queue (
    show_id TEXT NOT NULL REFERENCES shows(show_id),
    number INTEGER NOT NULL CHECK(number > 0),
    release_id TEXT NOT NULL REFERENCES show_releases(release_id),
    edition_id TEXT NOT NULL,
    recording TEXT NOT NULL,
    start INTEGER NOT NULL CHECK(start >= 0),
    end INTEGER NOT NULL CHECK(end > start),
    correction_id TEXT,
    fulfilled INTEGER NOT NULL DEFAULT 0 CHECK(fulfilled IN (0, 1)),
    PRIMARY KEY(show_id, number)
);
CREATE TABLE IF NOT EXISTS played (
    show_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    queue_number INTEGER NOT NULL,
    release_id TEXT NOT NULL REFERENCES show_releases(release_id),
    edition_id TEXT NOT NULL,
    recording TEXT NOT NULL,
    start INTEGER NOT NULL CHECK(start >= 0),
    end INTEGER NOT NULL CHECK(end > start),
    correction_id TEXT,
    PRIMARY KEY(show_id, sequence),
    UNIQUE(show_id, queue_number),
    FOREIGN KEY(show_id, queue_number) REFERENCES queue(show_id, number)
);
CREATE TABLE IF NOT EXISTS playback_operations (
    show_id TEXT NOT NULL REFERENCES shows(show_id),
    operation_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('queue', 'play')),
    result TEXT NOT NULL,
    PRIMARY KEY(show_id, operation_id)
);
CREATE TABLE IF NOT EXISTS reviews (
    close_id TEXT PRIMARY KEY,
    show_id TEXT NOT NULL UNIQUE REFERENCES shows(show_id),
    snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rendezvous_shows (
    show_id TEXT PRIMARY KEY REFERENCES shows(show_id),
    hall TEXT NOT NULL CHECK(hall IN ('A', 'B')),
    policy TEXT NOT NULL CHECK(policy IN ('local', 'hall-a')),
    stops TEXT NOT NULL,
    secret TEXT NOT NULL,
    packet TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rendezvous_pieces (
    piece_id TEXT NOT NULL,
    show_id TEXT NOT NULL REFERENCES rendezvous_shows(show_id),
    kind TEXT NOT NULL CHECK(kind IN ('completion', 'grant')),
    segment INTEGER NOT NULL CHECK(segment > 0),
    hall TEXT NOT NULL,
    envelope TEXT NOT NULL,
    PRIMARY KEY(show_id, piece_id)
);
CREATE TABLE IF NOT EXISTS rendezvous_requests (
    show_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('accepted', 'pending')),
    piece_id TEXT,
    envelope TEXT,
    PRIMARY KEY(show_id, request_id)
);
'''


class _Database:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        return connection

    def _initialize(self, schema: str) -> None:
        connection = self._connect()
        try:
            connection.executescript('BEGIN IMMEDIATE;\n' + schema + '\nCOMMIT;')
        finally:
            connection.close()

    @contextmanager
    def _transaction(self, write: bool):
        connection = self._connect()
        try:
            if not write:
                connection.execute('PRAGMA query_only = ON')
            connection.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def read(self):
        return self._transaction(write=False)

    def write(self):
        return self._transaction(write=True)


class EditorDatabase(_Database):
    def __init__(self, directory: Path):
        super().__init__(directory / 'editor.sqlite3')


class PlaybackDatabase(_Database):
    def __init__(self, directory: Path):
        super().__init__(directory / 'playback.sqlite3')


def initialize_databases(directory: Path) -> tuple[EditorDatabase, PlaybackDatabase]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    editor = EditorDatabase(directory)
    playback = PlaybackDatabase(directory)
    editor._initialize(EDITOR_SCHEMA)
    playback._initialize(PLAYBACK_SCHEMA)
    return editor, playback
