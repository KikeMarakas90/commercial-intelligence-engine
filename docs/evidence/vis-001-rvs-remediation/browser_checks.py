import json, sys
from playwright.sync_api import sync_playwright
OUT='/home/runner/workspace/docs/evidence/vis-001-rvs-remediation/screenshots'
ROUTES=['performance','attribution','customers','drift','scenario-lab','comparison','foundation-explorer','validation-center']
res={}
def settle(pg):
    pg.wait_for_selector('h2', timeout=60000)
    pg.wait_for_timeout(1500)
    pg.wait_for_function("!document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=60000)
    pg.wait_for_timeout(700)
def check(pg):
    return {'heading':pg.locator('h2').first.inner_text(), 'exceptions':pg.locator('[data-testid="stException"]').count(),
            'h_overflow':pg.evaluate("document.documentElement.scrollWidth>window.innerWidth")}
with sync_playwright() as p:
    b=p.chromium.launch(executable_path='/repl/tools/bin/chromium')
    for env,port in (('isolated',5001),('live',5000)):
        for size,vp in (('desktop',(1440,1000)),('tablet',(820,1100)),('mobile',(390,844))):
            pg=b.new_page(viewport={'width':vp[0],'height':vp[1]})
            errs=[]; pg.on('pageerror', lambda e: errs.append(str(e)))
            for r in ROUTES:
                pg.goto(f'http://127.0.0.1:{port}/{"" if r=="foundation-explorer" else r}'); settle(pg); res[f'{env}/{size}/{r}']=check(pg); res[f'{env}/{size}/{r}']['exceptions']+=pg.get_by_text('Page not found').count()
                if (env=='isolated' and size!='tablet') or r in ('foundation-explorer','validation-center'):
                    pg.screenshot(path=f'{OUT}/{env}-{size}-{r}.png')
            res[f'{env}/{size}/pageerrors']=errs; pg.close()
    pg=b.new_page(viewport={'width':1440,'height':1000})
    pg.goto('http://127.0.0.1:5001/'); settle(pg)
    res['default_heading']=pg.locator('h2').first.inner_text()
    # interactions: tabs
    for tab in ('Dataset Explorer','Run History','Provenance'):
        pg.get_by_role('tab',name=tab).click(); pg.wait_for_timeout(1500)
        pg.screenshot(path=f'{OUT}/isolated-desktop-explorer-{tab.split()[0].lower()}.png')
        res['tab '+tab]=pg.locator('[data-testid="stException"]').count()
    # keyboard only: reach a navigation link with Tab and activate it with Enter
    pg.goto('http://127.0.0.1:5001/'); settle(pg); pg.mouse.click(1400,990)
    found=None
    for i in range(60):
        pg.keyboard.press('Tab')
        t=pg.evaluate("(document.activeElement.innerText||'').trim()")
        if 'VIS-08 Validation Center' == t: found=i+1; break
    if found:
        pg.keyboard.press('Enter'); settle(pg)
    res['keyboard_nav']={'tabs_needed':found,'heading':pg.locator('h2').first.inner_text()}
    # keyboard radio switch
    radio=pg.get_by_role('radio', name="Selected run's latest verification")
    pg.get_by_role('radio', name='Current release evidence').focus(); pg.keyboard.press('ArrowRight'); settle(pg)
    res['keyboard_radio_checked']=radio.is_checked()
    pg.screenshot(path=f'{OUT}/isolated-desktop-validation-latest.png')
    b.close()
json.dump(res,open('/home/runner/workspace/docs/evidence/vis-001-rvs-remediation/browser-checks.json','w'),indent=1)
bad={k:v for k,v in res.items() if isinstance(v,dict) and (v.get('exceptions') or v.get('h_overflow'))}
print(len(res),'bad',bad)
for k,v in res.items():
    if not k.startswith(('isolated/','live/')) or k.endswith('pageerrors'): print(k,v)
