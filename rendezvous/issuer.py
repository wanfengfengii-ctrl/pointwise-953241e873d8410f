"""发行端：出具双厅装场件。"""
import json
import secrets
from dataclasses import asdict

from edit.releases import ReleaseService
from rendezvous.model import canonical_json, parse_policy, validate_pair
from service.databases import EditorDatabase
from source.units import BusinessError, identifier, required_fields

class RendezvousIssuer:
    def __init__(self, database: EditorDatabase, policy: str = 'local'):
        self.database = database
        self.policy = parse_policy(policy)

    def issue(self, body: dict) -> tuple[int, dict]:
        required_fields(body, 'request_id', 'show_id', 'releases', 'stops')
        show_id = identifier(body['show_id'], 'show_id')
        request_id = identifier(body['request_id'], 'request_id')
        releases_body = body['releases']
        if not isinstance(releases_body, dict) or set(releases_body) != {'A', 'B'}:
            raise BusinessError(400, 'invalid_rendezvous_releases')
        release_ids = {hall: identifier(rel, 'release_id') for hall, rel in releases_body.items()}
        with self.database.write() as db:
            previous = db.execute(
                'SELECT request_id, packet FROM rendezvous_issues WHERE show_id = ?', (show_id,),
            ).fetchone()
            if previous is not None:
                stored_packet = json.loads(previous['packet'])
                same_releases = all(
                    release_ids.get(hall) == stored_packet['releases'][hall]['release_id']
                    for hall in ('A', 'B')
                )
                same_stops = body['stops'] == [
                    stored_packet['releases']['A']['units'][index] for index in stored_packet['stops']
                ]
                if previous['request_id'] != request_id or not same_releases or not same_stops:
                    raise BusinessError(409, 'rendezvous_issue_conflict')
                return 200, {'show_id': show_id, 'packet': stored_packet}
            releases = {hall: ReleaseService(db).get(rel) for hall, rel in release_ids.items()}
            positions = validate_pair(releases, body['stops'])
            secret = secrets.token_hex(32)
            packet = {
                'show_id': show_id,
                'policy': self.policy,
                'stops': list(positions),
                'secret': secret,
                'releases': {hall: asdict(release) for hall, release in releases.items()},
            }
            db.execute(
                'INSERT INTO rendezvous_issues (show_id, request_id, policy, stops, packet) VALUES (?, ?, ?, ?, ?)',
                (show_id, request_id, self.policy, canonical_json(list(positions)),
                 canonical_json(packet)),
            )
            return 201, {'show_id': show_id, 'packet': packet}
