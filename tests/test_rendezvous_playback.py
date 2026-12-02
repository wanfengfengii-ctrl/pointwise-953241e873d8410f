import unittest
from http.client import RemoteDisconnected

from tests.rendezvous_support import RendezvousCase


class RendezvousPlaybackTests(unittest.TestCase, RendezvousCase):
    policy = 'local'

    def setUp(self):
        self.sites, self.releases = self.open_halls()
        self.a, self.b = self.sites['A'], self.sites['B']
        self.packet = self.install_pair(self.sites, self.releases)
        self.issuer = self.sites['issuer']

    def test_segment_boundary_gates_first_claim_until_both_proofs_held(self):
        # 甲播齐段1（[a,b]、[c]），乙只播 [a]
        self.play(self.a, 'rv', 'q-ab', 'p-ab')
        self.play(self.a, 'rv', 'q-c', 'p-c')
        self.play(self.b, 'rv', 'q-a', 'p-a')
        # 甲首领 d -> 202，且不产生排播承诺
        status, payload = self.a.request('POST', '/shows/rv/play',
                                         {'operation_id': 'q-d', 'action': 'queue'})
        self.assertEqual(status, 202)
        self.assertEqual(payload['error'], 'rendezvous_pending')
        kinds = {(item['kind'], item['hall'], item['segment']) for item in payload['missing']}
        self.assertIn(('completion', 'B', 1), kinds)
        self.assertIn(('grant', 'A', 2), kinds)
        status, show = self.a.request('GET', '/shows/rv')
        self.assertEqual(show['pending'], [])
        progress = self.progress(self.a, 'rv')
        self.assertEqual(progress['current_segment'], 1)

    def test_lost_reply_then_reopen_replays_single_play_and_piece_transfers(self):
        self.play(self.a, 'rv', 'q-ab', 'p-ab')
        self.play(self.a, 'rv', 'q-c', 'p-c')
        self.play(self.b, 'rv', 'q-a', 'p-a')
        # 乙排入 [b,c]，播放时丢响应
        self.b.request('POST', '/shows/rv/play', {'operation_id': 'q-bc', 'action': 'queue'})
        self.b.server.hold_reply = ('POST', '/shows/rv/play')
        with self.assertRaises(RemoteDisconnected):
            self.b.request('POST', '/shows/rv/play', {'operation_id': 'p-bc', 'action': 'play'})
        status, show = self.b.request('GET', '/shows/rv')
        self.assertEqual(show['played_units'], 3)
        # 重开原号复领：只得到一次实播
        self.b.reopen()
        status, replay = self.b.request('POST', '/shows/rv/play',
                                        {'operation_id': 'p-bc', 'action': 'play'})
        self.assertEqual(status, 200)
        self.assertEqual(replay['segment']['sequence'], 2)
        status, show = self.b.request('GET', '/shows/rv')
        self.assertEqual(len(show['played']), 2)
        # 乙段1完成原件可转交
        outgoing = self.progress(self.b, 'rv')['outgoing']
        self.assertTrue(any(o['kind'] == 'completion' and o['segment'] == 1 for o in outgoing))

    def test_pending_request_replays_after_pieces_arrive_and_grants_auto_sync(self):
        self.play(self.a, 'rv', 'q-ab', 'p-ab')
        self.play(self.a, 'rv', 'q-c', 'p-c')
        self.play(self.b, 'rv', 'q-a', 'p-a')
        # 202 待件
        status, _ = self.a.request('POST', '/shows/rv/play',
                                   {'operation_id': 'q-d', 'action': 'queue'})
        self.assertEqual(status, 202)
        self.play(self.b, 'rv', 'q-bc', 'p-bc')
        # 互换段1完成件
        self.assertEqual(self.transfer(self.b, self.a, 'rv', 'completion', 1, 'bx1', hall='B')[0], 200)
        self.assertEqual(self.transfer(self.a, self.b, 'rv', 'completion', 1, 'ax1', hall='A')[0], 200)
        # 两厅各自生成段2独立放行件
        for site in (self.a, self.b):
            grants = self.progress(site, 'rv')['grants']
            self.assertEqual([g['segment'] for g in grants], [2])
            self.assertFalse(grants[0]['envelope']['body']['unified'])
        self.assertEqual(self.progress(self.a, 'rv')['current_segment'], 2)
        # 原号续领成功，且不新增承诺
        status, queued = self.a.request('POST', '/shows/rv/play',
                                        {'operation_id': 'q-d', 'action': 'queue'})
        self.assertEqual(status, 200)
        self.assertEqual(queued['segment']['recording']['recording_id'], 'old-d')
        status, again = self.a.request('POST', '/shows/rv/play',
                                       {'operation_id': 'q-d', 'action': 'queue'})
        self.assertEqual(status, 200)
        self.assertEqual(again, queued)

    def test_foreign_and_tampered_pieces_are_conflicts_bad_shape_is_400(self):
        self.play(self.a, 'rv', 'q-ab', 'p-ab')
        self.play(self.a, 'rv', 'q-c', 'p-c')
        comp = next(o['piece'] for o in self.progress(self.a, 'rv')['outgoing']
                    if o['kind'] == 'completion' and o['segment'] == 1)
        # 篡改签名 -> 409
        tampered = __import__('json').loads(__import__('json').dumps(comp))
        tampered['body']['segment'] = 9
        status, payload = self.a.request('POST', '/shows/rv/rendezvous',
                                         {'request_id': 'tamper', 'piece': tampered})
        self.assertEqual(status, 409)
        self.assertEqual(payload['error'], 'piece_signature_mismatch')
        # 结构坏 -> 400
        status, _ = self.a.request('POST', '/shows/rv/rendezvous',
                                   {'request_id': 'shape', 'piece': {'body': {}}})
        self.assertEqual(status, 400)
        # 另场真实件串场 -> 409（用本场 secret 签名但 show_id 属于另场，命中串场校验）
        from rendezvous.model import build_completion
        self.install_pair(self.sites, self.releases, show_id='rv2', request_id='iss-2')
        envelope = build_completion(
            self.packet['secret'], 'rv2', 'A', 1, self.packet['releases']['A']['release_id'],
            [{'sequence': 1, 'recording_id': 'old-ab', 'edition_id': 'original',
              'release_id': self.packet['releases']['A']['release_id'], 'source': 'x',
              'units': ['a', 'b'], 'duration_ms': 600, 'start': 0, 'end': 2}])
        status, payload = self.a.request('POST', '/shows/rv/rendezvous',
                                         {'request_id': 'cross', 'piece': envelope})
        self.assertEqual(status, 409)
        self.assertEqual(payload['error'], 'piece_wrong_show')

    def test_corrections_on_rendezvous_show_are_409_and_b_close_is_409(self):
        status, payload = self.a.request('POST', '/shows/rv/corrections', {
            'request_id': 'c1', 'old_release_id': self.releases['original'],
            'new_release_id': self.releases['corrected'], 'first_changed_unit': 'd'})
        self.assertEqual(status, 409)
        self.assertEqual(payload['error'], 'rendezvous_correction_rejected')
        status, _ = self.b.request('POST', '/shows/rv/close', {})
        self.assertEqual(status, 409)


if __name__ == '__main__':
    unittest.main()
