"""厅端双厅分段导览服务：装场、核件、放行同步与查询。"""
import json

from edit.releases import FrozenRelease
from play.played import PlayedLedger, PlayedSegment
from play.queue import PlaybackQueue
from play.splice import SpliceCoordinator
from rendezvous.model import (
    HALLS, SegmentPlan, build_completion, build_grant, completion_id, grant_id,
    parse_hall, plan_from_stop_indices, verify_envelope,
)
from rendezvous.store import RendezvousStore
from show.lifecycle import SessionStore
from source.units import BusinessError, identifier, required_fields

class RendezvousHall:
    def __init__(self, database):
        self.database = database

    # ------------------------------------------------------------------ 装场
    def install(self, body: dict) -> tuple[int, dict]:
        required_fields(body, 'request_id', 'hall', 'packet')
        hall = parse_hall(body['hall'])
        packet = self._parse_packet(body['packet'])
        show_id = identifier(packet['show_id'], 'show_id')
        with self.database.write() as db:
            store = RendezvousStore(db)
            packet_text = json.dumps(packet, ensure_ascii=False, sort_keys=True)
            existing = store.get_show(show_id)
            if existing is not None:
                if existing['hall'] != hall or existing['packet'] != packet_text:
                    raise BusinessError(409, 'rendezvous_install_conflict')
                return 200, {'show_id': show_id, 'hall': hall}
            sessions = SessionStore(db)
            sessions.create(show_id, FrozenRelease.from_payload(packet['releases'][hall]))
            for other in HALLS:
                sessions.remember_release(FrozenRelease.from_payload(packet['releases'][other]))
            store.create_show(show_id, hall, packet['policy'], packet['stops'], packet['secret'], packet)
            return 201, {'show_id': show_id, 'hall': hall}

    @staticmethod
    def _parse_packet(packet) -> dict:
        if not isinstance(packet, dict):
            raise BusinessError(400, 'invalid_packet')
        if set(packet) != {'show_id', 'policy', 'stops', 'secret', 'releases'}:
            raise BusinessError(400, 'invalid_packet')
        if packet['policy'] not in ('local', 'hall-a'):
            raise BusinessError(400, 'invalid_packet')
        if not isinstance(packet['stops'], list) or not packet['stops']:
            raise BusinessError(400, 'invalid_packet')
        if not all(type(item) is int and item >= 0 for item in packet['stops']):
            raise BusinessError(400, 'invalid_packet')
        if not isinstance(packet['secret'], str) or not packet['secret']:
            raise BusinessError(400, 'invalid_packet')
        if not isinstance(packet['releases'], dict) or set(packet['releases']) != set(HALLS):
            raise BusinessError(400, 'invalid_packet')
        releases = {}
        for hall in HALLS:
            try:
                releases[hall] = FrozenRelease.from_payload(packet['releases'][hall])
            except (KeyError, TypeError) as error:
                raise BusinessError(400, 'invalid_packet') from error
        if releases['A'].units != releases['B'].units or releases['A'].script_id != releases['B'].script_id:
            raise BusinessError(422, 'incompatible_rendezvous_releases')
        units = releases['A'].units
        for position in packet['stops']:
            if position >= len(units) or position < 0:
                raise BusinessError(422, 'rendezvous_before_script_end')
        return packet

    # ------------------------------------------------------------- 原件核收
    def intake(self, show_id: str, body: dict) -> tuple[int, dict]:
        required_fields(body, 'request_id', 'piece')
        request_id = identifier(body['request_id'], 'request_id')
        with self.database.write() as db:
            store = RendezvousStore(db)
            config = store.require_show(show_id)
            envelope = body['piece']
            piece_body = verify_envelope(config['secret'], envelope)
            if piece_body['show_id'] != show_id:
                raise BusinessError(409, 'piece_wrong_show')
            previous = store.get_request(show_id, request_id)
            if previous is not None:
                if previous['envelope'] != json.dumps(envelope, ensure_ascii=False, sort_keys=True):
                    raise BusinessError(409, 'request_parameters_conflict')
                if previous['status'] == 'accepted' or not self._acceptance_missing(store, config, piece_body):
                    if previous['status'] == 'pending':
                        self._accept(store, config, envelope, piece_body)
                        store.save_request(show_id, request_id, 'accepted', envelope, piece_body)
                    return 200, {'show_id': show_id, 'request_id': request_id, 'status': 'accepted',
                                 'piece_id': piece_body['piece_id']}
                return 202, {'show_id': show_id, 'request_id': request_id, 'status': 'pending',
                             'missing': self._acceptance_missing(store, config, piece_body)}
            missing = self._acceptance_missing(store, config, piece_body)
            if missing:
                store.save_request(show_id, request_id, 'pending', envelope, piece_body)
                return 202, {'show_id': show_id, 'request_id': request_id, 'status': 'pending',
                             'missing': missing}
            self._accept(store, config, envelope, piece_body)
            store.save_request(show_id, request_id, 'accepted', envelope, piece_body)
            return 200, {'show_id': show_id, 'request_id': request_id, 'status': 'accepted',
                         'piece_id': piece_body['piece_id']}

    def _acceptance_missing(self, store: RendezvousStore, config, piece_body) -> list[dict]:
        plan = self._plan(config)
        held = store.held_piece_ids(config['show_id'])
        segment = piece_body['segment']
        if segment > plan.segment_count:
            raise BusinessError(409, 'piece_segment_out_of_range')
        if piece_body['kind'] == 'completion':
            if piece_body['hall'] == config['hall']:
                return []
            return self._ordered_basis_missing(config, segment, held)
        if not piece_body.get('unified') and piece_body['hall'] != config['hall']:
            raise BusinessError(409, 'piece_wrong_hall')
        return [self._missing_piece(piece_id) for piece_id in piece_body['basis'] if piece_id not in held]

    def _ordered_basis_missing(self, config, segment: int, held: set[str]) -> list[dict]:
        missing = []
        for earlier in range(1, segment):
            for hall in HALLS:
                piece_id = completion_id(config['show_id'], hall, earlier)
                if piece_id not in held:
                    missing.append(self._missing_piece(piece_id))
        return missing

    @staticmethod
    def _missing_piece(piece_id: str) -> dict:
        parts = piece_id.split('|')
        segment = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else None
        hall = None if len(parts) > 2 and parts[2] == '*' else (parts[2] if len(parts) > 2 else None)
        return {'piece_id': piece_id, 'kind': parts[0], 'hall': hall, 'segment': segment}

    def _accept(self, store: RendezvousStore, config, envelope: dict, piece_body: dict) -> None:
        store.add_piece(config['show_id'], envelope, piece_body)
        self._sync_grants(store, config)

    # ------------------------------------------------------------- 放行同步
    def _sync_grants(self, store: RendezvousStore, config) -> None:
        plan = self._plan(config)
        held = store.held_piece_ids(config['show_id'])
        for segment in range(2, plan.segment_count + 1):
            basis = [completion_id(config['show_id'], hall, segment - 1) for hall in HALLS]
            if not all(piece_id in held for piece_id in basis):
                continue
            if config['policy'] == 'local':
                target_halls, unified = (config['hall'],), False
            else:
                if config['hall'] != 'A':
                    continue
                target_halls, unified = HALLS, True
            for hall in target_halls:
                piece_id = grant_id(config['show_id'], hall, segment, unified)
                if piece_id in held:
                    continue
                release_id = self._release_id_for(config, hall)
                envelope = build_grant(
                    config['secret'], config['show_id'], hall, segment, config['policy'],
                    {'release_id': release_id, 'completion_ids': basis},
                )
                store.add_piece(config['show_id'], envelope, envelope['body'])

    @staticmethod
    def _release_id_for(config, hall: str) -> str:
        return json.loads(config['packet'])['releases'][hall]['release_id']

    # ------------------------------------------------------------- 排播闸口
    def gate_queue(self, db, show_id: str) -> None:
        store = RendezvousStore(db)
        config = store.get_show(show_id)
        if config is None:
            return
        plan = self._plan(config)
        show = SessionStore(db).get(show_id)
        next_item = SpliceCoordinator(db).next_recording(show)
        if next_item is None:
            return
        target = plan.segment_at(next_item.start)
        if target < 2:
            return
        held = store.held_piece_ids(show_id)
        missing = []
        for hall in HALLS:
            piece_id = completion_id(show_id, hall, target - 1)
            if piece_id not in held:
                missing.append({'kind': 'completion', 'hall': hall, 'segment': target - 1})
        grant = grant_id(show_id, config['hall'], target, config['policy'] == 'hall-a')
        if grant not in held:
            missing.append({'kind': 'grant', 'hall': config['hall'], 'segment': target})
        if missing:
            raise BusinessError(202, 'rendezvous_pending', missing=missing, target_segment=target)

    # ------------------------------------------------------------- 完成原件
    def mint_completion(self, db, show_id: str, segment: PlayedSegment) -> None:
        store = RendezvousStore(db)
        config = store.get_show(show_id)
        if config is None:
            return
        plan = self._plan(config)
        all_played = PlayedLedger(db).list_for_show(show_id)
        for seg in range(1, plan.segment_count + 1):
            end = plan.segment_end(seg)
            if segment.end != end:
                continue
            piece_id = completion_id(show_id, config['hall'], seg)
            if store.get_piece(show_id, piece_id) is not None:
                continue
            start = 0 if seg == 1 else plan.segment_end(seg - 1)
            facts = []
            for played in all_played:
                if start <= played.start and played.end <= end:
                    facts.append({
                        'sequence': played.sequence,
                        'recording_id': played.recording.recording_id,
                        'edition_id': played.edition_id,
                        'release_id': played.release_id,
                        'source': played.recording.source,
                        'units': list(played.recording.units),
                        'duration_ms': played.recording.duration_ms,
                        'start': played.start,
                        'end': played.end,
                    })
            if not facts:
                continue
            envelope = build_completion(
                config['secret'], show_id, config['hall'], seg, segment.release_id, facts,
            )
            store.add_piece(show_id, envelope, envelope['body'])
        self._sync_grants(store, config)

    # ------------------------------------------------------------------ 查询
    def progress(self, show_id: str) -> dict:
        with self.database.read() as db:
            store = RendezvousStore(db)
            config = store.require_show(show_id)
            plan = self._plan(config)
            held = store.list_pieces(show_id)
            held_ids = {row['piece_id'] for row in held}
            current = 1
            for segment in range(2, plan.segment_count + 1):
                if grant_id(show_id, config['hall'], segment, config['policy'] == 'hall-a') in held_ids:
                    current = segment
                else:
                    break
            show = SessionStore(db).get(show_id)
            next_item = SpliceCoordinator(db).next_recording(show)
            next_segment = plan.segment_at(
                PlaybackQueue(db).committed_frontier(show_id)
            ) if next_item is None else plan.segment_at(next_item.start)
            missing = []
            if next_segment >= 2:
                for hall in HALLS:
                    piece_id = completion_id(show_id, hall, next_segment - 1)
                    if piece_id not in held_ids:
                        missing.append({'kind': 'completion', 'hall': hall, 'segment': next_segment - 1})
                grant = grant_id(show_id, config['hall'], next_segment, config['policy'] == 'hall-a')
                if grant not in held_ids:
                    missing.append({'kind': 'grant', 'hall': config['hall'], 'segment': next_segment})
            verified = [
                {'piece_id': row['piece_id'], 'kind': row['kind'], 'segment': row['segment'],
                 'hall': row['hall'], 'envelope': json.loads(row['envelope'])}
                for row in held
            ]
            outgoing = [
                {'kind': row['kind'], 'segment': row['segment'], 'piece': json.loads(row['envelope'])}
                for row in held
            ]
            return {
                'show_id': show_id,
                'hall': config['hall'],
                'policy': config['policy'],
                'current_segment': current,
                'verified': verified,
                'missing': missing,
                'grants': [item for item in verified if item['kind'] == 'grant'],
                'outgoing': outgoing,
            }

    @staticmethod
    def _plan(config) -> SegmentPlan:
        packet = json.loads(config['packet'])
        total = len(packet['releases'][config['hall']]['units'])
        return plan_from_stop_indices(json.loads(config['stops']), total)

    def is_rendezvous(self, show_id: str) -> bool:
        with self.database.read() as db:
            return RendezvousStore(db).get_show(show_id) is not None
