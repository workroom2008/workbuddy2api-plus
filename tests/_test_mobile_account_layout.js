/* 手机端账号区的三处布局回归（都只在 ≤640px 生效，桌面不受影响）。
 *
 * 1) 批量操作那一组有 6 个按钮，一行摆不下时每个按钮被压成竖排文字
 *    （「一 / 键 / 分 / 配 / 代 / 理」）。窄屏改成两列网格 → 3 行 2 列，
 *    按钮文字保持横排可读。
 * 2) v2.1.6 六列重排：账号名+状态同行、版本/档位/备注/分组第二行、
 *    任务开关与签到状态一行小字，PC 与手机共用同一 DOM。
 * 3) 操作区两层 flex 容器各自换行时，出站身份那组会整块另起一行、中间空出
 *    一段。两行容器拆平（display:contents），按钮按 DOM 顺序自然流动。
 *
 * 桌面六列按比例 22/22/13/15/13/15 分配，1280 内容区不横滚。
 *
 * Run with Node: node tests/_test_mobile_account_layout.js
 */
'use strict';
const assert = require('assert');
const {dashboardHtml} = require('./_dashboard_source.js');
const html = dashboardHtml();

/* ---- 1. 批量操作组：两列网格，文字不竖排 ---------------------------- */

assert.ok(/class="tb-bulk"/.test(html),
  '批量操作那一组缺少 .tb-bulk 标记');
assert.ok(/#accountsBody \.toolbar \.tb-bulk\{display:grid;grid-template-columns:repeat\(2,minmax\(0,1fr\)\)/
    .test(html),
  '窄屏下 .tb-bulk 应改成两列网格（6 个按钮排成 3 行 2 列）');
assert.ok(/#accountsBody \.toolbar \.tb-bulk button\.sec\{[^}]*white-space:nowrap/.test(html),
  '网格里的按钮必须 white-space:nowrap，否则名称又被压成竖排');

// 6 个按钮都在这一组里：一键分配代理 / 一键切换所有出站身份 / 全部启用 /
// 全部停用 / 当前分组启用 / 当前分组停用。
const bulkAt = html.indexOf('class="tb-bulk"');
assert.ok(bulkAt > 0, '找不到 .tb-bulk 组');
const bulkBlock = html.slice(bulkAt, html.indexOf('</div>', bulkAt));
for (const label of ['一键分配代理', '一键切换所有出站身份', '全部启用', '全部停用',
                     '当前分组启用', '当前分组停用']) {
  assert.ok(bulkBlock.includes(label), '批量操作组里缺少「' + label + '」');
}

/* ---- 2. 账号卡六列紧凑排布（v2.1.6，PC/手机同一 DOM） ------------ */

// 账号名+状态同行不换行；版本/档位/备注/分组第二行；任务开关与签到
// 状态在「任务/签到」格一行小字。旧移动端专用徽章组已移除。
assert.ok(!html.includes('acct-mobile-meta') && !html.includes('acct-mobile-badges'),
  '旧移动端专用徽章组应已移除，PC 与手机共用同一 DOM');
assert.ok(/table\.account-cards \.acct-name\{white-space:normal;overflow:visible/.test(html),
  '长昵称折行显示完整，不省略截断');
assert.ok(/\.acct-badge-row\{display:flex[^}]*flex-wrap:nowrap/.test(html),
  '版本/档位/备注/分组一行不换行');
assert.ok(/\.acct-taskline\{display:flex[^}]*white-space:nowrap/.test(html),
  '任务/签到合并一行小字不换行');
// 手机卡行序：账号(1) 任务签到(2) 出口权重(3) 积分+用量(4,5) 操作
assert.ok(/table\.account-cards td:nth-child\(1\)\{order:1;grid-column:span 6/.test(html),
  '手机卡账号格独占首行');
assert.ok(/table\.account-cards td:nth-child\(4\),\s*table\.account-cards td:nth-child\(5\)\{order:4;grid-column:span 3/.test(html),
  '手机卡积分与用量并排各占一半');
assert.ok(/table\.account-cards td:nth-child\(1\)>\*\{min-width:0;max-width:100%\}/.test(html),
  '账号格直接子项钉 min-width:0，长昵称省略不撑出卡片');

/* ---- 3. 操作区拆平：没有中间空块 ------------------------------------ */

assert.ok(/table\.account-cards \.acct-actions-row\{display:contents\}/.test(html),
  '窄屏下操作区的两行容器应拆平，避免出站身份整块另起一行留出空段');

// 菜单项顺序：导出紧跟同步昵称，删除排在出站身份之后。
const syncAt = html.indexOf("'同步昵称'");
const exportAt = html.indexOf("'导出'", syncAt);
const idGroupAt = html.indexOf('id-btn-group', syncAt);
const deleteAt = html.indexOf("'删除'", idGroupAt);
assert.ok(syncAt > 0 && exportAt > syncAt,
  '「导出」应排在「同步昵称」之后（同一行按钮流里紧挨着）');
assert.ok(idGroupAt > exportAt,
  '出站身份组应排在「导出」之后');
assert.ok(deleteAt > idGroupAt,
  '「删除」应排在出站身份组之后');

/* ---- 4. 桌面布局没被改动 -------------------------------------------- */

// 桌面操作区单行：停用/测试/更多，低频操作进固定定位菜单。
assert.ok(/table\.account-cards \.acct-actions-row\{flex-wrap:nowrap\}/.test(html),
  '桌面操作区应单行不换行');
assert.ok(html.includes('function openAcctMore(btn)'),
  '低频操作应收进更多菜单');
// 六列固定宽：1280 内容区内整表不横滚。
assert.ok(/table\.account-cards\{table-layout:fixed;min-width:860px/.test(html),
  '桌面账号表固定布局、最小宽 860px');

console.log('_test_mobile_account_layout.js: all assertions passed');
