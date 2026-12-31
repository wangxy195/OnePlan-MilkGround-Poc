"""Integration checks for the local business profile without shipping business inputs."""

from collections import Counter
from io import BytesIO
from unittest import skipUnless
from unittest.mock import patch

from django.test import RequestFactory, TestCase
from openpyxl import load_workbook

from platform_core.services.milkground import dispatch, load, plan
from platform_core.views.milk_flow import TEAM
from platform_core.views.milkground import ORDER, PLAN, replay

FOLDER = TEAM


@skipUnless(len(list(FOLDER.glob("MILKGROUND_POC_DataTemplate-*.xlsx"))) == 2, "需要本地业务工作簿")
class ReplayTests(TestCase):
    def setUp(self):
        self.enterContext(patch("platform_core.views.milk_flow.ROOT", TEAM))

    @classmethod
    def setUpTestData(cls):
        cls.data = load(FOLDER)

    def test_plan(self):
        for mode in ((False, False), (True, False), (True, True)):
            demand, summary, jobs, calendar, materials, batches, locks = [
                x[2] for x in plan(self.data, *mode)
            ]
            self.assertEqual(sum(r[7] for r in demand), 13300 if mode[0] else 13000)
            self.assertEqual(sum(r[8] for r in demand), sum(r[6] for r in batches))
            self.assertEqual(sum(r[9] for r in demand), sum(r[5] for r in jobs) + sum(r[4] for r in summary))
            hours = Counter()
            for row in jobs:
                hours[tuple(row[:3])] += row[7]
                if mode[1]:
                    self.assertEqual(row[9], 0)
            self.assertLessEqual(max(hours.values()), 20.01)
            self.assertEqual(sum(r[6] for r in calendar), sum(r[5] for r in jobs))
            self.assertEqual(sum(r[4] for r in materials), sum(r[5] for r in jobs))
            self.assertEqual(locks[0][3], "LOCK-X")

    def test_dispatch(self):
        for mode, expected in zip(("v0", "v1", "open", "delay", "backup"), (0, 0, 150, 0, 1000)):
            coverage, trips, batches, docs = [x[2] for x in dispatch(self.data, mode != "v0", mode)]
            self.assertEqual(len(coverage), 12)
            self.assertEqual(sum(r[8] for r in coverage), expected)
            for row in coverage:
                self.assertAlmostEqual(row[4], sum(row[i] for i in (5, 6, 8, 9)))
            for row in trips:
                self.assertLessEqual(row[9], row[7])
                self.assertLessEqual(row[10], row[8])
            self.assertFalse(any(r[9] for r in docs if r[0] == "B-REF"))
            used = Counter()
            for row in batches:
                used[row[4]] += row[7]
            for row in self.data["B02"]:
                self.assertLessEqual(used[row[1]], float(row[10]) if row[12] == "已放行" else 0)

    def test_exports(self):
        for code, label in PLAN + ORDER:
            response = replay(RequestFactory().get("/", {"case": code, "export": "xlsx"}))
            book = load_workbook(BytesIO(response.content), read_only=True)
            self.assertEqual(book.active["B1"].value, label)
            self.assertIn("方案对比", book.sheetnames)
            self.assertEqual(book.worksheets[1].max_row, 5 if code in dict(PLAN) else 13)
            book.close()

    def test_oneplan_workspace(self):
        for code, tab in (("adjust", "产能负荷"), ("backup", "车次校验")):
            response = replay(RequestFactory().get("/", {"case": code, "tab": tab}))
            self.assertContains(response, f"<h1>{tab}</h1>")
            self.assertContains(response, 'class="nav-link active"', count=1)
            self.assertContains(response, 'aria-label="切换计划版本"')
            self.assertContains(response, 'class="brand-mark">OP')
            self.assertNotContains(response, "合成演示数据")
