/* 键盘可达性：对话框的 Esc 关闭、区域切换卡片的键盘操作。
 *
 *  - 弹层各自处理 Esc 的只有几个，其余只能点关闭按钮；统一的监听在 Esc 时
 *    触发最上层可见对话框自己的关闭按钮（各弹层原有的收尾逻辑照常执行）；
 *  - 没有关闭按钮的对话框不处理；没画在屏幕上的（getClientRects 为空）不处理；
 *    别的组件已处理过的（defaultPrevented）不插手；
 *  - 同时开着两个弹层时只关最上面那个；
 *  - 区域切换卡片（#tabIntl / #tabCn）是 role=button + tabindex，Enter 与
 *    空格都能切换，aria-pressed 随 updateUI 同步；
 *  - 静态标记里每个有 id 的 input 都有 label、隐式 label 或 aria-label 之一。
 *
 * DOM 桩按选择器字符串查表（见 _dom_stub.js 顶部说明），所以这里的每个用例
 * 都把「页面的 querySelectorAll('[role="dialog"]') 该返回什么」显式交给桩。
 *
 * Run with Node: node tests/_test_dialog_escape.js
 */
'use strict';
const assert = require('assert');
const dom = require('./_dom_stub.js');
const {dashboardHtml, dashboardScript} = require('./_dashboard_source.js');

const html = dashboardHtml();
const script = dashboardScript();
let checks = 0;
function check(ok, msg){ assert.ok(ok, msg); checks += 1; }

function dialog(id, visible, withClose){
  const dlg = dom.makeElement('div');
  dlg.id = id;
  dlg.setAttribute('role', 'dialog');
  dlg.getClientRects = () => (visible ? [{}] : []);
  const state = {clicks: 0};
  if(withClose){
    const x = dom.makeElement('button');
    x.className = 'modal-x';
    x.click = () => { state.clicks += 1; dlg.getClientRects = () => []; };
    dlg.querySelector = (sel) => (sel.indexOf('.modal-x') >= 0 ? x : null);
  }else{
    dlg.querySelector = () => null;
  }
  return {dlg, state};
}

function boot(dialogs){
  // 页面先问 document 拿所有对话框，再在各自里面找关闭按钮。
  dom.installDom({
    querySelectorAll: {'[role="dialog"]': dialogs},
  });
  const handlers = [];
  const real = document.addEventListener;
  document.addEventListener = (type, fn) => { if(type === 'keydown') handlers.push(fn); };
  try{
    new Function(script)();              // 注册页面里的全局监听
  }finally{
    document.addEventListener = real;
  }
  return (key, opts) => {
    const ev = Object.assign({key, defaultPrevented: false,
      preventDefault(){ this.defaultPrevented = true; }}, opts || {});
    for(const fn of handlers) fn(ev);
    return ev;
  };
}

(async () => {
  /* 1) 可见 + 有关闭按钮：Esc 触发它的关闭按钮。 */
  {
    const a = dialog('a', true, true);
    boot([a.dlg])('Escape');
    check(a.state.clicks === 1, 'Esc 应点击可见对话框的关闭按钮');
  }

  /* 2) 不可见（没有 client rect）：不处理。 */
  {
    const b = dialog('b', false, true);
    boot([b.dlg])('Escape');
    check(b.state.clicks === 0, '隐藏的对话框不应被关闭');
  }

  /* 3) 没有关闭按钮：不处理（有意不可取消的流程）。 */
  {
    const c = dialog('c', true, false);
    boot([c.dlg])('Escape');
    check(c.dlg.getClientRects().length === 1, '没有关闭按钮的对话框保持原状');
  }

  /* 4) 别的组件已处理过：不插手。 */
  {
    const d = dialog('d', true, true);
    boot([d.dlg])('Escape', {defaultPrevented: true});
    check(d.state.clicks === 0, '已处理过的 Esc 不再重复处理');
  }

  /* 5) 两个弹层同时可见：只关最上面那个。 */
  {
    const e = dialog('e', true, true);
    const f = dialog('f', true, true);
    boot([e.dlg, f.dlg])('Escape');
    check(e.state.clicks === 0 && f.state.clicks === 1,
      '只关闭最上层对话框，实际 ' + e.state.clicks + '/' + f.state.clicks);
  }

  /* 6) 不是 Esc 的按键不触发。 */
  {
    const g = dialog('g', true, true);
    boot([g.dlg])('Enter');
    check(g.state.clicks === 0, '其他按键不关闭对话框');
  }

  /* 7) 区域切换卡片：键盘可达、按下状态随视图同步。 */
  {
    const intl = html.match(/<div id="tabIntl"[^>]*>/)[0];
    const cn = html.match(/<div id="tabCn"[^>]*>/)[0];
    for(const [tag, name] of [[intl, 'tabIntl'], [cn, 'tabCn']]){
      check(/role="button"/.test(tag), name + ' 应为 role=button');
      check(/tabindex="0"/.test(tag), name + ' 应可用 Tab 聚焦');
      check(/aria-label="[^"]+"/.test(tag), name + ' 应有可读名称');
      check(/Enter/.test(tag) && /' '/.test(tag), name + ' 应响应 Enter 与空格');
    }
    check(/aria-pressed="true"/.test(intl) && /aria-pressed="false"/.test(cn),
      '初始按下状态应与 active 类一致');
    const start = script.indexOf('function updateUI');
    const sync = script.slice(start, start + 3000);
    check(/tIntl[\s\S]{0,120}aria-pressed/.test(sync) && /tCn[\s\S]{0,120}aria-pressed/.test(sync),
      'updateUI 应同步 aria-pressed');
  }

  /* 8) 输入框名称覆盖。 */
  {
    const body = html.slice(html.indexOf('<body>')).replace(/<script[\s\S]*?<\/script>/g, '');
    const labels = [...body.matchAll(/<label\b[^>]*>([\s\S]*?)<\/label>/g)];
    const inside = (i) => labels.some(m => i >= m.index && i < m.index + m[0].length);
    const missing = [];
    for(const m of body.matchAll(/<input[^>]*\bid="([^"]+)"[^>]*>/g)){
      if(/aria-label="[^"]+"/.test(m[0])) continue;
      if(new RegExp('for="' + m[1] + '"').test(body)) continue;
      if(inside(m.index)) continue;
      missing.push(m[1]);
    }
    check(missing.length === 0, '缺少可读名称的输入框: ' + missing.join(', '));
  }

  console.log('dialog escape / keyboard access: all checks passed (' + checks + ')');
})().catch(err => {
  console.error(err && err.stack || err);
  process.exit(1);
});
