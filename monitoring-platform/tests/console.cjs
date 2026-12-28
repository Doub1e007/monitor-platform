const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

async function check(browser, width, height, password) {
  const page = await browser.newPage({viewport: {width, height}});
  const problems = [];
  page.setDefaultTimeout(12000);
  page.on('pageerror', error => problems.push(error.message));
  page.on('console', message => { if (message.type()==='error') problems.push(message.text()); });
  page.on('response', response => { if (response.status()>=400) problems.push(response.url()); });
  const snapshot = async name => {
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth<=innerWidth));
    if (process.env.OPS_QA_DIR) {
      await page.screenshot({path:path.join(process.env.OPS_QA_DIR,`ops-${name}-${width}.png`)});
    }
  };
  const button = name => page.getByRole('button',{name,exact:true});
  await page.goto(process.argv[2]);
  await snapshot('login');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill(password);
  await button('登录值班台').click();
  await page.locator('.entry').first().waitFor();
  await snapshot('desk');
  await page.locator('.entry').filter({hasText:'待接手'}).first().click();
  await button('确认接手').click();
  await page.getByText(/接手人 admin/).waitFor();
  await page.getByLabel('处理说明').fill(`回归测试 ${width}`);
  await button('添加记录').click();
  await page.locator('#details p').filter({hasText:`回归测试 ${width}`}).waitFor();
  await snapshot('incident');
  await button('关闭').click();
  await button('资产与依赖').click();
  await button('新增主机').click();
  await page.getByLabel('主机名').waitFor();
  await button('关闭').click();
  await button('巡检报告').click();
  await page.getByText('日报 · 2026-12-28').click();
  await page.getByText('测试主机 web-02 未上报').waitFor();
  await button('关闭').click();
  await button('操作审计').click();
  await page.locator('#audit').getByText(`回归测试 ${width}`).waitFor();
  await button('退出').click();
  await page.locator('#signIn').waitFor();
  assert.deepEqual(problems, []);
  console.log('PASS', width, height, 'login, claim, note, asset form, report, audit, logout, console');
  await page.close();
}

async function run() {
  const password = fs.readFileSync(0,'utf8');
  const browser = await chromium.launch({channel:process.env.OPS_BROWSER_CHANNEL,headless:true});
  try {
    await check(browser,1440,940,password);
    await check(browser,390,844,password);
  } finally { await browser.close(); }
}

run().catch(error => { console.error(error); process.exitCode=1; });
