/* 账号池告警横幅的行为契约。
 *
 * 横幅把 /plus/alerts 的列表画成一条常驻提示：
 *  - 没有告警时隐藏；有告警时显示，最严重的一条决定颜色（error 红 / warn 黄）；
 *  - 多条时第一条作正文，其余折叠成「另有 N 条」；
 *  - 「收起」只对当前这组告警有效：签名（等级:代码:消息）不变就不再显示，
 *    内容一变（又一个区域被暂停）横幅重新出现；
 *  - 登出（clearPanelData）必须把它藏起来，否则下一个登录的人先看到上一个人的状态；
 *  - 轮询单飞：上一份没回来时不叠加请求；请求失败不打扰使用者。
 *
 * Run with Node: node tests/_test_pool_alert_banner.js
 */
'use strict';
const assert = require('assert');
const dom = require('./_dom_stub.js');
const {dashboardScript} = require('./_dashboard_source.js');

const script = dashboardScript();
const EXPORTS = ['renderPoolAlerts', 'hidePoolAlertBanner', 'dismissPoolAlertBanner',
                 'gotoPoolAlerts', 'loadPoolAlerts', 'clearPanelData',
                 'switchMainTab', 'currentMainTab', 'PANEL_TOKEN'];

function okJson(data){
  return {ok: true, status: 200, json: () => Promise.resolve(data)};
}

function boot(routes, options){
  const opts = options || {};
  const calls = [];
  const table = Object.keys(routes || {}).sort((a, b) => b.length - a.length);
  const fetchImpl = (url, init) => {
    const u = String(url);
    const rec = {url: u, init: init || {}};
    calls.push(rec);
    for (const prefix of table){
      if (u.startsWith(prefix)) return routes[prefix](u, rec.init, rec);
    }
    return Promise.resolve(okJson({authenticated: false}));
  };
  dom.installDom(Object.assign({}, opts, {fetch: fetchImpl}));
  // 脚本在求值时从 sessionStorage 读面板 token（页面真实读取处）；要带上会话头
  // 的用例在这里预置。PANEL_STORE 的键名取自脚本，不在测试里重复。
  if(opts.sessionToken) sessionStorage.setItem('wb-proxy-panel-token', opts.sessionToken);
  const api = new Function(script + '\nreturn {' + EXPORTS + '};')();
  // getElementById 按需建元素（与页面行为一致）；先取一次让各用例拿到同一个。
  const el = document.getElementById('poolAlertBanner');
  return {api, calls, el};
}

const HOLD = {level: 'error', code: 'restriction_hold', tab: 'accounts',
               message: '国际版 区域因上游风控暂停派发，9 分钟后恢复'};
const DEGRADED = {level: 'warn', code: 'realm_degraded', tab: 'accounts',
                  message: '国内版 仅 1/4 个账号可用'};

let checks = 0;
function check(ok, msg){
  assert.ok(ok, msg);
  checks += 1;
}

(async () => {
  /* 1) 没有告警：隐藏。 */
  {
    const {api, el} = boot({});
    el.hidden = false;
    api.renderPoolAlerts([]);
    check(el.hidden === true, '空列表应隐藏横幅');
    api.renderPoolAlerts(undefined);
    check(el.hidden === true, '缺载荷也应隐藏横幅（不抛错）');
  }

  /* 2) 一条 error：显示、红色、正文是它的消息、没有「另有」。 */
  {
    const {api, el} = boot({});
    api.renderPoolAlerts([HOLD]);
    check(el.hidden === false, '有告警应显示');
    check(el.getAttribute('data-level') === 'error', 'error 级应标为 error');
    check(document.getElementById('poolAlertText').textContent === HOLD.message, '正文是第一条的消息');
    check(document.getElementById('poolAlertMore').textContent === '', '只有一条时不显示「另有」');
  }

  /* 3) 两条、最严重的是 error：颜色跟最严重的走，其余折叠。 */
  {
    const {api, el} = boot({});
    api.renderPoolAlerts([DEGRADED, HOLD]);
    check(el.getAttribute('data-level') === 'error', '只要有一条 error 就是 error');
    check(document.getElementById('poolAlertText').textContent === DEGRADED.message, '正文仍是第一条');
    check(document.getElementById('poolAlertMore').textContent === '另有 1 条', '其余折叠成计数');
  }

  /* 4) 只有 warn：黄色。 */
  {
    const {api, el} = boot({});
    api.renderPoolAlerts([DEGRADED]);
    check(el.getAttribute('data-level') === 'warn', '没有 error 时是 warn');
  }

  /* 5) 收起：同一组告警不再显示；内容变化后重新出现。 */
  {
    const {api, el} = boot({});
    api.renderPoolAlerts([HOLD]);
    api.dismissPoolAlertBanner();
    check(el.hidden === true, '收起后隐藏');
    api.renderPoolAlerts([HOLD]);
    check(el.hidden === true, '同样内容轮询回来仍保持收起');
    api.renderPoolAlerts([HOLD, DEGRADED]);
    check(el.hidden === false, '内容一变就重新出现');
  }

  /* 6) 收起后告警消失、再原样出现：算新情况，应该显示。 */
  {
    const {api, el} = boot({});
    api.renderPoolAlerts([HOLD]);
    api.dismissPoolAlertBanner();
    api.renderPoolAlerts([]);
    api.renderPoolAlerts([HOLD]);
    check(el.hidden === false, '中间恢复健康后，同一个问题再出现应重新提示');
  }

  /* 7) 登出清理：clearPanelData 把横幅藏起来。 */
  {
    const {api, el} = boot({'/settings': () => Promise.resolve(okJson({}))});
    api.renderPoolAlerts([HOLD]);
    api.clearPanelData();
    check(el.hidden === true, 'clearPanelData 应隐藏横幅');
  }

  /* 8) loadPoolAlerts：请求带面板头；轮询单飞；非 2xx 不动横幅；失败不抛。 */
  {
    const pending = [];
    const {api, el, calls} = boot({
      '/plus/alerts': () => new Promise(resolve => pending.push(resolve)),
    }, {sessionToken: 'session-token-for-test'});
    const p1 = api.loadPoolAlerts();
    const p2 = api.loadPoolAlerts();
    check(pending.length === 1, '上一份未落定时不叠加请求，实际 ' + pending.length);
    pending[0](okJson({ok: true, alerts: [HOLD]}));
    await Promise.all([p1, p2]);
    check(el.hidden === false && el.getAttribute('data-level') === 'error', '落定后画出');
    // 面板的 fetch 包装会先问一次 /panel/status（既有机制），这里只看告警那一条。
    const alertCalls = calls.filter(c => c.url === '/plus/alerts');
    check(alertCalls.length === 1, '/plus/alerts 只应请求一次，实际 ' + alertCalls.length);
    check(alertCalls[0].init.cache === 'no-store', '告警不读缓存');
    check(alertCalls[0].init.headers['X-Panel-Token'] === 'session-token-for-test',
      '请求带面板会话头');
  }
  {
    const {api, el} = boot({'/plus/alerts': () => Promise.resolve({ok: false, status: 503})});
    api.renderPoolAlerts([HOLD]);
    await api.loadPoolAlerts();
    check(el.hidden === false, '非 2xx 不改动现有横幅');
  }
  {
    const {api, el} = boot({'/plus/alerts': () => Promise.reject(new Error('down'))});
    el.hidden = true;
    await api.loadPoolAlerts();
    check(el.hidden === true, '网络错误不显示横幅也不抛错');
  }

  /* 9) 查看：跳到告警指出的页签，并清掉收起状态。 */
  {
    const {api, el} = boot({});
    api.renderPoolAlerts([HOLD]);
    api.dismissPoolAlertBanner();
    api.gotoPoolAlerts();
    // 账号区块默认合并进总览/网关页（switchMainTab 自己会把 accounts 折过去），
    // 所以这里断言的是「离开了别的页、落在承载账号区块的页上」。
    check(['accounts', 'overview', 'gateway'].includes(api.currentMainTab),
      '应切到承载账号区块的页，实际 ' + api.currentMainTab);
    api.renderPoolAlerts([HOLD]);
    check(el.hidden === false, '点过查看后同一组告警可以再次提示');
  }

  /* 10) 页面标记：hidden 属性控制显示，样式里不能用行内 display。 */
  {
    const html = require('./_dashboard_source.js').dashboardHtml();
    const tag = html.match(/<div id="poolAlertBanner"[^>]*>/)[0];
    check(/\shidden\b/.test(tag), '初始为 hidden');
    check(/role="alert"/.test(tag), 'role=alert 让读屏器播报');
    check(/aria-live="polite"/.test(tag), 'aria-live=polite');
    check(!/style="[^"]*display\s*:/.test(tag), '不用行内 display（会盖掉 hidden）');
    check(/#poolAlertBanner\[hidden\]\{display:none\}/.test(html), '样式里 hidden 即不显示');
  }

  console.log('pool alert banner: all checks passed (' + checks + ')');
})().catch(err => {
  console.error(err && err.stack || err);
  process.exit(1);
});
