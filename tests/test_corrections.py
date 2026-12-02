from collections import Counter
from http.client import RemoteDisconnected

from tests.support import LiveShowCase, report_case


class CorrectionTests(LiveShowCase):
    def test_late_splice(self):
        self.load()
        first = self.play_next()
        pending = self.correct()
        second = self.play_next()
        prefix = first['recording']['units'] + second['recording']['units']
        for unit, count in Counter(prefix).items():
            self.assertEqual(count, 1, f'REPEATED_NARRATION_UNIT:{unit}')
        third = self.play_next()
        actual = [segment['recording']['recording_id'] for segment in (first, second, third)]
        for unit, count in Counter(prefix + third['recording']['units']).items():
            self.assertEqual(count, 1, f'REPEATED_NARRATION_UNIT:{unit}')
        self.assertEqual(actual, ['old-ab', 'old-c', 'new-d'])
        self.assertEqual(pending['status'], 'pending')
        receipt = self.receipt()
        self.assertEqual((receipt['status'], receipt['cut'], receipt['first_sequence']), ('succeeded', 3, 3))
        review = self.review(self.close()['close_id'])
        self.assertEqual(review['coverage'], list('abcd'))
        self.assertEqual(review['total_ms'], 1350)
        report_case('v5', {'played': ['a', 'b'], 'first_changed': 'd',
                            'old': [['a', 'b'], ['c'], ['d']], 'new': [['a'], ['b', 'c'], ['d']]},
                    ['old-ab', 'old-c', 'new-d'], actual, list('abcd'), review['coverage'],
                    ['edit/corrections.py', 'play/splice.py', 'play/advance.py', 'show/close.py'],
                    '两版在 c 后有共同整段边界，且此处是 d 开始位置。')

    def test_receipt_waits_for_new_audio_to_play(self):
        self.load()
        self.play_next()
        pending = self.correct()
        self.assertEqual(pending, self.receipt())
        self.assertEqual(pending['status'], 'pending')
        self.assertNotIn('cut', pending)
        self.assertEqual(self.play_next()['recording']['recording_id'], 'old-c')
        self.assertEqual(self.receipt(), pending)
        promised = self.advance('queue')['segment']
        self.assertEqual(promised['recording']['recording_id'], 'new-d')
        self.assertEqual(self.receipt(), pending)
        self.assertEqual(self.correct(), pending)
        self.assertEqual(self.status()['playing_release_id'], self.sample.releases['original'])
        first_new = self.advance('play')['segment']
        success = self.receipt()
        self.assertEqual((success['cut'], success['first_sequence']), (first_new['start'], first_new['sequence']))
        self.assertEqual(success['status'], 'succeeded')
        self.assertEqual(first_new['correction_id'], success['request_id'])
        self.assertEqual(self.status()['playing_release_id'], self.sample.releases['corrected'])

    def test_merged_new_release_rejected_old_show_continues(self):
        self.load()
        self.play_next()
        body = self.correction_body(new='merged')
        denied = self.correct(body, status=409)
        self.assertEqual(denied['error'], 'no_splice_boundary')
        arrived = self.receipt()
        self.assertEqual(arrived['status'], 'rejected')
        self.assertEqual(arrived['reason'], 'no_splice_boundary')
        self.assertNotIn('first_sequence', arrived)
        self.assertEqual(self.correct(body, status=409), denied)
        last_two = [self.play_next()['recording']['recording_id'] for _ in range(2)]
        self.assertEqual(last_two, ['old-c', 'old-d'])
        self.assertEqual(self.review(self.close()['close_id'])['coverage'], list('abcd'))

    def test_frontier_distinguishes_same_played_prefix(self):
        for show in ['available', 'promised']:
            self.load(show)
            self.play_next(show)
            self.play_next(show)
        old_d = self.advance('queue', show='promised')['segment']
        self.assertEqual(old_d['recording']['recording_id'], 'old-d')
        self.assertEqual(self.status('available')['played'], self.status('promised')['played'])
        self.assertEqual(self.status('available')['committed_units'], 3)
        self.assertEqual(self.status('promised')['committed_units'], 4)
        self.assertEqual(self.correct(show='available')['status'], 'pending')
        self.assertEqual(self.correct(show='promised', status=409)['error'], 'no_splice_boundary')
        self.assertEqual(self.receipt('promised')['status'], 'rejected')
        self.assertEqual(self.status('promised')['pending'], [old_d])
        switched = self.play_next('available')
        retained = self.advance('play', show='promised')['segment']
        self.assertEqual((switched['recording']['recording_id'], retained['recording']['recording_id']), ('new-d', 'old-d'))
        self.assertEqual(self.receipt('available')['first_sequence'], switched['sequence'])
        for show, edition in [('available', 'corrected'), ('promised', 'original')]:
            review = self.review(self.close(show)['close_id'])
            self.assertEqual(review['entries'][-1]['release_id'], self.sample.releases[edition])

    def test_pending_old_recording_cannot_be_split(self):
        self.load(edition='wide-original')
        self.play_next()
        pending = self.advance('queue')['segment']
        self.assertEqual(self.status()['played_units'], 2)
        self.assertEqual(pending['recording']['units'], ['c', 'd'])
        denied = self.correct(self.correction_body(old='wide-original'), status=409)
        self.assertEqual(denied['reason'], 'no_splice_boundary')
        self.assertEqual(self.status()['pending'], [pending])
        self.assertEqual(self.advance('play')['segment']['recording']['units'], ['c', 'd'])
        self.assertEqual(self.review(self.close()['close_id'])['coverage'], list('abcd'))

    def test_lost_first_play_reply_reopens_and_resolves_original_request(self):
        self.load()
        self.play_next()
        original = self.correction_body()
        self.assertEqual(self.correct(original)['status'], 'pending')
        self.play_next()
        self.advance('queue')
        self.server.hold_reply = ('POST', '/shows/tour/play')
        with self.assertRaises(RemoteDisconnected):
            self.advance('play', op='lost-first-new')
        self.reopen()
        observed = self.status()
        self.assertEqual(len(observed['played']), 3)
        self.assertEqual(observed['played'][-1]['recording']['recording_id'], 'new-d')
        settled = self.receipt()
        self.assertEqual((settled['status'], settled['cut'], settled['first_sequence']), ('succeeded', 3, 3))
        self.assertEqual(self.correct(original), settled)
        conflict = self.correct({**original, 'first_changed_unit': 'c'}, status=409)
        self.assertEqual(conflict['error'], 'correction_parameters_conflict')
        self.assertEqual(self.advance('play', op='lost-first-new')['segment'], observed['played'][-1])
        self.assertEqual(self.status()['played'], observed['played'])
        review = self.review(self.close()['close_id'])
        self.assertEqual([entry['recording_id'] for entry in review['entries']].count('new-d'), 1)
        self.assertEqual(review['coverage'], list('abcd'))
        self.reopen()
        self.assertEqual(self.correct(original), settled)

    def test_correction_identity_errors_leave_valid_request_available(self):
        self.load()
        self.play_next()
        wrong = self.correct(self.correction_body(old='wide-original'), status=409)
        self.assertEqual(wrong['error'], 'wrong_scene_release')
        invalid = self.correct(self.correction_body(first='unknown'), status=422)
        self.assertEqual(invalid['error'], 'unknown_first_changed_unit')
        self.assertEqual(self.call('GET', '/shows/tour/corrections/change', status=404)['error'], 'correction_not_found')
        self.assertEqual(self.correct()['status'], 'pending')
        another = self.correct(self.correction_body(request='another'), status=409)
        self.assertEqual(another['error'], 'show_correction_already_exists')
