from tests.support import LiveShowCase


class PlaybackTests(LiveShowCase):
    def test_load_queue_and_play_are_separate_facts(self):
        self.assertEqual(self.load()['state'], 'loaded')
        self.assertEqual(self.advance('play', status=409)['error'], 'nothing_queued')
        self.assertEqual(self.status()['state'], 'loaded')
        queued = self.advance('queue')['segment']
        self.assertEqual(queued['recording']['recording_id'], 'old-ab')
        opened = self.status()
        self.assertEqual(opened['state'], 'open')
        self.assertEqual((opened['committed_units'], opened['played_units']), (2, 0))
        self.assertEqual(opened['pending'], [queued])
        self.assertEqual(opened['played'], [])
        played = self.advance('play')['segment']
        self.assertEqual((played['sequence'], played['queue_number']), (1, 1))
        self.assertEqual(played['recording'], queued['recording'])
        progress = self.status()
        self.assertEqual(progress['state'], 'in_progress')
        self.assertEqual((progress['committed_units'], progress['played_units']), (2, 2))
        self.assertEqual((progress['pending'], progress['played']), ([], [played]))

    def test_unknown_release_does_not_claim_show(self):
        denied = self.call('POST', '/shows', {'show_id': 'tour', 'release_id': 'work-draft'}, status=404)
        self.assertEqual(denied['error'], 'release_not_found')
        self.assertEqual(self.call('GET', '/shows/tour', status=404)['error'], 'show_not_found')
        self.assertEqual(self.advance('queue', status=404)['error'], 'show_not_found')
        self.assertEqual(self.load()['release_id'], self.sample.releases['original'])

    def test_conflicting_load_keeps_frozen_release(self):
        original = self.load()
        denied = self.call('POST', '/shows', {
            'show_id': 'tour', 'release_id': self.sample.releases['corrected'],
        }, status=409)
        self.assertEqual(denied['error'], 'show_already_loaded')
        self.assertEqual(self.status()['release_id'], original['release_id'])
        self.assertEqual(self.play_next()['recording']['recording_id'], 'old-ab')

    def test_operation_replay_does_not_advance_queue(self):
        self.load()
        self.advance('queue', op='queue-first')
        first = self.advance('play', op='play-first')
        second_commitment = self.advance('queue', op='queue-second')['segment']
        self.assertEqual(self.advance('play', op='play-first'), first)
        self.assertEqual(self.advance('queue', op='play-first', status=409)['error'], 'operation_parameters_conflict')
        unchanged = self.status()
        self.assertEqual(unchanged['played'], [first['segment']])
        self.assertEqual(unchanged['pending'], [second_commitment])
        next_play = self.advance('play', op='play-second')['segment']
        self.assertEqual((next_play['sequence'], next_play['recording']['units']), (2, ['c']))
