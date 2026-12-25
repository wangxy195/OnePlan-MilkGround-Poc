"""Standard SQLite demo snapshot: manifest, security scan and cleanup checks."""
from contextlib import closing
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

import demo_database as dd


class SnapshotVersionTests(SimpleTestCase):
    def test_version_format_and_dataset(self):
        self.assertEqual(dd.snapshot_version('1.0.0', dd.datetime(2026, 12, 25, 8, 43, 50, tzinfo=dd.timezone.utc)),
                         '1.0.0-snap.20261225T084350Z')
        self.assertRegex(dd.snapshot_version('1.0.1'), r'^1\.0\.1-snap\.\d{8}T\d{6}Z$')

    def test_manifest_errors_detect_drift(self):
        manifest = dd.load_json(dd.FOLDER / dd.MANIFEST_FILE)
        self.assertEqual(dd.manifest_errors(manifest), [])
        broken = json.loads(json.dumps(manifest))
        broken['dataset'] = '9.9.9'
        broken['demo_data']['checksum'] = '0' * 64
        errors = dd.manifest_errors(broken)
        self.assertTrue(any('共享数据版本' in e for e in errors))
        self.assertTrue(any('demo_data 校验值' in e for e in errors))
        missing = json.loads(json.dumps(manifest))
        missing.pop('sharing_scope')
        self.assertTrue(any('sharing_scope' in e for e in dd.manifest_errors(missing)))

    def test_repository_snapshot_verifies(self):
        result = dd.verify(dd.ROOT)
        self.assertTrue(result['ok'], result['errors'])
        manifest = result['info']['manifest']
        self.assertEqual(manifest['product_version'], dd.PRODUCT_VERSION)
        self.assertEqual(manifest['dataset'], dd.demo_data_manifest()['dataset'])
        self.assertEqual(manifest['sqlite']['size'], (dd.FOLDER / dd.DB_FILE).stat().st_size)
        self.assertEqual(manifest['business']['results'], dd.demo_data_results())
        self.assertEqual(manifest['migrations']['current'], True)
        self.assertEqual(result['info']['security']['issues'], [])


class SecurityScanTests(SimpleTestCase):
    def _db(self, path):
        con = sqlite3.connect(path)
        con.executescript("""
            CREATE TABLE django_session (session_key TEXT PRIMARY KEY, session_data TEXT);
            CREATE TABLE django_migrations (id INTEGER PRIMARY KEY, app TEXT, name TEXT);
            CREATE TABLE poc_scenario (
                id INTEGER PRIMARY KEY, title TEXT, source_id INTEGER REFERENCES poc_scenario(id));
            CREATE TABLE platform_core_dataversion (
                id INTEGER PRIMARY KEY, code TEXT, scenario_id INTEGER REFERENCES poc_scenario(id),
                source_id INTEGER REFERENCES platform_core_dataversion(id));
            CREATE TABLE platform_core_demandline (
                id INTEGER PRIMARY KEY,
                data_version_id INTEGER REFERENCES platform_core_dataversion(id), note TEXT);
            CREATE TABLE platform_core_importjob (id INTEGER PRIMARY KEY, file_name TEXT);
            CREATE TABLE platform_core_planadjustment (id INTEGER PRIMARY KEY, reason TEXT);
            CREATE TABLE platform_core_transferadjustment (id INTEGER PRIMARY KEY, reason TEXT);
        """)
        return con

    def test_scan_and_sanitize_remove_personal_records(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'demo.sqlite3'
            con = self._db(path)
            con.executemany('INSERT INTO platform_core_dataversion VALUES (?,?,?,?)',
                            [(1, 'DEMO-RICH-A-V0', 1, None), (2, 'DRILL-0010', 2, 1)])
            con.executemany('INSERT INTO poc_scenario VALUES (?,?,?)',
                            [(1, '共享', None), (2, '个人', 1)])
            con.execute("INSERT INTO platform_core_demandline VALUES (1,1,'合成')")
            con.execute("INSERT INTO platform_core_demandline VALUES (2,2,'个人方案')")
            con.execute("INSERT INTO django_session VALUES ('k','session')")
            con.execute("INSERT INTO platform_core_importjob VALUES (1,'personal.xlsx')")
            con.execute("INSERT INTO platform_core_planadjustment VALUES (1,'手工调整')")
            con.commit()
            con.close()
            scan = dd.security_scan(path, ['DEMO-RICH-A-V0'])
            self.assertTrue(any('登录会话' in i for i in scan['issues']))
            self.assertTrue(any('非共享场景' in i for i in scan['issues']))
            self.assertTrue(any('导入任务' in i for i in scan['issues']))
            excluded = dd.sanitize_snapshot(path, ['DEMO-RICH-A-V0'])
            self.assertEqual(excluded['scenarios'], ['DRILL-0010'])
            self.assertEqual(excluded['tables']['django_session'], 1)
            with closing(sqlite3.connect(path)) as con:
                self.assertEqual(con.execute('SELECT code FROM platform_core_dataversion').fetchall(),
                                 [('DEMO-RICH-A-V0',)])
                self.assertEqual(con.execute('SELECT COUNT(*) FROM platform_core_demandline').fetchone()[0], 1)
                self.assertEqual(con.execute('SELECT COUNT(*) FROM poc_scenario').fetchone()[0], 1)
                self.assertEqual(con.execute('SELECT COUNT(*) FROM django_session').fetchone()[0], 0)
            self.assertEqual(dd.security_scan(path, ['DEMO-RICH-A-V0'])['issues'], [])

    def test_scan_reports_private_content_without_values(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'demo.sqlite3'
            con = self._db(path)
            con.execute("INSERT INTO platform_core_dataversion VALUES (1,'DEMO-RICH-A-V0',1,NULL)")
            con.execute("INSERT INTO poc_scenario VALUES (1,'共享',NULL)")
            con.execute("INSERT INTO platform_core_demandline VALUES (1,1,'/Users/someone/private.xlsx')")
            con.execute("INSERT INTO platform_core_demandline VALUES (2,1,'token=abc123')")
            con.commit()
            con.close()
            scan = dd.security_scan(path, ['DEMO-RICH-A-V0'])
            self.assertTrue(any('私有路径' in i for i in scan['issues']))
            self.assertTrue(any('凭据' in i for i in scan['issues']))
            self.assertNotIn('someone', json.dumps(scan, ensure_ascii=False))
            self.assertNotIn('abc123', json.dumps(scan, ensure_ascii=False))
