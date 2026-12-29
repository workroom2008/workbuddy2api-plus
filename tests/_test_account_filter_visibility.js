/* 账号筛选可见性：默认新导航布局下筛选栏不能被隐藏；残留/失效筛选自动失效；
 * 筛选生效时计数与空态必须写明条件。Run: node tests/_test_account_filter_visibility.js */
'use strict';
const assert = require('assert');
const {dashboardHtml, dashboardScript} = require('./_dashboard_source.js');
const dom = require('./_dom_stub.js');
const html = dashboardHtml();
const script = dashboardScript();

assert.ok(/class="console-filterbar account-filterbar" aria-label="账号列表筛选"/.test(html),
  '账号筛选栏要有 account-filterbar 标记');
assert.ok(/\.console-filterbar:not\(\.account-filterbar\) \{display:none!important\}/.test(html),
  '非控制台布局只能藏其它筛选栏，账号筛选栏必须常显');
assert.ok(!/html:not\(\[data-console-layout="on"\]\) \.console-filterbar \{display:none/.test(html),
  '不能再整类隐藏筛选栏（新导航布局下账号筛选会看不见）');

dom.installDom();
global.fetch = () => Promise.resolve({status: 200, ok: true,
  json: () => Promise.resolve({accounts: [], results: []}),
  text: () => Promise.resolve('{}')});
const realLog = console.log; console.log = () => {};
let api;
try {
  api = new Function(script + `
    return {renderAccounts, clearAccountFilters, filters: ACCOUNT_FILTERS,
            labels: accountFilterLabels};`)();
} catch(e) { console.log = realLog; console.error(e); process.exit(1); }
console.log = realLog;

const box = () => document.getElementById('accounts');
const count = () => document.getElementById('accountFilterCount');
window.VIEW_REALM = 'cn';
window.ACCOUNTS = [0,1,2,3].map(i => ({uid: 'uid-f-' + i, nickname: 'n' + i,
  realm: 'cn', enabled: i < 2, source: 'oauth', product: 'workbuddy', weight: 1,
  group: i === 0 ? '甲组' : '', credits: {remain: 1, updated_at: 1, schema: 2}}));

// 默认无筛选：全部显示
api.renderAccounts();
assert.ok(box().innerHTML.includes('uid-f-0') && box().innerHTML.includes('uid-f-3'),
  '默认应显示全部账号');
assert.ok(!box().innerHTML.includes('没有符合当前条件的账号'));
assert.ok(count().textContent.includes('显示 4 / 4'), count().textContent);

// 残留失效筛选：分组不在当前 realm、状态值非法 -> 自动失效，全显
api.filters.group = '不存在的组'; api.filters.status = 'bogus';
api.renderAccounts();
assert.strictEqual(api.filters.group, '', '失效分组应自动清除');
assert.strictEqual(api.filters.status, '', '非法状态应自动清除');
assert.ok(box().innerHTML.includes('uid-f-3'), '残留筛选失效后应全显');

// 有效筛选生效：计数写明条件；空态写明条件
api.filters.query = '不存在的人';
api.renderAccounts();
assert.ok(box().innerHTML.includes('没有符合当前条件的账号'));
assert.ok(box().innerHTML.includes('搜索「不存在的人」'),
  '空态必须写明生效的筛选条件: ' + box().innerHTML.slice(0, 200));
assert.ok(count().textContent.includes('筛选：搜索「不存在的人」'), count().textContent);

// 未分组筛选（借鉴同类）：只显示无分组账号，条件可见
api.filters.query = ''; api.filters.group = '__none__';
api.renderAccounts();
assert.ok(!box().innerHTML.includes('uid-f-0') && box().innerHTML.includes('uid-f-1'),
  '未分组应只显示无分组账号');
assert.ok(count().textContent.includes('分组：未分组'), count().textContent);

// 清除筛选彻底重置
api.clearAccountFilters();
assert.deepStrictEqual({...api.filters}, {query: '', status: '', group: ''});
assert.ok(box().innerHTML.includes('uid-f-0'), '清除后恢复全显');

console.log('account filter visibility ok');
