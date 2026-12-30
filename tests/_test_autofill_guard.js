/* 防浏览器自动填充：账号搜索框曾被识别为登录账号框、自动填 admin 导致
 * 筛选 0/5 不显示账号（老板截图 2026-12-30）。非登录输入框一律
 * autocomplete=off + 密码管理器忽略属性；搜索框 readonly 聚焦解锁；
 * 登录密码框保持 current-password 正常填充。
 * Run: node tests/_test_autofill_guard.js */
'use strict';
const assert = require('assert');
const {dashboardHtml} = require('./_dashboard_source.js');
const html = dashboardHtml();

// 账号搜索框：改名去 username 语义 + 全套防填充
const acct = html.match(/<input id="wbAccountFilterQ"[^>]*>/);
assert.ok(acct, '账号搜索框 id 应为 wbAccountFilterQ');
for (const frag of ['name="wb-account-filter-q"', 'type="search"',
    'autocomplete="off"', 'data-lpignore="true"', 'data-1p-ignore',
    'data-form-type="other"', 'readonly',
    'onfocus="this.removeAttribute(\'readonly\')"']) {
  assert.ok(acct[0].includes(frag), '账号搜索框缺 ' + frag + ': ' + acct[0]);
}
assert.ok(!acct[0].includes('搜索账号'), 'aria-label 不能带账号语义');
assert.ok(!html.includes('accountSearchFilter'), '旧 id 不应残留');

// 其它静态搜索/筛选框同类防护
for (const id of ['recentModelFilter', 'modelCatalogFilter', 'logSearchInput',
                  'cmPkgSearch', 'promptPickerSearch', 'setDailyChatModelSearch']) {
  const m = html.match(new RegExp('<input[^>]*id="' + id + '"[\\s\\S]*?>'));
  assert.ok(m, '找不到搜索框 ' + id);
  assert.ok(m[0].includes('autocomplete="off"'), id + ' 缺 autocomplete=off');
  assert.ok(m[0].includes('data-lpignore="true"'), id + ' 缺 data-lpignore');
  assert.ok(m[0].includes('readonly'), id + ' 缺 readonly 聚焦解锁');
}

// 全站非登录输入框：除登录/改密外不许出现 current/new-password 以外的填充语义，
// 且每个 input 都带防填充标记（登录框除外）
const inputs = html.match(/<input\b[^>]*>/g) || [];
assert.ok(inputs.length > 100, 'input 数量异常: ' + inputs.length);
for (const tag of inputs) {
  if (tag.includes('id="panelPwdInput"')) {
    assert.ok(tag.includes('autocomplete="current-password"'),
      '登录密码框应保持 current-password');
    continue;
  }
  assert.ok(tag.includes('data-lpignore="true"'),
    '非登录 input 缺 data-lpignore: ' + tag.slice(0, 160));
  const ac = tag.match(/autocomplete="([^"]*)"/);
  assert.ok(ac, '非登录 input 缺 autocomplete: ' + tag.slice(0, 160));
  assert.ok(['off', 'current-password', 'new-password'].includes(ac[1]),
    'autocomplete 值异常 ' + ac[1] + ': ' + tag.slice(0, 160));
  assert.ok(!/name="(username|user|account|login|email)"/i.test(tag),
    'name 不能是登录语义: ' + tag.slice(0, 160));
}

// 改密框语义正确（当前/新），身份版本面板密码框已改 off 不再配对填充
assert.ok(/<input[^>]*id="setPwdCurrent"[\s\S]*?autocomplete="current-password"/.test(html));
assert.ok(/<input[^>]*id="setPwdNew"[\s\S]*?autocomplete="new-password"/.test(html));
assert.ok(/<input id="setIdentityVersionPassword"[^>]*autocomplete="off"/.test(html));

console.log('autofill guard ok (' + inputs.length + ' inputs)');
