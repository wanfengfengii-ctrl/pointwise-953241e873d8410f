from edit.proof import WorkingEdition, WorkingEditionStore
from service.seed import load_workday_sample
from source.scripts import ScriptStore
from tests.support import LiveShowCase, report_case


class PublicationTests(LiveShowCase):
    def setUp(self):
        super().setUp()
        with self.routes.editor.write() as db:
            ScriptStore(db).register('short', ['a', 'b', 'c'])
            WorkingEditionStore(db).save(WorkingEdition('short-edit', 'short', '滨河节选'))

    def register(self, recording_id, units, duration, *, status=201, script_id='short'):
        return self.call('POST', '/recordings', {
            'recording_id': recording_id, 'script_id': script_id, 'units': units,
            'duration_ms': duration, 'source': '节选采集底带',
        }, status=status)

    def proof(self, ids, *, edition='short-edit', status=200):
        return self.call('POST', '/proofs', {'edition_id': edition, 'recording_ids': ids}, status=status)

    def release(self, ids, *, edition='short-edit', status=201):
        return self.call('POST', '/releases', {'edition_id': edition, 'recording_ids': ids}, status=status)

    def test_register_proof_and_release(self):
        self.assertEqual(self.register('short-ab', ['a', 'b'], 600)['units'], ['a', 'b'])
        self.assertEqual(self.register('short-c', ['c'], 400)['duration_ms'], 400)
        ids = ['short-ab', 'short-c']
        proof = self.proof(ids)
        expected = {'coverage': ['a', 'b', 'c'], 'total_ms': 1000, 'issues': []}
        actual = {key: proof[key] for key in expected}
        self.assertEqual(actual, expected)
        frozen = self.release(ids)
        downstream = [item['recording_id'] for item in frozen['recordings']]
        self.assertEqual(downstream, ids)
        self.assertEqual(frozen['units'], ['a', 'b', 'c'])
        self.assertEqual(frozen['total_ms'], 1000)
        report_case('v1', [[ids[0], ['a', 'b'], 600], [ids[1], ['c'], 400]], expected, actual, ids, downstream,
                    ['source/intake.py', 'edit/proof.py', 'edit/releases.py'],
                    '按标注顺序展平两段，手加 600 + 400，并核对发行录音顺序。')

    def test_recording_bounds(self):
        partial = {'recording_id': 'unchecked', 'script_id': 'short', 'duration_ms': 600, 'units': ['a']}
        missing = self.call('POST', '/recordings', partial, status=400)
        self.assertEqual(missing['missing'], ['source'])
        self.assertEqual(self.proof(['unchecked'], status=404)['error'], 'recording_not_found')
        for duration in (0, -1, True, 1.5, 2**63):
            with self.subTest(duration=duration):
                self.assertEqual(self.register('unchecked', ['a'], duration, status=400)['error'], 'invalid_duration_ms')
                self.assertEqual(self.proof(['unchecked'], status=404)['error'], 'recording_not_found')
        for units, expected in [([], 'empty_recording_coverage'), (['z'], 'unknown_narration_unit'),
                                (['a', 'c'], 'noncontiguous_recording_coverage'),
                                (['b', 'a'], 'noncontiguous_recording_coverage')]:
            with self.subTest(units=units):
                self.assertEqual(self.register('unchecked', units, 200, status=422)['error'], expected)
                self.assertEqual(self.proof(['unchecked'], status=404)['error'], 'recording_not_found')
        self.assertEqual(self.register('unchecked', ['a'], 200, script_id='missing', status=404)['error'], 'script_not_found')
        self.assertEqual(self.register('unchecked', ['a'], 200)['recording_id'], 'unchecked')
        self.assertEqual(self.register('unchecked', ['a'], 300, status=409)['error'], 'recording_exists')
        self.assertEqual(self.proof(['unchecked'])['total_ms'], 200)

    def test_missing_repeated_and_wrong_order(self):
        for recording_id, units, duration in [('ab', ['a', 'b'], 600), ('bc', ['b', 'c'], 650),
                                              ('a-only', ['a'], 220), ('c-only', ['c'], 400)]:
            self.register(recording_id, units, duration)
        examples = [
            (['a-only', 'c-only'], ['a', 'c'], 620, [{'kind': 'missing', 'unit': 'b'}]),
            (['ab', 'bc'], ['a', 'b', 'b', 'c'], 1250, [{'kind': 'repeated', 'unit': 'b'}]),
            (['c-only', 'ab'], ['c', 'a', 'b'], 1000,
             [{'kind': 'out_of_order', 'unit': 'c', 'expected_unit': 'a'},
              {'kind': 'out_of_order', 'unit': 'a', 'expected_unit': 'b'},
              {'kind': 'out_of_order', 'unit': 'b', 'expected_unit': 'c'}]),
        ]
        for ids, coverage, total, issues in examples:
            with self.subTest(ids=ids):
                actual = self.proof(ids)
                self.assertEqual((actual['coverage'], actual['total_ms'], actual['issues']), (coverage, total, issues))
                denied = self.release(ids, status=422)
                self.assertEqual(denied['proof'], actual)
        blank = self.proof([])
        self.assertEqual((blank['coverage'], blank['total_ms']), ([], 0))
        self.assertEqual(blank['issues'], [{'kind': 'missing', 'unit': unit} for unit in 'abc'])
        self.assertEqual(self.proof(['ab', 'ab'])['total_ms'], 1200)
        self.assertEqual(self.proof(['old-ab', 'old-c'])['issues'][:2], [
            {'kind': 'foreign_recording', 'recording_id': 'old-ab'},
            {'kind': 'foreign_recording', 'recording_id': 'old-c'},
        ])
        self.assertEqual(self.proof([], edition='absent', status=404)['error'], 'edition_not_found')

    def test_release_rechecks_exact_current_input(self):
        for unit, duration in [('a', 160), ('b', 200), ('c', 400)]:
            self.register(f'short-{unit}', [unit], duration)
        full = ['short-a', 'short-b', 'short-c']
        self.assertEqual(self.proof(full)['issues'], [])
        old = self.release(full)
        short = ['short-a', 'short-c']
        before = self.proof(short)
        self.assertEqual(before['issues'], [{'kind': 'missing', 'unit': 'b'}])
        self.assertEqual(self.release(short, status=422)['proof'], before)
        with self.routes.editor.read() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM releases').fetchone()[0], len(self.sample.releases) + 1)
        self.call('POST', '/shows', {'show_id': 'frozen-short', 'release_id': old['release_id']}, status=201)
        self.assertEqual(self.play_next('frozen-short')['recording']['recording_id'], 'short-a')

    def test_sample_reopen_preserves_working_edit_and_frozen_release(self):
        ids = ['old-ab', 'old-c', 'old-d']
        old = self.sample.releases['original']
        self.assertTrue(self.sample.installed)
        with self.routes.editor.write() as db:
            WorkingEditionStore(db).save(WorkingEdition('original', 'short', '编辑已替换工作稿'))
        self.register('custom-a', ['a'], 255)
        self.reopen()
        again = load_workday_sample(self.routes.editor)
        self.assertFalse(again.installed)
        self.assertEqual(again.releases, self.sample.releases)
        actual = self.proof(['custom-a'], edition='original')
        self.assertEqual((actual['title'], actual['script_id'], actual['total_ms']), ('编辑已替换工作稿', 'short', 255))
        frozen = self.routes.read_release(old)
        self.assertEqual((frozen.title, frozen.script_id), ('滨河口述原发行', 'river-walk'))
        self.assertEqual([recording.recording_id for recording in frozen.recordings], ids)
        self.call('POST', '/shows', {'show_id': 'after-reset', 'release_id': old}, status=201)
        played = self.play_next('after-reset')
        self.assertEqual(played['release_id'], old)
        self.assertEqual(played['recording']['units'], ['a', 'b'])
        with self.routes.editor.read() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM releases').fetchone()[0], len(self.sample.releases))
