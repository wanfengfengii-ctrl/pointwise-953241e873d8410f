import unittest

from tests.rendezvous_support import RendezvousCase


class RendezvousIssueTests(unittest.TestCase, RendezvousCase):
    def setUp(self):
        self.sites, self.releases = self.open_halls()
        self.issuer = self.sites['issuer']

    def body(self, **overrides):
        body = {
            'request_id': 'iss-1', 'show_id': 'rv',
            'releases': {'A': self.releases['original'], 'B': self.releases['corrected']},
            'stops': ['c'],
        }
        body.update(overrides)
        return body

    def test_stop_c_issues_installable_packet_and_replays_idempotently(self):
        status, payload = self.issuer.request('POST', '/rendezvous/issue', self.body())
        self.assertEqual(status, 201)
        packet = payload['packet']
        self.assertEqual(payload['show_id'], 'rv')
        self.assertEqual(packet['policy'], 'local')
        self.assertEqual(packet['stops'], [2])
        self.assertEqual(set(packet['releases']), {'A', 'B'})
        for hall in ('A', 'B'):
            status, body = self.sites[hall].request('POST', '/rendezvous/install', {
                'request_id': f'in-{hall}', 'hall': hall, 'packet': packet})
            self.assertEqual(status, 201, body)
            self.assertEqual(body, {'show_id': 'rv', 'hall': hall})
        # 同号同参复领
        status, replay = self.issuer.request('POST', '/rendezvous/issue', self.body())
        self.assertEqual(status, 200)
        self.assertEqual(replay['packet'], packet)

    def test_stop_b_rejected_when_not_a_recording_boundary(self):
        status, payload = self.issuer.request(
            'POST', '/rendezvous/issue', self.body(show_id='rv-b', request_id='x', stops=['b']))
        self.assertEqual(status, 422)
        self.assertEqual(payload['error'], 'rendezvous_not_recording_boundary')
        # 双方都拿不到装场件：安装同 show 应 404
        status, body = self.sites['A'].request(
            'POST', '/rendezvous/install',
            {'request_id': 'in', 'hall': 'A', 'packet': {'show_id': 'rv-b'}})
        self.assertEqual(status, 400)

    def test_stop_must_precede_script_end_and_be_ordered_unique(self):
        for show, stops, code in (
            ('rv-d', ['d'], 422), ('rv-dup', ['c', 'c'], 422),
            ('rv-order', ['d', 'c'], 422), ('rv-empty', [], 400),
            ('rv-unknown', ['z'], 422),
        ):
            status, payload = self.issuer.request(
                'POST', '/rendezvous/issue', self.body(show_id=show, request_id=show, stops=stops))
            self.assertEqual(status, code, (stops, payload))

    def test_incompatible_releases_rejected_422(self):
        status, payload = self.issuer.request('POST', '/rendezvous/issue', self.body(
            show_id='rv-rel', request_id='r',
            releases={'A': self.releases['original'], 'B': self.releases['merged']}))
        self.assertEqual(status, 422)
        self.assertIn(payload['error'],
                      ('incompatible_rendezvous_releases', 'rendezvous_not_recording_boundary'))
        # 稿版不同的发行直接判不相容
        status, payload = self.issuer.request('POST', '/rendezvous/issue', self.body(
            show_id='rv-rel2', request_id='r2',
            releases={'A': self.releases['wide-original'], 'B': self.releases['corrected']}))
        self.assertEqual(status, 422)

    def test_same_show_keeps_fixed_parameters_with_409(self):
        self.issuer.request('POST', '/rendezvous/issue', self.body())
        # 改讲点（即使新讲点本身不相容）也是 409
        status, payload = self.issuer.request(
            'POST', '/rendezvous/issue', self.body(stops=['b']))
        self.assertEqual(status, 409)
        self.assertEqual(payload['error'], 'rendezvous_issue_conflict')
        # 换 request 号同场 -> 409
        status, _ = self.issuer.request(
            'POST', '/rendezvous/issue', self.body(request_id='other'))
        self.assertEqual(status, 409)

    def test_unknown_release_404_and_bad_fields_400(self):
        status, payload = self.issuer.request('POST', '/rendezvous/issue', self.body(
            show_id='rv-404', request_id='q', releases={'A': 'missing', 'B': self.releases['corrected']}))
        self.assertEqual(status, 404)
        self.assertEqual(payload['error'], 'release_not_found')
        status, _ = self.issuer.request('POST', '/rendezvous/issue', {**self.body(), 'extra': 1})
        self.assertEqual(status, 400)
        status, _ = self.issuer.request('POST', '/rendezvous/issue',
                                        {k: v for k, v in self.body().items() if k != 'stops'})
        self.assertEqual(status, 400)
        status, _ = self.issuer.request('POST', '/rendezvous/issue',
                                        self.body(releases={'A': self.releases['original']}))
        self.assertEqual(status, 400)


class RendezvousInstallTests(unittest.TestCase, RendezvousCase):
    def setUp(self):
        self.sites, self.releases = self.open_halls()
        self.packet = self.install_pair(self.sites, self.releases)

    def test_hall_is_fixed_and_packet_validated(self):
        a = self.sites['A']
        status, payload = a.request('POST', '/rendezvous/install',
                                    {'request_id': 'again', 'hall': 'B', 'packet': self.packet})
        self.assertEqual(status, 409)
        self.assertEqual(payload['error'], 'rendezvous_install_conflict')
        status, _ = a.request('POST', '/rendezvous/install',
                              {'request_id': 'bad-hall', 'hall': 'C', 'packet': self.packet})
        self.assertEqual(status, 400)
        status, _ = a.request('POST', '/rendezvous/install',
                              {'request_id': 'bad-packet', 'hall': 'A', 'packet': {}})
        self.assertEqual(status, 400)

    def test_original_show_entry_is_available_after_install(self):
        status, payload = self.sites['A'].request('GET', '/shows/rv')
        self.assertEqual(status, 200)
        self.assertEqual(payload['state'], 'loaded')
        self.assertEqual(payload['release_id'], self.packet['releases']['A']['release_id'])

    def test_rendezvous_progress_shape_without_side_effects(self):
        payload = self.progress(self.sites['A'], 'rv')
        self.assertEqual(payload['hall'], 'A')
        self.assertEqual(payload['policy'], 'local')
        self.assertEqual(payload['current_segment'], 1)
        self.assertEqual(payload['verified'], [])
        self.assertEqual(payload['missing'], [])
        self.assertEqual(payload['grants'], [])
        self.assertEqual(payload['outgoing'], [])
        # 查询不出声、不推进
        again = self.progress(self.sites['A'], 'rv')
        self.assertEqual(again, payload)


if __name__ == '__main__':
    unittest.main()
