/* 账号表表头多选筛选（Excel 漏斗）+ 错误码筛选：
 * 分组/状态/错误码三维多选与筛选栏单选下拉同步，错误码从
 * lastError/lastErrorDetail 提取，清除彻底重置，失效值 sanitize 自动清除。
 * Run: node tests/_test_account_header_filters.js */
'use strict';
const assert = require('assert');
const {dashboardHtml, dashboardScript} = require('./_dashboard_source.js');
const dom = require('./_dom_stub.js');
const html = dashboardHtml();
const script = dashboardScript();

/* ---- 结构：漏斗入口、手机端底部弹层、关闭方式 ---------------------- */
assert.ok(/class="acct-filter-mobile"/.test(html),
  '手机端表头隐藏，筛选栏要有手机专用漏斗入口');
for(const kind of ['groups', 'statuses', 'errors']){
  assert.ok(html.includes("toggleAccountFilterPopover('" + kind + "',event)"),
    '缺少 ' + kind + ' 漏斗入口');
}
assert.ok(/\.acct-filter-pop\{left:12px!important;right:12px;bottom:12px;top:auto!important;width:auto;max-width:none/.test(html),
  '手机端弹层应为底部弹层不溢出');
assert.ok(/\.acct-filter-btn\.active\{/.test(html), '漏斗按钮要有激活态样式');
assert.ok(/\.acct-filter-btn'\)\) return null/.test(script),
  '点漏斗不能顺带触发表头排序');
assert.ok(script.includes("ev.key === 'Escape' && _acctFilterPop"),
  'Esc 应关闭漏斗弹层');
assert.ok(/filterKey = JSON\.stringify\(\[ACCOUNT_FILTERS\.query,/.test(script)
  && script.includes("accountFilterValues('errors').sort()"),
  'filterKey 必须含多选状态');

dom.installDom();
global.fetch = () => Promise.resolve({status: 200, ok: true,
  json: () => Promise.resolve({accounts: [], results: []}),
  text: () => Promise.resolve('{}')});
const realLog = console.log; console.log = () => {};
let api;
try {
  api = new Function(script + `
    return {renderAccounts, clearAccountFilters, filters: ACCOUNT_FILTERS,
            labels: accountFilterLabels, matches: accountMatchesFilters,
            codes: accountErrorCodes, errorValues: accountErrorValues,
            options: accountHeaderFilterOptions, values: accountFilterValues,
            toggle: toggleAccountHeaderFilter, clearKind: clearAccountHeaderFilter,
            setStatus: setAccountStatusFilter, setGroup: setAccountGroupFilter,
            popover: toggleAccountFilterPopover, closePopover: closeAccountFilterPopover,
            fp: accountsRenderFp, pageFilter: () => ACCT_PAGE_FILTER,
            decorate: decorateAccountFilterButtons};`)();
} catch(e) { console.log = realLog; console.error(e); process.exit(1); }
console.log = realLog;

const box = () => document.getElementById('accounts');
const count = () => document.getElementById('accountFilterCount');
const shown = uid => box().innerHTML.includes(uid);
const checkBox = (kind, value, checked) => api.toggle({
  dataset: {filterKind: kind, filterValue: encodeURIComponent(value)},
  checked: checked,
});

window.VIEW_REALM = 'cn';
const base = {realm: 'cn', source: 'oauth', product: 'workbuddy', weight: 1,
  credits: {remain: 1, updated_at: 1, schema: 2}};
window.ACCOUNTS = [
  {...base, uid: 'uid-h-0', nickname: 'n0', enabled: true,  group: '甲组'},
  {...base, uid: 'uid-h-1', nickname: 'n1', enabled: true,  group: '乙组',
   inCooldown: true, lastError: 'HTTP 429 too many requests',
   lastErrorDetail: '{"code":6004,"msg":"quota exhausted"}'},
  {...base, uid: 'uid-h-2', nickname: 'n2', enabled: false, group: '',
   lastError: 'HTTP 500 upstream error',
   lastErrorDetail: '{"code":11134,"msg":"provider unavailable"}'},
  {...base, uid: 'uid-h-3', nickname: 'n3', enabled: true,  group: '甲组',
   tokenExpired: true, lastError: '连接超时'},
  {...base, uid: 'uid-h-4', nickname: 'n4', enabled: true,  group: ''},
  {...base, uid: 'uid-h-5', nickname: 'n5', enabled: true,  group: '丙组',
   lastError: '11140 风控拦截'},
  // 另一个 realm 的账号不进当前选项集
  {...base, uid: 'uid-h-9', nickname: 'n9', enabled: true, group: '丁组',
   realm: 'intl', lastError: 'HTTP 503', lastErrorDetail: '{"code":9999}'},
];

/* ---- 错误码提取 ---------------------------------------------------- */
assert.deepStrictEqual(
  api.codes({lastError: 'HTTP 429 x', lastErrorDetail: '{"code":6004}'}),
  ['HTTP 429', '6004']);
assert.deepStrictEqual(api.codes({lastError: 'code: 11134 模型不可用'}), ['11134']);
assert.deepStrictEqual(api.codes({lastError: '上游错误，错误码 14003'}), ['14003']);
assert.deepStrictEqual(api.codes({lastError: '11140 风控拦截'}), ['11140']);
assert.deepStrictEqual(
  api.codes({lastError: 'HTTP 500', lastErrorDetail: '{"code":"11158"}'}),
  ['HTTP 500', '11158'], '字符串形式的 code 也要提取');
assert.deepStrictEqual(
  api.codes({lastErrorDetail: '{"ts":1712345678,"reset_at":"2026-01-01 08:00"}'}),
  [], '时间戳/日期里的裸数字不是错误码');
assert.deepStrictEqual(api.errorValues({}), ['__none__'], '无错误归「无错误」');
assert.deepStrictEqual(api.errorValues({lastError: '连接超时'}), ['__other__'],
  '有错误但提不出码归「其他错误」，不能在任何勾选下消失');

/* ---- 默认渲染 + 漏斗运行时挂到表头三列 ------------------------------ */
api.renderAccounts();
assert.ok(shown('uid-h-0') && shown('uid-h-5') && !shown('uid-h-9'));
assert.ok(script.includes("decorateAccountFilterButtons(box)"),
  'renderAccounts 应给表头挂漏斗');
const ths = [0, 1, 2, 3].map(() => dom.makeElement('th'));
api.decorate({querySelectorAll: () => ths});
assert.deepStrictEqual(ths.slice(0, 3).map(th => th.children[0].dataset.filterKind),
  ['groups', 'statuses', 'errors'], '账号=分组、任务/签到=状态、出口/权重=错误码');
assert.ok(ths.slice(0, 3).every(th => !th.children[0].classList.contains('active')),
  '默认无筛选漏斗不应高亮');
assert.strictEqual(ths[3].children.length, 0, '其余列不挂漏斗');
ths[2].children[0].click();
assert.ok(document.body.children.some(el => el.className === 'acct-filter-pop'),
  '点表头漏斗应打开弹层');
api.closePopover();

/* ---- 选项来自当前 realm 账号集 ------------------------------------- */
const errOpts = api.options('errors', window.ACCOUNTS.filter(a => a.realm === 'cn'));
assert.deepStrictEqual(errOpts.map(o => o.value),
  ['HTTP 429', 'HTTP 500', '6004', '11134', '11140', '__other__', '__none__'],
  '错误码选项应动态生成且不含其它 realm 的码: ' + JSON.stringify(errOpts));
assert.strictEqual(errOpts.find(o => o.value === '__none__').count, 2);
assert.strictEqual(errOpts.find(o => o.value === '__none__').label, '无错误');
const grpOpts = api.options('groups', window.ACCOUNTS.filter(a => a.realm === 'cn'));
assert.strictEqual(grpOpts[0].value, '__none__', '未分组应是分组选项之一');
assert.strictEqual(grpOpts[0].count, 2);
assert.ok(!grpOpts.some(o => o.value === '丁组'), '选项不能含其它 realm 的分组');

/* ---- 分组多选 + 与单选下拉同步 ------------------------------------- */
checkBox('groups', '甲组', true);
assert.deepStrictEqual(api.filters.groups, ['甲组']);
assert.strictEqual(api.filters.group, '甲组', '恰好一项时单值跟随（批量范围口径）');
assert.strictEqual(document.getElementById('accountGroupFilter').value, '甲组',
  '多选一项应反映到下拉');
assert.ok(shown('uid-h-0') && shown('uid-h-3') && !shown('uid-h-1'));
assert.ok(count().textContent.includes('分组：甲组'), count().textContent);
const ths2 = [0, 1, 2].map(() => dom.makeElement('th'));
api.decorate({querySelectorAll: () => ths2});
assert.ok(ths2[0].children[0].classList.contains('active')
  && ths2[0].children[0].innerHTML.includes('>1</span>'),
  '已筛选的漏斗应高亮并带计数');

checkBox('groups', '乙组', true);
assert.deepStrictEqual(api.filters.groups, ['甲组', '乙组']);
assert.strictEqual(api.filters.group, '', '多选时单值清空，批量操作不冒充单组');
assert.strictEqual(document.getElementById('accountGroupFilter').value, '__multi__',
  '多选时下拉应显示已选 N 项');
assert.ok(document.getElementById('accountGroupFilter').innerHTML.includes('已选 2 项'));
assert.ok(shown('uid-h-0') && shown('uid-h-1') && shown('uid-h-3')
  && !shown('uid-h-2') && !shown('uid-h-4'), '分组多选应取并集');
assert.ok(count().textContent.includes('分组：甲组/乙组'), count().textContent);

checkBox('groups', '甲组', false);
assert.ok(!shown('uid-h-0') && shown('uid-h-1'), '取消勾选即时生效');
api.clearKind('groups');
assert.deepStrictEqual(api.filters.groups, []);
assert.strictEqual(document.getElementById('accountGroupFilter').value, '');
assert.ok(shown('uid-h-0') && shown('uid-h-4'), '清空本列恢复全显');

/* 单选下拉改动反映到多选 */
api.setGroup('__none__');
assert.deepStrictEqual(api.filters.groups, ['__none__']);
assert.ok(shown('uid-h-2') && shown('uid-h-4') && !shown('uid-h-0'),
  '未分组多选只显示无分组账号');
api.setGroup('');
assert.deepStrictEqual(api.filters.groups, []);

/* ---- 状态多选 ------------------------------------------------------- */
checkBox('statuses', 'healthy', true);
checkBox('statuses', 'disabled', true);
assert.deepStrictEqual(api.filters.statuses, ['healthy', 'disabled']);
assert.strictEqual(api.filters.status, '');
assert.strictEqual(document.getElementById('accountStatusFilter').value, '__multi__');
assert.ok(shown('uid-h-0') && shown('uid-h-2') && shown('uid-h-4') && shown('uid-h-5')
  && !shown('uid-h-1') && !shown('uid-h-3'), '状态多选应取并集（可用+本地停用）');
assert.ok(count().textContent.includes('状态：可用/本地停用'), count().textContent);
api.setStatus('attention');
assert.deepStrictEqual(api.filters.statuses, ['attention'],
  '下拉单选应覆盖多选为单元素');
assert.ok(shown('uid-h-1') && shown('uid-h-2') && shown('uid-h-3')
  && !shown('uid-h-0'), '需关注含本地停用（与单选口径一致）');
api.setStatus('');

/* ---- 错误码多选 ----------------------------------------------------- */
const keyBefore = api.pageFilter();
checkBox('errors', '6004', true);
checkBox('errors', '__none__', true);
assert.notStrictEqual(api.pageFilter(), keyBefore,
  'filterKey 应随错误码多选变化（回第一页）');
assert.ok(shown('uid-h-1') && shown('uid-h-0') && shown('uid-h-4')
  && !shown('uid-h-2') && !shown('uid-h-3') && !shown('uid-h-5'),
  '错误码多选：6004 + 无错误');
assert.ok(count().textContent.includes('错误码：6004/无错误'), count().textContent);
checkBox('errors', 'HTTP 500', true);
assert.ok(shown('uid-h-2'), 'HTTP 码也可勾选');
checkBox('errors', '__other__', true);
assert.ok(shown('uid-h-3'), '其他错误桶可勾选');
api.clearKind('errors');
assert.deepStrictEqual(api.filters.errors, []);
assert.ok(shown('uid-h-5'));

/* 指纹含多选：只改多选数组，轮询也不能误判没变 */
const fpBefore = api.fp();
api.filters.errors = ['6004'];
assert.notStrictEqual(api.fp(), fpBefore, '渲染指纹必须含多选数组');
api.filters.errors = [];

/* ---- sanitize：失效值自动清除 --------------------------------------- */
api.filters.groups = ['不存在的组', '甲组', '甲组'];
api.filters.statuses = ['bogus', 'healthy'];
api.filters.errors = ['99999', '6004'];
api.filters.group = '不存在的组';
api.filters.status = 'bogus';
api.renderAccounts();
assert.deepStrictEqual(api.filters.groups, ['甲组'], '失效/重复分组应清除');
assert.deepStrictEqual(api.filters.statuses, ['healthy'], '非法状态应清除');
assert.deepStrictEqual(api.filters.errors, ['6004'], '当前 realm 没有的错误码应清除');
assert.strictEqual(api.filters.group, '甲组', '单值按清理后的多选派生');
assert.strictEqual(api.filters.status, 'healthy');
assert.ok(box().innerHTML.includes('没有符合当前条件的账号'));
assert.ok(count().textContent.includes('错误码：6004'), count().textContent);
api.clearAccountFilters();

/* 直接写单值的旧路径照常生效，且漏斗计数跟随 */
api.filters.status = 'disabled';
api.renderAccounts();
assert.ok(shown('uid-h-2') && !shown('uid-h-0'), '直接写单值状态仍应过滤');
assert.deepStrictEqual(api.values('statuses'), ['disabled']);
api.filters.status = '';
api.filters.group = '不存在的组';
api.renderAccounts();
assert.strictEqual(api.filters.group, '', '残留失效单值分组应自动清除');
assert.ok(shown('uid-h-0'));

/* ---- 清除筛选彻底重置多选 ------------------------------------------- */
api.filters.query = 'n1';
checkBox('groups', '甲组', true);
checkBox('statuses', 'healthy', true);
checkBox('errors', '6004', true);
api.clearAccountFilters();
assert.deepStrictEqual({...api.filters}, {query: '', status: '', group: ''});
assert.deepStrictEqual(api.filters.groups, []);
assert.deepStrictEqual(api.filters.statuses, []);
assert.deepStrictEqual(api.filters.errors, []);
assert.ok(shown('uid-h-0') && shown('uid-h-5'), '清除后恢复全显');
assert.ok(!count().textContent.includes('筛选：'), count().textContent);

/* ---- 弹层：打开生成复选框、再点关闭 --------------------------------- */
const fakeBtn = {getBoundingClientRect: () =>
  ({left: 10, right: 40, top: 10, bottom: 30, width: 30, height: 20})};
const ev = {stopPropagation() {}, currentTarget: fakeBtn};
api.popover('errors', ev);
let pop = document.body.children[document.body.children.length - 1];
assert.ok(pop && pop.className === 'acct-filter-pop', '点击漏斗应打开弹层');
assert.ok(pop.innerHTML.includes('按错误码筛选')
  && pop.innerHTML.includes('data-filter-value="6004"')
  && pop.innerHTML.includes('无错误')
  && pop.innerHTML.includes('type="checkbox"'),
  '弹层应是动态生成的复选框列表: ' + pop.innerHTML.slice(0, 200));
assert.ok(pop.style.left && pop.style.top, 'PC 端弹层定位在按钮下');
api.popover('errors', ev);
assert.ok(!document.body.children.includes(pop), '再点同一漏斗应关闭弹层');
api.popover('groups', ev);
pop = document.body.children[document.body.children.length - 1];
assert.ok(pop.innerHTML.includes('未分组') && pop.innerHTML.includes('甲组'));
api.closePopover();
assert.ok(!document.body.children.includes(pop), 'close 应摘掉弹层');

console.log('account header filters ok');
