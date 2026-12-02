import unittest

from tests.rendezvous_support import RendezvousCase


class UnifiedGrantPolicyTests(unittest.TestCase, RendezvousCase):
    policy = 'hall-a'

    def setUp(self):
        self.sites, self.releases = self.open_halls()
        self.a, self.b = self.sites['A'], self.sites['B']
        self.packet = self.install_pair(self.sites, self.releases)
        self.assertEqual(self.packet['policy'], 'hall-a')

    def _play_segment_one(self):
        self.play(self.a, 'rv', 'q-ab', 'p-ab')
        self.play(self.a, 'rv', 'q-c', 'p-c')
        self.play(self.b, 'rv', 'q-a', 'p-a')
        self.play(self.b, 'rv', 'q-bc', 'p-bc')

    def _drive_to_installed_grant(self):
        self._play_segment_one()
        self.transfer(self.a, self.b, 'rv', 'completion', 1, 'ax1', hall='A')
        self.transfer(self.b, self.a, 'rv', 'completion', 1, 'bx1', hall='B')
        # 仅甲厅生成统一放行件，乙厅不自行发件
        grants_a = self.progress(self.a, 'rv')['grants']
        self.assertEqual(len(grants_a), 1)
        self.assertTrue(grants_a[0]['envelope']['body']['unified'])
        unified_id = grants_a[0]['piece_id']
        self.assertEqual(self.progress(self.b, 'rv')['grants'], [])
        # 甲停机、乙无放行件：首领 d -> 202
        self.a.stop()
        status, payload = self.b.request('POST', '/shows/rv/play',
                                         {'operation_id': 'q-d', 'action': 'queue'})
        self.assertEqual(status, 202)
        self.assertEqual(payload['error'], 'rendezvous_pending')
        # 甲重开，转交统一放行件，乙装妥
        self.a.start()
        grant_piece = next(o['piece'] for o in self.progress(self.a, 'rv')['outgoing']
                           if o['kind'] == 'grant')
        status, accepted = self.b.request('POST', '/shows/rv/rendezvous',
                                          {'request_id': 'g1', 'piece': grant_piece})
        self.assertEqual(status, 200)
        self.assertEqual(accepted['status'], 'accepted')
        # 再停甲：乙凭已装妥件沿原号续领
        self.a.stop()
        status, queued = self.b.request('POST', '/shows/rv/play',
                                        {'operation_id': 'q-d', 'action': 'queue'})
        self.assertEqual(status, 200)
        self.assertEqual(queued['segment']['recording']['recording_id'], 'new-d')
        status, played = self.b.request('POST', '/shows/rv/play',
                                        {'operation_id': 'p-d', 'action': 'play'})
        self.assertEqual(status, 200)
        self.assertEqual(played['segment']['recording']['recording_id'], 'new-d')
        self.a.start()
        return unified_id

    def test_b_pending_until_unified_grant_installed_then_works_while_a_stopped(self):
        unified_id = self._drive_to_installed_grant()
        self.assertEqual(unified_id, 'grant|rv|*|2')

    def test_review_references_single_shared_grant_for_both_halls(self):
        unified_id = self._drive_to_installed_grant()
        self.play(self.a, 'rv', 'q-d', 'p-d')
        self.transfer(self.b, self.a, 'rv', 'completion', 2, 'bx2', hall='B')
        self.transfer(self.a, self.b, 'rv', 'completion', 2, 'ax2', hall='A')
        status, closed = self.a.request('POST', '/shows/rv/close', {})
        self.assertEqual(status, 200)
        status, review = self.a.request('GET', '/reviews/' + closed['close_id'])
        self.assertEqual(status, 200)
        self.assertEqual(review['halls']['A']['total_ms'], 1300)
        self.assertEqual(review['halls']['B']['total_ms'], 1320)
        self.assertEqual(review['rendezvous'][0]['grant']['piece_id'], unified_id)
        # 统一发件口径两厅引用同一件
        self.assertEqual(unified_id, 'grant|rv|*|2')


if __name__ == '__main__':
    unittest.main()
