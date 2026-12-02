from collections.abc import Callable

from edit.releases import FrozenRelease
from service.databases import PlaybackDatabase
from show.lifecycle import SessionStore, ShowSession
from source.units import identifier


class ShowLoader:
    def __init__(self, playback: PlaybackDatabase, read_release: Callable[[str], FrozenRelease]):
        self.playback = playback
        self.read_release = read_release

    def load(self, show_id: str, release_id: str) -> ShowSession:
        show_id = identifier(show_id, 'show_id')
        release = self.read_release(identifier(release_id, 'release_id'))
        with self.playback.write() as db:
            return SessionStore(db).create(show_id, release)
