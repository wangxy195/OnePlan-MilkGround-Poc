import re

from django.test import Client
from django.urls import reverse

from poc.models import Scenario
from platform_core.models import DataVersion
from platform_core.services.versioning import get_or_create_version
from platform_core.tests.test_dev03 import Dev03Base


class CopyOriginTests(Dev03Base):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.source = self.dv('CASE-B04', 'V0')
        self.workspace = reverse('platform:cold_workspace')
        self.copy_url = reverse('platform:scenario_copy')
        page = self.client.get(self.workspace, {'version': self.source.pk})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers['Referrer-Policy'], 'same-origin')
        form = re.search(
            rf'<form[^>]*action="{re.escape(self.copy_url)}"[^>]*>(.*?)</form>',
            page.content.decode(), re.S,
        )
        self.assertIsNotNone(form)
        field = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', form[1])
        self.assertIsNotNone(field)
        self.token = field[1]
        self.title = '低温副本来源校验'

    def submit(self, origin, token):
        return self.client.post(self.copy_url, {
            'source_version': self.source.pk,
            'new_title': self.title,
            'csrfmiddlewaretoken': token,
        }, HTTP_ORIGIN=origin)

    def test_planning_workspace_policy(self):
        source = Scenario.objects.create(chain='A', title='集成计划来源校验', inputs={})
        version = get_or_create_version(source)
        page = self.client.get(reverse('platform:scenario_workspace'), {'version': version.pk})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers['Referrer-Policy'], 'same-origin')

    def test_same_origin_valid_token(self):
        response = self.submit('http://testserver', self.token)
        self.assertEqual(response.status_code, 302)
        copy = DataVersion.objects.get(scenario__title=self.title)
        self.assertEqual(copy.source_id, self.source.pk)
        self.assertEqual(copy.scenario.chain, 'B')
        self.assertEqual(response['Location'], f'{self.workspace}?version={copy.pk}')

    def assert_rejected(self, origin, token):
        before = Scenario.objects.count(), DataVersion.objects.count()
        response = self.submit(origin, token)
        self.assertEqual(response.status_code, 403)
        self.assertEqual((Scenario.objects.count(), DataVersion.objects.count()), before)
        self.assertFalse(Scenario.objects.filter(title=self.title).exists())

    def test_untrusted_origin(self):
        self.assert_rejected('https://untrusted.invalid', self.token)

    def test_null_origin(self):
        self.assert_rejected('null', self.token)

    def test_same_origin_invalid_token(self):
        # 只改一个字符，保留令牌的长度及字符集。
        changed = 'a' if self.token[-1] != 'a' else 'b'
        self.assert_rejected('http://testserver', self.token[:-1] + changed)
