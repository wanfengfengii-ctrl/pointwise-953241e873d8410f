from tests.support import LiveShowCase, report_case


class ReviewTests(LiveShowCase):
    def test_actual_duration_and_archive_survive_later_release(self):
        self.load()
        for _ in range(3):
            self.play_next()
        close_id = self.close()['close_id']
        first = self.review(close_id)
        self.assertEqual(first['coverage'], list('abcd'))
        expected = [
            ('old-ab', '采集团原录 A 面', ['a', 'b'], 600, 0, 600),
            ('old-c', '采集团原录 B 面上段', ['c'], 400, 600, 1000),
            ('old-d', '采集团原录 B 面末段', ['d'], 300, 1000, 1300),
        ]
        actual = [
            (entry['recording_id'], entry['source'], entry['units'], entry['duration_ms'], entry['start_ms'], entry['end_ms'])
            for entry in first['entries']
        ]
        self.assertEqual(actual, expected)
        self.assertEqual(first['total_ms'], 1300)
        newer = self.call('POST', '/releases', {
            'edition_id': 'corrected', 'recording_ids': ['new-a', 'new-bc', 'new-d'],
        }, status=201)
        self.assertEqual(newer['total_ms'], 1320)
        self.assertNotEqual(newer['release_id'], self.sample.releases['corrected'])
        self.reopen()
        repeated = self.review(close_id)
        self.assertEqual(repeated, first)
        self.assertEqual(self.review('missing', status=404)['error'], 'review_not_found')
        report_case('v8.actual_duration', {'actual_ms': [600, 400, 300], 'later_proof_ms': 1320},
                    1300, first['total_ms'], 1300, repeated['total_ms'],
                    ['show/close.py', 'review/duration.py', 'review/listening.py', 'review/archive.py'],
                    '原场三段手加为 1300 毫秒，后来发行独立。')

    def test_mixed_review_keeps_played_editions_and_sources(self):
        self.load()
        self.play_next()
        self.correct()
        self.play_next()
        self.play_next()
        review = self.review(self.close()['close_id'])
        old = self.sample.releases['original']
        new = self.sample.releases['corrected']
        expected = [
            (1, old, 'original', 'old-ab', ['a', 'b'], '采集团原录 A 面', 0, 600),
            (2, old, 'original', 'old-c', ['c'], '采集团原录 B 面上段', 600, 1000),
            (3, new, 'corrected', 'new-d', ['d'], '校订室 D 单元复录', 1000, 1350),
        ]
        keys = ('sequence', 'release_id', 'edition_id', 'recording_id', 'units', 'source', 'start_ms', 'end_ms')
        actual = [tuple(entry[key] for key in keys) for entry in review['entries']]
        self.assertEqual(actual, expected)
        self.assertEqual(review['total_ms'], 1350)
        self.assertEqual(review['coverage'], list('abcd'))
        self.assertEqual(self.review(review['close_id']), review)

    def test_close_requires_last_actual_play_and_replays_closed_receipt(self):
        self.load()
        self.play_next()
        self.play_next()
        self.advance('queue')
        early = self.close(status=409)
        self.assertEqual(early['error'], 'incomplete_playback')
        self.assertEqual(early['coverage']['missing'], ['d'])
        self.assertEqual(early['first_pending'], 3)
        self.assertEqual(self.review('close-tour', status=404)['error'], 'review_not_found')
        self.assertEqual(self.status()['state'], 'in_progress')
        last = self.advance('play', op='last-real-play')
        closed = self.close()
        self.assertEqual(self.close(), closed)
        snapshot = self.review(closed['close_id'])
        self.assertEqual(snapshot['coverage'], list('abcd'))
        self.assertEqual(self.status()['state'], 'closed')
        self.assertEqual(self.advance('queue', status=409)['error'], 'show_closed')
        self.assertEqual(self.advance('play', status=409)['error'], 'show_closed')
        self.assertEqual(self.advance('play', op='last-real-play'), last)
        self.assertEqual(len(self.status()['played']), 3)
        self.assertEqual(self.review(closed['close_id']), snapshot)
