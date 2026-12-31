from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from openpyxl import load_workbook

from platform_core.services import milk_flow as mf
from platform_core.services.milkground import load
from platform_core.views.milk_flow import TEAM, download, report, source_table, trial


class RevisionTest(SimpleTestCase):
    def test_concurrent_save(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.sqlite3"
            rev, state = mf.read_state(path)
            mf.save_state(path, rev, state)
            with self.assertRaises(ValueError):
                mf.save_state(path, rev, state)


@skipUnless(len(list(TEAM.glob("MILKGROUND_POC_DataTemplate-*.xlsx"))) == 2, "需本地业务工作簿")
class WorkspaceTest(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.data = load(TEAM)
        cls.base = mf.catalog(cls.data)

    def setUp(self):
        self.state = mf.initial()

    def action(self, c, action, role="admin", **values):
        payload = self.state[c]["rules"] | values | {"action": action}
        mf.act(self.state, c, role, payload, {}, self.base, self.data)

    def test_templates(self):
        for key in self.base:
            resp = download([source_table(key, self.base)], key)
            upload = SimpleUploadedFile(key + ".xlsx", resp.content)
            rows = mf.upload(upload, key)
            mf.check(key, rows, self.base, self.data)
            self.assertEqual(len(rows), len(self.base[key]))

    def test_approval_and_recovery(self):
        for c in ("A", "B"):
            for action in ("import", "confirm", "net", "simulate"):
                self.action(c, action, "planner")
            f = self.state[c]
            self.assertEqual(f["runs"][0]["metrics"][1], 9600 if c == "A" else 0)
            self.action(c, "simulate", strict="硬约束", mode="芝然改派")
            self.assertEqual(f["runs"][1]["metrics"][1], 2000 if c == "A" else 1000)
            self.assertTrue(mf.differences(c, f["runs"], 1)[2])
            self.action(c, "submit", selected=1, note="测试")
            with self.assertRaises(ValueError):
                self.action(c, "approve", "planner", note="错误角色")
            self.action(c, "reject", "review", note="补充")
            self.action(c, "submit", selected=1, note="复核")
            self.action(c, "approve", "review", note="批准")
            archive = self.state["archive"][-1]
            self.action(c, "restart")
            self.assertEqual(archive["flow"]["step"], 6)
            book = load_workbook(BytesIO(report(c, archive["flow"], archive).content), read_only=True)
            self.assertIn("计算追溯", book.sheetnames)
            self.assertIn("方案依据", book.sheetnames)
            book.close()

    def test_invalidation(self):
        with self.assertRaises(ValueError):
            self.action("A", "net")
        with self.assertRaises(ValueError):
            self.action("A", "import", "read")
        for op in ("import", "confirm", "net", "simulate"):
            self.action("A", op)
        self.action("A", "rules", days=8)
        self.assertEqual(self.state["A"]["step"], 3)
        self.assertFalse(self.state["A"]["runs"])
        self.action("A", "rules", reserve=10)
        self.assertEqual(self.state["A"]["step"], 2)
        self.action("A", "rules", adjust="叠加增减")
        self.assertEqual(self.state["A"]["step"], 1)
        self.action("A", "confirm")
        self.assertEqual(sum(r[6] for r in self.state["A"]["confirmed"][2]), 13300)

    def test_preview_and_policy_coverage(self):
        for c, override in (("A", {"days": 5}), ("B", {"mode": "芝然改派"})):
            keys = [k for group in mf.GROUPS[c] for k in group[3]]
            self.assertCountEqual(keys, list(mf.RULES[c]))
            self.action(c, "import")
            saved = deepcopy(self.state)
            f = self.state[c]
            metrics, changes = trial(self.data, self.base, c, f, f["rules"] | override)
            self.assertEqual(saved, self.state)
            self.assertTrue(changes)
            if c == "B":
                self.assertEqual(metrics[2][-1], 1000)
            else:
                self.assertLess(metrics[2][-1], 0)

    def test_settings_and_group_scope(self):
        for op in ("import", "confirm", "net", "simulate"):
            self.action("A", op)
        self.action("A", "settings", section="workflow", minimum=2, opinion=2, approval="仅审批人")
        with self.assertRaisesRegex(ValueError, "至少试算"):
            self.action("A", "submit", selected=0, note="提交")
        self.action("A", "rules", section="calendar", days=5, reserve=90)
        self.assertEqual(self.state["A"]["step"], 3)
        self.assertEqual(self.state["A"]["rules"]["reserve"], mf.RULES["A"]["reserve"][1])

    def test_legacy_snapshot(self):
        for op in ("import", "confirm", "net", "simulate"):
            self.action("A", op)
        self.action("A", "submit", selected=0, note="提交")
        self.action("A", "approve", note="批准")
        archive = self.state["archive"][0]
        del archive["settings"]
        for k in ("plant", "bom", "warehouse", "window"):
            del archive["master"][k]
        self.assertEqual(report("A", archive["flow"], archive).status_code, 200)
