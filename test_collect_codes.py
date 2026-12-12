"""Offline tests. HTML below is a simulation, not a capture of the live site."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import collect_codes as collector

PAGE = '''Version 4.0 Livestream Codes
NEWFEDERATION
Active
13 Dec 2026, 16:00 UTC
OTHER2026 Active
OLD2026 Expired
'''
UPSTREAM = '''
from datetime import datetime, timezone, timedelta
CODES = ['NEWFEDERATION', 'CHAPTEROFTHEYEAR', 'MECHREADY']
EXPIRE_AT = datetime(2026, 12, 14, tzinfo=timezone(timedelta(hours=8)))
'''


class SourceTests(unittest.TestCase):
    def test_html_and_copied_text(self):
        html = '''<head><title>HEADCODE Active</title></head>
        <script>JSCODE Active</script><style>CSSCODE Active</style>
        <h2>Version 4.0 Livestream Codes</h2>
        <b>NEWFEDERATION</b><span>Active</span><p>13 Dec 2026, 16:00&nbsp;UTC</p>
        <div>OTHER2026</div><div>Active</div><div>OLD2026 Expired</div>'''
        result = collector.parse_prydwen(html)
        self.assertEqual(result, collector.parse_prydwen(PAGE))
        self.assertEqual(set(result), {'NEWFEDERATION', 'OTHER2026'})
        self.assertEqual(result['NEWFEDERATION'].isoformat(), '2026-12-13T16:00:00+00:00')
        self.assertIsNone(result['OTHER2026'])

    def test_case_insensitive_codes(self):
        page = collector.parse_prydwen('newfederation Active')
        upstream = collector.parse_ok_ww(UPSTREAM)
        result = collector.candidates(page, upstream, {'NEWFEDERATION'})
        shared = [row for row in result['candidates'] if len(row['sources']) == 2]
        self.assertEqual([row['code'] for row in shared], ['NEWFEDERATION'])
        self.assertFalse(shared[0]['isNew'])
        sample = dict(code='newfederation', verified=False, regions=[], expiresAt=None, sources=['test'])
        with self.assertRaises(ValueError):
            collector.check_manifest({'schema': 1, 'codes': [sample, dict(sample, code='NEWFEDERATION')]})

    def test_missing_active_codes(self):
        for source in ('', '<script>NOTACODE Active</script>', 'Codes Active', 'OLD2026 Expired'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                collector.parse_prydwen(source)

    def test_static_assignments_only(self):
        upstream = UPSTREAM + '\nraise RuntimeError("must not run")\n'
        result = collector.parse_ok_ww(upstream)
        self.assertEqual(set(result), {'NEWFEDERATION', 'CHAPTEROFTHEYEAR', 'MECHREADY'})
        self.assertEqual(result['NEWFEDERATION'].isoformat(), '2026-12-14T00:00:00+08:00')

    def test_reject_dynamic_data_and_unknown_format(self):
        for source in ('CODES = make_codes()\nEXPIRE_AT = None',
                       UPSTREAM.replace('hours=8', 'hours=calculate_offset()'),
                       UPSTREAM.replace('tzinfo=', 'other='), UPSTREAM + 'CODES = []',
                       'CODES = ["CODE2026"]', 'CODES = []\nEXPIRE_AT = None'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                collector.parse_ok_ww(source)

    def test_comparison_never_approves_candidates(self):
        report = collector.candidates(collector.parse_prydwen(PAGE),
                                      collector.parse_ok_ww(UPSTREAM), {'NEWFEDERATION'})
        rows = {row['code']: row for row in report['candidates']}
        self.assertNotIn('codes', report)
        for row in rows.values():
            self.assertIs(row['verified'], False)
            self.assertEqual(row['regions'], [])
        common = rows['NEWFEDERATION']
        self.assertFalse(common['isNew'])
        self.assertEqual(common['sources'], [collector.PRYDWEN, collector.OK_WW])
        self.assertEqual(common['expiresAt'], '2026-12-14T00:00:00+08:00')
        self.assertNotIn('expiryConflict', common)
        self.assertTrue(rows['OTHER2026']['isNew'])
        self.assertEqual(rows['OTHER2026']['sources'], [collector.PRYDWEN])
        self.assertNotIn('expiresAt', rows['OTHER2026'])
        self.assertEqual(rows['MECHREADY']['sources'], [collector.OK_WW])

    def test_mismatched_dates_are_not_resolved_automatically(self):
        report = collector.candidates(collector.parse_prydwen(PAGE.replace('16:00', '15:00')),
                                      collector.parse_ok_ww(UPSTREAM), set())
        common = next(r for r in report['candidates'] if r['code'] == 'NEWFEDERATION')
        self.assertEqual(len(common['expiryConflict']), 2)
        self.assertNotIn('expiresAt', common)


class ReleaseTests(unittest.TestCase):
    module = UPSTREAM.replace('2026, 12, 14', '2099, 12, 14').replace(
        'CODES = ', '# Livestream. They expire 2099-12-14 00:00 UTC+8 on every server.\nCODES = ')

    def collect(self, page='', module=None, **metadata):
        release = dict(tag_name='v3.8.28', draft=False, prerelease=False, published_at='2026-12-11T22:04:18Z')
        data = [json.dumps(release | metadata), module or self.module]
        with patch.object(collector, 'read_source', side_effect=data) as read:
            report = collector.release_candidates(collector.parse_prydwen(page) if page else {}, set())
        self.assertEqual(read.call_args_list[0].args[0], collector.LATEST)
        self.assertIn('/v3.8.28/src/task/redeem_codes.py', read.call_args_list[1].args[0])
        return {row['code']: row for row in report['candidates']}

    def test_trust_only_published_codes(self):
        rows = self.collect('OTHER2026 Active')
        for code in ('NEWFEDERATION', 'CHAPTEROFTHEYEAR', 'MECHREADY'):
            self.assertTrue(rows[code]['verified'])
            self.assertEqual(rows[code]['regions'], ['cn', 'global'])
            self.assertIn('/blob/v3.8.28/', rows[code]['sources'][0])
        self.assertFalse(rows['OTHER2026']['verified'])
        self.assertEqual(rows['OTHER2026']['regions'], [])

    def test_release_metadata_required(self):
        for changes in ({'draft': True}, {'prerelease': True}, {'published_at': None},
                        {'tag_name': 'master'}, {'tag_name': 'v3.8.28-rc1'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.collect(**changes)

    def test_unknown_scope_or_expiry_stays_pending(self):
        for text in (self.module.replace('every server', 'one server'),
                     self.module.replace('00:00', '01:00'), self.module.replace('2099', '2001'),
                     self.module.replace('EXPIRE_AT = datetime', 'EXPIRE_AT = None\nunused = datetime')):
            with self.subTest(module=text):
                self.assertFalse(any(r['verified'] for r in self.collect(module=text).values()))

    def test_conflict_blocks_only_one_code(self):
        rows = self.collect(PAGE)
        self.assertFalse(rows['NEWFEDERATION']['verified'])
        self.assertIn('expiryConflict', rows['NEWFEDERATION'])
        self.assertTrue(rows['MECHREADY']['verified'])

    def test_local_copy_cannot_imply_release(self):
        report = collector.candidates({}, collector.parse_ok_ww(self.module), set())
        self.assertFalse(any(row['verified'] for row in report['candidates']))


class ManifestTests(unittest.TestCase):
    def test_require_explicit_scope_and_expiry(self):
        entry = {'code': 'TESTCODE', 'verified': True, 'regions': ['cn'],
                 'sources': [collector.OK_WW], 'expiresAt': None}
        manifest = {'schema': 1, 'codes': [entry]}
        self.assertEqual(collector.check_manifest(manifest), {'TESTCODE'})
        for changes in ({'regions': []}, {'regions': ['any']}, {'regions': ['cn', 'cn']},
                        {'verified': 'false'}, {'expiresAt': '2026-12-14'}, {'sources': []}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                collector.check_manifest({'schema': 1, 'codes': [entry | changes]})
        with self.assertRaises(ValueError):
            collector.check_manifest({'schema': 1, 'codes': [entry, entry]})
        del entry['expiresAt']
        with self.assertRaises(ValueError):
            collector.check_manifest(manifest)

    @patch.object(collector, 'urlopen', side_effect=AssertionError('network access'))
    def test_local_check(self, _network):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(collector.main(['--check']), 0)
        self.assertTrue(json.loads(out.getvalue())['valid'])

    @patch.object(collector, 'urlopen', side_effect=AssertionError('network access'))
    def test_offline_command_preserves_manifest(self, _network):
        before = collector.MANIFEST.read_bytes()
        out = io.StringIO()
        samples = {'page.txt': PAGE, 'upstream.py': UPSTREAM}
        original_open = collector.Path.open

        def open_sample(path, *args, **kwargs):
            if path.name in samples:
                return io.BytesIO(samples[path.name].encode('utf-8-sig'))
            return original_open(path, *args, **kwargs)

        with patch.object(collector.Path, 'open', open_sample), redirect_stdout(out):
            self.assertEqual(collector.main(['--offline', 'page.txt', 'upstream.py']), 0)
        self.assertEqual(len(json.loads(out.getvalue())['candidates']), 4)
        self.assertEqual(collector.MANIFEST.read_bytes(), before)

    def test_fetch_fails_without_partial_output(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(collector, 'urlopen', side_effect=[io.BytesIO(PAGE.encode()),
                                                            TimeoutError('mock timeout')]), \
                redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(collector.main(['--fetch']), 1)
        self.assertEqual(out.getvalue(), '')
        self.assertIn('mock timeout', err.getvalue())


if __name__ == '__main__':
    unittest.main()
