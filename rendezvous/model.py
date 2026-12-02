"""双厅分段导览的领域模型：会合分段、原件封装与签名。"""
import hashlib
import hmac
import json
from dataclasses import dataclass

from edit.releases import FrozenRelease
from source.units import BusinessError, identifier, identifier_list

HALLS = ('A', 'B')
POLICIES = ('local', 'hall-a')


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'))


def sign(secret: str, value) -> str:
    return hmac.new(secret.encode('utf-8'), canonical_json(value).encode('utf-8'), hashlib.sha256).hexdigest()


def stop_positions(units, stops) -> tuple[int, ...]:
    """把会合单元号换算成稿内位置（0 基），并校验顺序与范围。"""
    stop_ids = identifier_list(stops, 'stops')
    if not stop_ids:
        raise BusinessError(400, 'stops_required')
    if len(set(stop_ids)) != len(stop_ids):
        raise BusinessError(422, 'duplicate_rendezvous_stop')
    positions = []
    for stop_id in stop_ids:
        if stop_id not in units:
            raise BusinessError(422, 'unknown_rendezvous_stop', unit=stop_id)
        positions.append(units.index(stop_id))
    if positions != sorted(positions):
        raise BusinessError(422, 'rendezvous_stops_out_of_order')
    if positions[-1] >= len(units) - 1:
        raise BusinessError(422, 'rendezvous_before_script_end')
    return tuple(positions)


def release_boundaries(release: FrozenRelease) -> set[int]:
    boundaries = set()
    position = 0
    for recording in release.recordings:
        boundaries.add(position)
        position += len(recording.units)
    boundaries.add(position)
    return boundaries


def validate_pair(releases: dict[str, FrozenRelease], stops) -> tuple[int, ...]:
    if not isinstance(releases, dict) or set(releases) != set(HALLS):
        raise BusinessError(400, 'invalid_rendezvous_releases')
    first, second = releases['A'], releases['B']
    if first.script_id != second.script_id:
        raise BusinessError(422, 'incompatible_rendezvous_releases')
    positions = stop_positions(first.units, stops)
    if second.units != first.units:
        raise BusinessError(422, 'incompatible_rendezvous_releases')
    boundaries_a = release_boundaries(first)
    boundaries_b = release_boundaries(second)
    for position in positions:
        end = position + 1
        if end not in boundaries_a or end not in boundaries_b:
            raise BusinessError(422, 'rendezvous_not_recording_boundary', position=end)
    return positions


@dataclass(frozen=True)
class SegmentPlan:
    # boundaries：各段末尾的稿内位置（半开区间右端，0 基），最后一个等于全稿长度
    boundaries_: tuple[int, ...]

    @property
    def segment_count(self) -> int:
        return len(self.boundaries_)

    def boundaries(self) -> tuple[int, ...]:
        return self.boundaries_

    def segment_at(self, position: int) -> int:
        for index, boundary in enumerate(self.boundaries_):
            if position < boundary:
                return index + 1
        return self.segment_count

    def segment_end(self, segment: int) -> int:
        return self.boundaries_[segment - 1]


def plan_from_stop_indices(stop_indices, total_units: int) -> SegmentPlan:
    return SegmentPlan(tuple(index + 1 for index in stop_indices) + (total_units,))


def completion_id(show_id: str, hall: str, segment: int) -> str:
    return f'completion|{show_id}|{hall}|{segment}'


def grant_id(show_id: str, hall: str, segment: int, unified: bool) -> str:
    target = '*' if unified else hall
    return f'grant|{show_id}|{target}|{segment}'


def build_completion(secret, show_id, hall, segment, release_id, facts) -> dict:
    piece_id = completion_id(show_id, hall, segment)
    body = {
        'piece_id': piece_id,
        'kind': 'completion',
        'show_id': show_id,
        'hall': hall,
        'segment': segment,
        'release_id': release_id,
        'fact': facts[-1],
        'facts': facts,
    }
    return {'body': body, 'signature': sign(secret, body)}


def build_grant(secret, show_id, hall, segment, policy, basis) -> dict:
    unified = policy == 'hall-a'
    piece_id = grant_id(show_id, hall, segment, unified)
    body = {
        'piece_id': piece_id,
        'kind': 'grant',
        'show_id': show_id,
        'hall': hall,
        'segment': segment,
        'policy': policy,
        'unified': unified,
        'release_id': basis['release_id'],
        'basis': basis['completion_ids'],
    }
    return {'body': body, 'signature': sign(secret, body)}


def verify_envelope(secret: str, envelope) -> dict:
    if not isinstance(envelope, dict) or set(envelope) != {'body', 'signature'}:
        raise BusinessError(400, 'invalid_piece')
    body, signature = envelope['body'], envelope['signature']
    if not isinstance(body, dict) or not isinstance(signature, str):
        raise BusinessError(400, 'invalid_piece')
    expected = sign(secret, body)
    if not hmac.compare_digest(expected, signature):
        raise BusinessError(409, 'piece_signature_mismatch')
    kind = body.get('kind')
    if kind not in ('completion', 'grant'):
        raise BusinessError(400, 'invalid_piece')
    segment = body.get('segment')
    if type(segment) is not int or segment < 1:
        raise BusinessError(400, 'invalid_piece')
    hall = body.get('hall')
    if hall not in HALLS:
        raise BusinessError(400, 'invalid_piece')
    if not isinstance(body.get('piece_id'), str) or not isinstance(body.get('release_id'), str):
        raise BusinessError(400, 'invalid_piece')
    if kind == 'completion':
        fact = body.get('fact')
        facts = body.get('facts')
        if not isinstance(facts, list) or not facts or not isinstance(fact, dict):
            raise BusinessError(400, 'invalid_piece')
        for item in facts:
            if not isinstance(item, dict):
                raise BusinessError(400, 'invalid_piece')
            for key in ('sequence', 'recording_id', 'edition_id', 'source', 'units', 'duration_ms'):
                if key not in item:
                    raise BusinessError(400, 'invalid_piece')
            if type(item['sequence']) is not int or item['sequence'] < 1:
                raise BusinessError(400, 'invalid_piece')
            if type(item['duration_ms']) is not int or item['duration_ms'] < 1:
                raise BusinessError(400, 'invalid_piece')
            if not isinstance(item['units'], list) or not item['units']:
                raise BusinessError(400, 'invalid_piece')
        if fact is not facts[-1] and fact != facts[-1]:
            raise BusinessError(400, 'invalid_piece')
    else:
        basis = body.get('basis')
        if not isinstance(basis, list) or len(basis) != 2 or not all(isinstance(item, str) for item in basis):
            raise BusinessError(400, 'invalid_piece')
        if body.get('policy') not in POLICIES or not isinstance(body.get('unified'), bool):
            raise BusinessError(400, 'invalid_piece')
    return body


def parse_hall(value) -> str:
    hall = identifier(value, 'hall')
    if hall not in HALLS:
        raise BusinessError(400, 'invalid_hall')
    return hall


def parse_policy(value) -> str:
    if value not in POLICIES:
        raise BusinessError(400, 'invalid_policy')
    return value
