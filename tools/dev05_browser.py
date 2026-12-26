"""Playwright acceptance on a fresh DEV-05 demo profile, port 18040."""
import sys
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from zipfile import ZipFile
from playwright.sync_api import sync_playwright

extended = '--dev06' in sys.argv
out = Path('.oneplan/dev06-evidence' if extended else '.oneplan/dev05-evidence')
out.mkdir(exist_ok=True, parents=True)
base = 'http://127.0.0.1:18041' if extended else 'http://127.0.0.1:18040'


def capture(name):
    body = page.locator('main').inner_text()
    assert body.strip()
    (out / (name+'.txt')).write_text(page.url+'\n'+body, encoding='utf8')
    page.screenshot(path=out/(name+'.png'))
    print(name, page.url, len(body), flush=True)


def download_excel(name):
    with page.expect_download() as download:
        page.locator('main a[href*="export.xlsx"]').first.click()
    path = out / (name+'.xlsx')
    download.value.save_as(path)
    return path


def visit(path, expected):
    response = page.goto(base + path)
    assert response.status == 200 and expected in page.locator('main').inner_text(), path


def submit(button):
    with page.expect_navigation() as nav:
        button.click()
    assert nav.value.status == 200


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel='chrome')
    page = browser.new_page(viewport={'width': 1440, 'height': 960})
    page.set_default_timeout(12000)
    errors = []
    page.on('pageerror', lambda err: errors.append(str(err)))
    if extended:
        for path in ('', 'plan/sop/balance', 'plan/mps', 'plan/mps/allocation', 'plan/mps/capacity',
                     'plan/mps/material', 'plan/daily', 'plan/daily/semi', 'insights/material-release',
                     'insights/gantt', 'cold/coverage', 'cold/batches', 'cold/trips', 'cold/results',
                     'cold/exceptions', 'cold/alternatives'):
            source = 10 if path.startswith('cold') else 3
            visit('/'+(path+'/' if path else '')+f'?version={source}', '')
            capture(path.replace('/', '-') or 'home')
            if path == 'plan/daily':
                download_excel('daily')
    visit('/plan/sop/diff/?version=3&a=7&b=8&changed=1', 'B 明细')
    if extended:
        capture('diff')
    page.get_by_text('B 明细', exact=True).click()
    assert 'DEMO-RICH-S08' in page.locator('main').inner_text()
    visit('/plan/sop/guarantee/?version=3&product=DEMO-RICH-S08', '生产及放行追溯')
    page.screenshot(path=out/'trace.png')
    for i, expected in enumerate(['衔接时间充足', '未赶上二程', '衔接时间充足']):
        visit(f'/insights/cold-flow/?version={10+i}', expected)
        if extended:
            capture(f'relay{i}')
            download_excel(f'relay{i}')
        else:
            page.screenshot(path=out/f'relay{i}.png')
    visit('/insights/cold-matrix/?version=5', '1200')
    page.get_by_role('searchbox').first.fill('S09')
    page.locator('thead button').first.click()
    assert page.locator('tbody tr:visible').count() == 4
    print('trace, three relays, search and sort passed', flush=True)
    for chain, source, prefix, field, result in [
            ('A', 3, 'plan', 'quantity', 'plan/daily'),
            ('B', 10, 'cold', 'target_qty', 'cold/results')]:
        visit(f'/{prefix}/workspace/?version={source}', '创建模拟方案')
        if extended:
            capture(chain+'-workspace')
        page.locator('[name=new_title]').first.fill(('DEV06' if extended else 'DEV05')+' 合成验收 '+chain)
        submit(page.get_by_role('button', name='创建模拟方案').first)
        version = int(parse_qs(urlparse(page.url).query)['version'][0])
        assert version > 12
        form = page.locator(f'form:has(input[name={field}])').first
        value = form.locator(f'input[name={field}]')
        value.fill(str(int(float(value.input_value()))+1))
        submit(form.locator('button').first)
        if extended:
            capture(chain+'-saved')
        submit(page.locator('form[action*="recompute"] button').first)
        page.locator('a[href*="decision-compare"]').first.click()
        assert 'DRILL-' in page.locator('main').inner_text()
        if extended:
            capture(chain+'-compare')
        visit(f'/{result}/?version={version}', '导出 Excel')
        if extended:
            capture(chain+'-result')
        path = download_excel(chain)
        with ZipFile(path) as workbook:
            assert b'DRILL-' in b''.join(workbook.read(n) for n in workbook.namelist() if n.endswith('.xml'))
        print(chain, version, 'copy edit recompute compare export passed', flush=True)
    assert not errors, errors
    browser.close()
