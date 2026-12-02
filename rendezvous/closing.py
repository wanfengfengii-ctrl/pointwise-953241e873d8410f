"""双厅场收场：核齐双方全程与放行依据，出具含两厅条目的场册。"""
import json

from play.played import PlayedLedger
from play.queue import PlaybackQueue
from rendezvous.model import HALLS, completion_id, grant_id
from rendezvous.store import RendezvousStore
from review.archive import ClosedReview, ReviewArchive
from review.coverage import check_played_coverage
from show.lifecycle import SessionStore
from source.units import BusinessError


class RendezvousCloser:
    def __init__(self, database):
        self.database = database

    def close(self, show_id: str) -> ClosedReview:
        with self.database.write() as db:
            store = RendezvousStore(db)
            config = store.require_show(show_id)
            if config['hall'] != 'A':
                raise BusinessError(409, 'rendezvous_close_hall_a_only')
            sessions = SessionStore(db)
            show = sessions.get(show_id)
            archive = ReviewArchive(db)
            if show.close_id is not None:
                return archive.get(show.close_id)
            missing = self._missing(store, config)
            if missing:
                raise BusinessError(202, 'rendezvous_close_pending', missing=missing)
            packet = json.loads(config['packet'])
            stops = json.loads(config['stops'])
            pieces = {row['piece_id']: json.loads(row['envelope']) for row in store.list_pieces(show_id)}
            halls = {}
            for hall in HALLS:
                entries = []
                position = 0
                for seg in range(1, len(stops) + 2):
                    envelope = pieces[completion_id(show_id, hall, seg)]
                    for fact in envelope['body']['facts']:
                        end = position + fact['duration_ms']
                        entries.append({
                            'sequence': fact['sequence'],
                            'release_id': fact['release_id'],
                            'edition_id': fact['edition_id'],
                            'recording_id': fact['recording_id'],
                            'source': fact['source'],
                            'units': fact['units'],
                            'duration_ms': fact['duration_ms'],
                            'start_ms': position,
                            'end_ms': end,
                        })
                        position = end
                release = packet['releases'][hall]
                halls[hall] = {
                    'release_id': release['release_id'],
                    'edition_id': release['edition_id'],
                    'entries': entries,
                    'total_ms': position,
                }
            units = packet['releases']['A']['units']
            rendezvous = []
            for index, stop in enumerate(stops, start=1):
                completed_segment = index
                next_segment = index + 1
                stop_entry = {
                    'unit': units[stop],
                    'segment': completed_segment,
                    'next_segment': next_segment,
                    'evidence': [],
                    'grant': self._grant_ref(store, config, show_id, next_segment),
                }
                for hall in HALLS:
                    piece_id = completion_id(show_id, hall, completed_segment)
                    envelope = pieces[piece_id]
                    stop_entry['evidence'].append({
                        'hall': hall,
                        'piece_id': piece_id,
                        'sequence': envelope['body']['fact']['sequence'],
                    })
                rendezvous.append(stop_entry)
            review = ClosedReview(
                f'close-{show_id}', show_id, tuple(units), tuple(halls['A']['entries']),
                halls['A']['total_ms'], halls=halls, rendezvous=tuple(rendezvous),
            )
            archive.save(review)
            sessions.mark_closed(show_id, review.close_id)
            return review

    @staticmethod
    def _grant_ref(store, config, show_id: str, segment: int) -> dict:
        unified = config['policy'] == 'hall-a'
        piece_id = grant_id(show_id, 'A', segment, unified)
        row = store.get_piece(show_id, piece_id)
        if row is None and not unified:
            row = store.get_piece(show_id, grant_id(show_id, config['hall'], segment, False))
        if row is None:
            raise BusinessError(202, 'rendezvous_close_pending',
                                missing=[{'kind': 'grant', 'segment': segment}])
        return {'piece_id': row['piece_id'], 'hall': json.loads(row['envelope'])['body']['hall']}

    @staticmethod
    def _missing(store: RendezvousStore, config) -> list[dict]:
        show_id = config['show_id']
        stops = json.loads(config['stops'])
        segment_count = len(stops) + 1
        held = store.held_piece_ids(show_id)
        missing = []
        for segment in range(1, segment_count + 1):
            for hall in HALLS:
                piece_id = completion_id(show_id, hall, segment)
                if piece_id not in held:
                    missing.append({'kind': 'completion', 'hall': hall, 'segment': segment})
        for segment in range(2, segment_count + 1):
            unified = config['policy'] == 'hall-a'
            if unified:
                candidates = [grant_id(show_id, 'A', segment, True)]
            else:
                candidates = [grant_id(show_id, hall, segment, False) for hall in HALLS]
            if not any(piece_id in held for piece_id in candidates):
                missing.append({'kind': 'grant', 'segment': segment})
        own_played = PlayedLedger(store.db).list_for_show(show_id)
        packet = json.loads(config['packet'])
        expected_units = tuple(packet['releases'][config['hall']]['units'])
        coverage = check_played_coverage(expected_units, own_played)
        if not coverage.complete:
            missing.append({
                'kind': 'local_coverage',
                'missing_units': list(coverage.missing),
                'repeated': list(coverage.repeated),
                'unexpected': list(coverage.unexpected),
                'ordered': coverage.ordered,
            })
        if PlaybackQueue(store.db).head(show_id) is not None:
            missing.append({'kind': 'pending_queue'})
        return missing