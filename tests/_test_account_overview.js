/* 账号页积分总览四卡 + 六列重排（v2.1.6）。
 *
 * 口径只用 /accounts 已有字段：credits.remain 总剩余，
 * credits.packages[] 的 remain/days_left/no_expiry/is_expired 分桶。
 * 临期 = 0<=days_left<=7 且非 no_expiry；永久 = no_expiry；
 * 其余（>7 天、已过期、包明细对不上的差额）不进这两卡。
 * 账号行六列：账号 | 任务/签到 | 出口/权重 | 积分 | 用量 | 操作，
 * 按比例 22/22/13/15/13/15 分配（旧版账号列吃剩余，1440 下大片空白、
 * 右侧挤）；1280 内容区 约 200/200/118/136/118/136 不横滚。
 * 积分口径（v2.1.8）：临期逐包按 expire_time 现算到期距今窗口
 * （未来 7 天内，抵扣截止优先、周期边界回退标推算），其余永久；
 * 企业额度单列、point 过滤、差额显式对账、过期包不双重扣除。
 * 恒等式：总 = 永久 + 临期 + 企业 + 对账差额。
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
    {remain: 300, days_left: 2.5, no_expiry: false, is_expired: false, expire_source: 'deduction'},
    {remain: 200, days_left: 7, no_expiry: false, is_expired: false, expire_source: 'deduction'},
    {remain: 400, days_left: 30, no_expiry: false, is_expired: false, expire_source: 'cycle'},
    {remain: 100, days_left: null, no_expiry: true, is_expired: false},
  ]}}),
  acct({uid: 'u2', nickname: '乙', enabled: false, credits: {remain: 500, packages: [
    {remain: 500, days_left: null, no_expiry: true, package_code: 'enterprise'},
  ]}}),
  // 包明细缺失：总剩余计入 total，差额进 unknown，不硬塞临期/永久
  acct({uid: 'u3', nickname: '丙', credits: {remain: 80, packages: []}}),
  // 未查询积分
  acct({uid: 'u4', nickname: '丁', credits: null}),
  // 已过期包不算临期；后端 tot_remain 已剔除它，remain=0
  acct({uid: 'u5', nickname: '戊', credits: {remain: 0, packages: [
    {remain: 60, days_left: -1, no_expiry: false, is_expired: true},
  ]}}),
];
const st = api.acctOverviewStats(list);
assert.strictEqual(st.total, 1580, '总积分 = 各账号 remain 合计剔除过期包');
assert.strictEqual(st.expiring, 500, '临期 = 7 天内到期包合计（含正好 7 天）');
assert.strictEqual(st.nearestDays, 2.5, '最近到期天数取最小 days_left');
assert.strictEqual(st.permanent, 500, '永久 = 7天后到期周期包+no_expiry');
assert.strictEqual(st.enterprise, 500, '企业额度单列，不计永久');
assert.strictEqual(st.unreconciled, 80, '明细缺失差额显式对账，不塞永久');
assert.strictEqual(st.permanent + st.expiring + st.enterprise
  + st.unreconciled, st.total, '总=永久+临期+企业+差额');
assert.strictEqual(st.expired, 60, '已过期包单独记，不进总积分');
assert.strictEqual(st.total, 1580, '总积分剔除已过期包');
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
for (const [label, w] of [['账号', 22], ['任务/签到', 22], ['出口/权重', 13],
                          ['积分', 15], ['用量', 13], ['操作', 15]]) {
  assert.ok(new RegExp('width:' + w + '%">' + label + '</th>').test(script),
    label + ' 列应占 ' + w + '%');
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

/* ---- 积分对账（脱敏结构样本）：旧口径会把临期/永久算大 ---- */
const inDays = d => {
  const t = new Date(Date.now() + d * 86400000);
  const p2 = n => String(n).padStart(2, '0');
  return t.getFullYear() + '-' + p2(t.getMonth() + 1) + '-' + p2(t.getDate())
    + ' ' + p2(t.getHours()) + ':' + p2(t.getMinutes()) + ':' + p2(t.getSeconds());
};
const rec = api.acctOverviewStats([
  // 账号甲：签到小包 3 天到期 100 + 月包只有周期边界 5 天 2000（推算）
  // + 体验版哨兵 500。窗口口径临期=2100（其中推算 2000）、永久=500。
  acct({uid: 'r1', credits: {remain: 2600, packages: [
    {remain: 100, days_left: 3, expire_time: inDays(3), expire_source: 'deduction'},
    {remain: 2000, days_left: 5, expire_time: inDays(5), expire_source: 'cycle'},
    {remain: 500, days_left: null, no_expiry: true},
  ]}}),
  // 账号乙：企业周期额度 5000（周期重置，不是永久积分）+ 过期包 300
  // （后端 remain 已剔除过期包，前端不得再减一次）
  acct({uid: 'r2', credits: {remain: 5000, packages: [
    {remain: 5000, package_code: 'enterprise', no_expiry: true,
     expire_source: 'cycle-reset'},
    {remain: 300, days_left: -2, is_expired: true, expire_time: inDays(-2)},
  ]}}),
  // 账号丙：缓存冻结 days_left=6，但 expire_time 实际还有 20 天
  acct({uid: 'r3', credits: {remain: 800, packages: [
    {remain: 800, days_left: 6, expire_time: inDays(20),
     expire_source: 'deduction'},
  ]}}),
]);
assert.strictEqual(rec.expiring, 2100, '临期=7天窗口（含周期推算，现算天数）');
assert.strictEqual(rec.estimated, 2000, '只有周期边界的临期标推算');
assert.strictEqual(rec.permanent, 1300, '永久=哨兵包+20天后到期包');
assert.strictEqual(rec.enterprise, 5000, '企业额度单列');
assert.strictEqual(rec.expired, 300, '过期包单独记');
assert.strictEqual(rec.total, 8400, '总积分不双重扣除过期包');
assert.strictEqual(rec.expiring + rec.permanent + rec.enterprise
  + rec.unreconciled, rec.total, '总=永久+临期+企业+差额');
/* 徽标：cycle 包不触发，标题写清包名与剩余 */
const recRow = api.accountRow(acct({uid: 'r1', credits: {remain: 2600,
  packages: [
    {name: '签到包', remain: 100, expire_time: inDays(3),
     expire_source: 'deduction'},
    {name: '月包', remain: 2000, expire_time: inDays(5),
     expire_source: 'cycle'},
  ]}}));
assert.ok(recRow.includes('签到包') && recRow.includes('其余积分不受影响'),
  '临期徽标标题应写清哪个包剩多少');
const cycleOnlyRow = api.accountRow(acct({uid: 'r9', credits: {remain: 2000,
  packages: [{name: '月包', remain: 2000, expire_time: inDays(5),
              expire_source: 'cycle'}]}}));
assert.ok(cycleOnlyRow.includes('7天内到期') || cycleOnlyRow.includes('>临期<'),
  '只有周期边界但 7 天内到期的包也打临期徽标（推算）');
/* v2.1.8 对账补充：14 天后到期不算临期、point 过滤、体验版不误判企业、
 * 抓取后才过期才剔、旧口径缓存计数 */
const rec2 = api.acctOverviewStats([
  acct({uid: 's1', credits: {remain: 1700, packages: [
    {remain: 700, expire_time: inDays(14), expire_source: 'deduction'},
    {remain: 500, package_code: 'TCACA_code_008_x', no_expiry: true,
     expire_time: inDays(3000), cycle_end_time: inDays(5)},
    {remain: 999, unit: 'point', expire_time: inDays(2)},
    {remain: 500, expire_time: inDays(6), expire_source: 'deduction'},
  ]}}),
  // 抓取时未过期、现在已过期：remain 里还含着，前端剔一次
  acct({uid: 's2', credits: {remain: 400, schema: 2, packages: [
    {remain: 150, expire_time: inDays(-1), expire_source: 'deduction'},
    {remain: 250, no_expiry: true},
  ]}}),
]);
assert.strictEqual(rec2.expiring, 500, '14天后到期的抵扣包不算临期');
assert.strictEqual(rec2.permanent, 1450, '体验版哨兵归永久不误判企业');
assert.strictEqual(rec2.enterprise, 0, '个人账号无企业额度');
assert.strictEqual(rec2.total, 1950, 'point 不计、抓取后过期剔一次');
assert.strictEqual(rec2.expiring + rec2.permanent + rec2.enterprise
  + rec2.unreconciled, rec2.total, '恒等式成立');
assert.strictEqual(rec2.staleSchema, 1, '旧口径缓存计数（s1 无 schema）');
/* 按钮统一 + 顶部收紧的结构钉子 */
assert.ok(html.includes('id="wb-density-v217"'), '应有密度/按钮统一层');
assert.ok(/\.wb-menu>summary\{[^}]*min-height:32px/.test(html.replace(/\n/g, ' ')) ||
          html.includes('.wb-menu>summary{') && html.includes('min-height:32px'),
  '更多(summary) 与按钮同高 32px');
assert.ok(/\.wb-hero-eyebrow\{display:none!important\}/.test(html),
  'Hero 眉题收起，标题一行化');

console.log('account overview assertions passed');
