from dataclasses import asdict
from pathlib import Path
from urllib.parse import unquote, urlsplit

from edit.corrections import CorrectionOffer, CorrectionService
from edit.receipts import CorrectionOutcome
from edit.proof import ProofService
from edit.releases import FrozenRelease, ReleaseService
from play.advance import AdvanceCommand, PlaybackAdvancer
from play.splice import SpliceCoordinator
from rendezvous.closing import RendezvousCloser
from rendezvous.hall import RendezvousHall
from rendezvous.issuer import RendezvousIssuer
from review.listening import ListeningReader
from service.databases import EditorDatabase, PlaybackDatabase, initialize_databases
from show.close import ShowCloser
from show.lifecycle import SessionStore
from show.load import ShowLoader
from show.status import ShowStatusReader
from source.intake import RecordingIntake
from source.units import BusinessError, identifier, required_fields


class _PlaybackDesk:
    def __init__(self, database: PlaybackDatabase):
        self.database = database

    def loaded_release(self, show_id: str) -> str:
        with self.database.read() as db:
            return SessionStore(db).get(show_id).release_id

    def submit(self, offer: CorrectionOffer, release: FrozenRelease) -> CorrectionOutcome:
        with self.database.write() as db:
            SessionStore(db).remember_release(release)
            return SpliceCoordinator(db).submit(offer)

    def outcome(self, show_id: str, request_id: str) -> CorrectionOutcome | None:
        with self.database.read() as db:
            return SpliceCoordinator(db).outcome(show_id, request_id)


class RouteTable:
    def __init__(self, editor: EditorDatabase, playback: PlaybackDatabase, policy: str = 'local'):
        self.editor = editor
        self.playback = playback
        self.policy = policy
        self.loader = ShowLoader(playback, self.read_release)
        self.progress = ShowStatusReader(playback)
        self.rendezvous_hall = RendezvousHall(playback)
        self.advancer = PlaybackAdvancer(playback, self.rendezvous_hall)
        self.closer = ShowCloser(playback)
        self.rendezvous_closer = RendezvousCloser(playback)
        self.listening = ListeningReader(playback)
        self.issuer = RendezvousIssuer(editor, policy)
        self.corrections = CorrectionService(editor, _PlaybackDesk(playback))

    def read_release(self, release_id: str) -> FrozenRelease:
        with self.editor.read() as db:
            return ReleaseService(db).get(release_id)

    def record(self, body: dict) -> tuple[int, dict]:
        with self.editor.write() as db:
            return 201, asdict(RecordingIntake(db).register(body))

    def proof(self, body: dict) -> tuple[int, dict]:
        required_fields(body, 'edition_id', 'recording_ids')
        with self.editor.read() as db:
            result = ProofService(db).check(body['edition_id'], body['recording_ids'])
            return 200, result.to_payload()

    def release(self, body: dict) -> tuple[int, dict]:
        required_fields(body, 'edition_id', 'recording_ids')
        with self.editor.write() as db:
            return 201, asdict(ReleaseService(db).freeze(body['edition_id'], body['recording_ids']))

    def load(self, body: dict) -> tuple[int, dict]:
        required_fields(body, 'show_id', 'release_id')
        return 201, asdict(self.loader.load(body['show_id'], body['release_id']))

    def rendezvous_issue(self, body: dict) -> tuple[int, dict]:
        return self.issuer.issue(body)

    def rendezvous_install(self, body: dict) -> tuple[int, dict]:
        return self.rendezvous_hall.install(body)

    def rendezvous_progress(self, show_id: str) -> tuple[int, dict]:
        return 200, self.rendezvous_hall.progress(show_id)

    def rendezvous_intake(self, show_id: str, body: dict) -> tuple[int, dict]:
        return self.rendezvous_hall.intake(show_id, body)

    def show_action(self, show_id: str, action: str, body: dict) -> tuple[int, dict]:
        if action == 'play':
            required_fields(body, 'operation_id', 'action')
            result = self.advancer.advance(show_id, AdvanceCommand(body['operation_id'], body['action']))
            return 200, asdict(result)
        if action == 'close':
            required_fields(body)
            if self.rendezvous_hall.is_rendezvous(show_id):
                review = self.rendezvous_closer.close(show_id)
                return 200, {'close_id': review.close_id, 'show_id': review.show_id}
            review = self.closer.close(show_id)
            return 200, {'close_id': review.close_id, 'show_id': review.show_id}
        if action == 'corrections':
            if self.rendezvous_hall.is_rendezvous(show_id):
                raise BusinessError(409, 'rendezvous_correction_rejected')
            receipt = self.corrections.submit(show_id, body)
            payload = receipt.to_payload()
            if receipt.status == 'rejected':
                return 409, {'error': receipt.reason, **payload}
            return 200, payload
        raise BusinessError(404, 'route_not_found')


def build_routes(directory: Path, policy: str = 'local') -> RouteTable:
    return RouteTable(*initialize_databases(directory), policy=policy)


def dispatch_request(routes: RouteTable, method: str, target: str, body: dict) -> tuple[int, dict]:
    try:
        path = urlsplit(target).path
        parts = tuple(unquote(part, errors='strict') for part in path[1:].split('/'))
    except (ValueError, UnicodeError) as error:
        raise BusinessError(400, 'invalid_request_path') from error
    if not path.startswith('/') or not all(parts):
        raise BusinessError(404, 'route_not_found')
    roots = {
        'recordings': routes.record, 'proofs': routes.proof, 'releases': routes.release, 'shows': routes.load,
    }
    if method == 'POST' and len(parts) == 1 and parts[0] in roots:
        return roots[parts[0]](body)
    if method == 'POST' and len(parts) == 2 and parts[0] == 'rendezvous':
        if parts[1] == 'issue':
            return routes.rendezvous_issue(body)
        if parts[1] == 'install':
            return routes.rendezvous_install(body)
    if parts[0] == 'shows' and len(parts) >= 2:
        show_id = identifier(parts[1], 'show_id')
        if method == 'GET' and len(parts) == 2:
            return 200, asdict(routes.progress.read(show_id))
        if method == 'GET' and len(parts) == 3 and parts[2] == 'rendezvous':
            return routes.rendezvous_progress(show_id)
        if method == 'POST' and len(parts) == 3 and parts[2] == 'rendezvous':
            return routes.rendezvous_intake(show_id, body)
        if method == 'POST' and len(parts) == 3:
            return routes.show_action(show_id, parts[2], body)
        if method == 'GET' and len(parts) == 4 and parts[2] == 'corrections':
            receipt = routes.corrections.status(show_id, identifier(parts[3], 'request_id'))
            return 200, receipt.to_payload()
    if method == 'GET' and len(parts) == 2 and parts[0] == 'reviews':
        return 200, routes.listening.read(identifier(parts[1], 'close_id')).to_payload()
    raise BusinessError(404, 'route_not_found')
