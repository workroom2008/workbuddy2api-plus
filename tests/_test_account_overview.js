/* 账号页积分总览四卡 + 六列重排（v2.1.6）。
 *
 * 口径只用 /accounts 已有字段：credits.remain 总剩余，
 * credits.packages[] 的 remain/days_left/no_expiry/is_expired 分桶。
 * 临期 = 0<=days_left<=7 且非 no_expiry；永久 = no_expiry；
 * 其余（>7 天、已过期、包明细对不上的差额）不进这两卡。
 * 账号行六列：账号 | 任务/签到 | 出口/权重 | 积分 | 用量 | 操作，
 * 固定列宽合计 636px，账号列在 1280 下有 242px，1280 内容区（888px）内不横滚、不重叠。
 *
 * Run with Node: node tests/_test_account_overview.js
 */
'use strict';
const assert = require('assert');
const {dashboardHtml, dashboardScript} = require('./_dashboard_source.js');
const dom = require('./_dom_stub.js');
const html = dashboardHtml();
const script = dashboardScript();
dom.installDom({
  fetch: () => Promise.resolve({ok: true, status: 200,
    json: () => Promise.resolve({}), text: () => Promise.resolve('{}')}),
});
const api = new Function(script + `
  return {acctOverviewStats: acctOverviewStats, accountRow: accountRow};`)();

const today = new Date();
const pad = n => String(n).padStart(2, '0');
const stamp = today.getFullYear() + '-' + pad(today.getMonth() + 1) + '-'
  + pad(today.getDate()) + ' 08:00:00';
const acct = extra => Object.assign(
  {uid: 'u1', nickname: '甲', realm: 'cn', enabled: true, tasksEnabled: true},
  extra);

const list = [
  acct({lastCheckin: stamp, credits: {remain: 1000, size: 1200, packages: [
    {remain: 300, days_left: 2.5, no_expiry: false, is_expired: false},
    {remain: 200, days_left: 7, no_expiry: false, is_expired: false},
    {remain: 400, days_left: 30, no_expiry: false, is_expired: false},
    {remain: 100, days_left: null, no_expiry: true, is_expired: false},
  ]}}),
  acct({uid: 'u2', nickname: '乙', enabled: false, credits: {remain: 500, packages: [
    {remain: 500, days_left: null, no_expiry: true, package_code: 'enterprise'},
  ]}}),
  // 包明细缺失：总剩余计入 total，差额进 unknown，不硬塞临期/永久
  acct({uid: 'u3', nickname: '丙', credits: {remain: 80, packages: []}}),
  // 未查询积分
  acct({uid: 'u4', nickname: '丁', credits: null}),
  // 已过期包不算临期
  acct({uid: 'u5', nickname: '戊', credits: {remain: 60, packages: [
    {remain: 60, days_left: -1, no_expiry: false, is_expired: true},
  ]}}),
];
const st = api.acctOverviewStats(list);
assert.strictEqual(st.total, 1640, '总积分 = 各账号 remain 合计');
assert.strictEqual(st.expiring, 500, '临期 = 7 天内到期包合计（含正好 7 天）');
assert.strictEqual(st.nearestDays, 2.5, '最近到期天数取最小 days_left');
assert.strictEqual(st.permanent, 600, '永久 = no_expiry 包合计（含企业额度）');
assert.strictEqual(st.later, 400, '>7 天到期单独计，不进临期/永久');
assert.strictEqual(st.unknown, 140, '无包明细差额 + 已过期进未知桶');
assert.strictEqual(st.missing, 1, '未查询账号计数');
assert.strictEqual(st.count, 5);
assert.strictEqual(st.usable, 4, '可用 = 健康口径（停用不算）');
assert.strictEqual(st.checkinTotal, 5);
assert.strictEqual(st.checkinDone, 1, '签到完成按今日记录口径');

/* 结构：四卡容器在列表上方，六列表头固定宽 */
assert.ok(html.includes('id="acctOverview"'), '应有积分总览容器');
assert.ok(html.indexOf('id="acctOverview"') < html.indexOf('id="accounts"'),
  '总览四卡应在账号列表上方');
for (const label of ['总积分', '临期积分（7 天内到期）', '永久积分', '账号状态']) {
  assert.ok(script.includes(label), '四卡应有「' + label + '」');
}
assert.ok(/\.acct-overview\{display:grid;grid-template-columns:repeat\(4/.test(html),
  'PC 四卡一排');
assert.ok(/@media \(max-width:860px\)\{\s*\.acct-overview\{grid-template-columns:repeat\(2/
  .test(html), '手机四卡两列');
for (const [label, w] of [['任务/签到', 216], ['出口/权重', 96], ['积分', 112],
                          ['用量', 88], ['操作', 124]]) {
  assert.ok(new RegExp('width:' + w + 'px">' + label + '</th>').test(script),
    label + ' 列应固定 ' + w + 'px');
}
/* 账号行：一行签到小字 + 名/状态同行，旧两枚徽章折行结构已移除 */
const row = api.accountRow(list[0]);
assert.ok(row.includes('加油已领') && row.includes('成长无记录'),
  '签到两项合并一行小字');
assert.ok(!row.includes('Buddy 加油站 ·'), '不再渲染旧双徽章文案');
assert.ok((row.match(/<td/g) || []).length === 6, '账号行六个单元格');
assert.ok(row.indexOf('acct-name-row') < row.indexOf('badge ok'),
  '状态徽标与账号名同行');

/* 签到与活跃记录收小：限高滚动 + 紧凑行高，筛选保留 */
assert.ok(/#activityList\{max-height:268px;overflow-y:auto/.test(html),
  '记录区应限高滚动（约 7 条），不整屏铺开');
assert.ok(/#activityList \.activity-table td\{padding:3px 8px/.test(html),
  '记录行应紧凑行高');
assert.ok(/#activityList \.activity-table th\{position:sticky/.test(html),
  '记录表头滚动时吸顶');
for (const id of ['activityRange', 'activityTask', 'activityResult',
                  'activityAccount', 'btnActivityMore']) {
  assert.ok(html.includes('id="' + id + '"'), '筛选/加载更多保留：' + id);
}

console.log('account overview assertions passed');
