import unittest

from tests.rendezvous_support import RendezvousCase


class RendezvousReviewTests(unittest.TestCase, RendezvousCase):
    policy = 'local'

    def setUp(self):
        self.sites, self.releases = self.open_halls()
        self.a, self.b = self.sites['A'], self.sites['B']
        self.install_pair(self.sites, self.releases)

    def _play_all_and_swap(self):
        # 段1
        self.play(self.a, 'rv', 'q-ab', 'p-ab')
        self.play(self.a, 'rv', 'q-c', 'p-c')
        self.play(self.b, 'rv', 'q-a', 'p-a')
        self.play(self.b, 'rv', 'q-bc', 'p-bc')
        self.transfer(self.b, self.a, 'rv', 'completion', 1, 'bx1', hall='B')
        self.transfer(self.a, self.b, 'rv', 'completion', 1, 'ax1', hall='A')
        # 段2
        self.play(self.a, 'rv', 'q-d', 'p-d')
        self.play(self.b, 'rv', 'q-d', 'p-d')
        self.transfer(self.b, self.a, 'rv', 'completion', 2, 'bx2', hall='B')
        self.transfer(self.a, self.b, 'rv', 'completion', 2, 'ax2', hall='A')

    def test_close_returns_202_until_both_halls_fully_verified(self):
        self.play(self.a, 'rv', 'q-ab', 'p-ab')
        self.play(self.a, 'rv', 'q-c', 'p-c')
        self.play(self.b, 'rv', 'q-a', 'p-a')
        self.play(self.b, 'rv', 'q-bc', 'p-bc')
        self.transfer(self.b, self.a, 'rv', 'completion', 1, 'bx1', hall='B')
        self.transfer(self.a, self.b, 'rv', 'completion', 1, 'ax1', hall='A')
        # 只有甲播完 d，乙未播
        self.play(self.a, 'rv', 'q-d', 'p-d')
        status, payload = self.a.request('POST', '/shows/rv/close', {})
        self.assertEqual(status, 202)
        self.assertEqual(payload['error'], 'rendezvous_close_pending')
        missing = {(item['kind'], item.get('hall'), item.get('segment')) for item in payload['missing']}
        self.assertIn(('completion', 'B', 2), missing)

    def test_review_holds_both_halls_entries_ms_and_rendezvous_evidence(self):
        self._play_all_and_swap()
        status, closed = self.a.request('POST', '/shows/rv/close', {})
        self.assertEqual(status, 200)
        status, review = self.a.request('GET', '/reviews/' + closed['close_id'])
        self.assertEqual(status, 200)
        self.assertEqual(review['close_id'], closed['close_id'])
        self.assertEqual(review['show_id'], 'rv')
        self.assertEqual(set(review['halls']), {'A', 'B'})
        self.assertEqual(review['halls']['A']['total_ms'], 1300)
        self.assertEqual(review['halls']['B']['total_ms'], 1320)
        # 分厅按实播序保留发行、录音、出处和毫秒
        a_entries = review['halls']['A']['entries']
        self.assertEqual([e['recording_id'] for e in a_entries], ['old-ab', 'old-c', 'old-d'])
        self.assertEqual([e['source'] for e in a_entries],
                         ['采集团原录 A 面', '采集团原录 B 面上段', '采集团原录 B 面末段'])
        self.assertEqual([(e['start_ms'], e['end_ms']) for e in a_entries],
                         [(0, 600), (600, 1000), (1000, 1300)])
        b_entries = review['halls']['B']['entries']
        self.assertEqual([e['recording_id'] for e in b_entries], ['new-a', 'new-bc', 'new-d'])
        self.assertEqual([(e['start_ms'], e['end_ms']) for e in b_entries],
                         [(0, 280), (280, 970), (970, 1320)])
        # c 后会合指向两厅各自第 2 条实播
        rendezvous = review['rendezvous']
        self.assertEqual(len(rendezvous), 1)
        stop = rendezvous[0]
        self.assertEqual(stop['unit'], 'c')
        self.assertEqual(stop['segment'], 1)
        self.assertEqual({e['hall']: e['sequence'] for e in stop['evidence']}, {'A': 2, 'B': 2})
        # 每次放行可追到双方原执
        for evidence in stop['evidence']:
            self.assertTrue(evidence['piece_id'].startswith('completion|rv|'))
        # 顶层兼容字段取甲厅
        self.assertEqual(review['total_ms'], 1300)
        self.assertEqual(review['entries'], a_entries)

    def test_reopen_replays_same_review_and_each_grant_is_traceable(self):
        self._play_all_and_swap()
        status, closed = self.a.request('POST', '/shows/rv/close', {})
        close_id = closed['close_id']
        status, first = self.a.request('GET', '/reviews/' + close_id)
        self.a.reopen()
        status, again = self.a.request('GET', '/reviews/' + close_id)
        self.assertEqual(status, 200)
        self.assertEqual(again, first)
        # 重收场复领原号
        status, reclosed = self.a.request('POST', '/shows/rv/close', {})
        self.assertEqual(reclosed['close_id'], close_id)
        # 放行件依据双方完成原件
        progress = self.progress(self.a, 'rv')
        grant = progress['grants'][0]['envelope']['body']
        self.assertEqual(grant['basis'], ['completion|rv|A|1', 'completion|rv|B|1'])


if __name__ == '__main__':
    unittest.main()
