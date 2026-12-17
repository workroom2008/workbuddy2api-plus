/* 用量页整页数据管道回归（2026-12-17 事故）。
 *
 * 事故：drawSpark 里误写 root.getPropertyValue（本作用域无 root），
 * 时序点数 >= 2 时每次抛 ReferenceError；loadRange 渲染尾巴顺序执行
 * 且无隔离，renderDim/loadRecent 永远轮不到——用量明细与最近请求
 * 永远「加载中…」、维度计数全 0，而 KPI/分布等模块照常。服务端日志
 * 里看不到 /usage/* 是因为 log_message 静默成功 GET 轮询，并非没发。
 *
 * 本套件钉住：
 *  1) drawSpark 不再引用未定义的 root，且真能画完；
 *  2) loadRange 三路独立落定 + 渲染步隔离：任一路/任一步失败，
 *     renderDim 与 loadRecent 照样执行，失败原因落进 state；
 *  3) getJSON 轮询读超时落定为「请求超时」且单飞登记被摘除；
 *  4) 各模块失败都落 moduleErrorHtml 错误态（源码标记），经典布局
 *     也有 loadBoardModules 数据管道。
 *
 * Run with Node: node tests/_test_usage_pipeline.js
 */
'use strict';

const assert = require('assert');
const {dashboardHtml} = require('./_dashboard_source.js');

const html = dashboardHtml();

function sliceBetween(startMark, endMark) {
  const start = html.indexOf(startMark);
  const end = html.indexOf(endMark, start);
  assert.ok(start > 0 && end > start,
    `dashboard.html 里找不到 ${startMark} .. ${endMark}，测试需要更新`);
  return html.slice(start, end);
}

/* ---- 1) drawSpark 真能画完，不引用未定义的 root ---- */
{
  const src = sliceBetween('function drawSpark(', 'function drawSparks(');
  assert.ok(!/=\s*root\.getPropertyValue/.test(src),
    'drawSpark 不许再引用未定义的 root（事故根源）');
  assert.ok(src.includes("seriesColor('--panel')"),
    'drawSpark 末点描边应走 seriesColor(--panel)');
  const calls = [];
  const ctx = new Proxy({}, {
    get: (t, k) => {
      if (k === 'createLinearGradient') return () => ({addColorStop() {}});
      return (...a) => { calls.push(k); };
    },
    set: () => true,
  });
  const canvas = {clientWidth: 120, clientHeight: 44, width: 0, height: 0,
                  getContext: () => ctx};
  const factory = new Function('$', 'seriesColor', 'window',
    src + '\nreturn drawSpark;');
  const drawSpark = factory(() => canvas, () => '#123456',
                            {devicePixelRatio: 1});
  drawSpark('sparkTokens', [1, 5, 3, 9], '--chart-bar');  // 不抛即通过
  assert.ok(calls.includes('stroke'), 'drawSpark 应真正描边');
}

/* ---- 2) loadRange 隔离：失败不连带 renderDim/loadRecent ---- */
async function loadRangeCase({apiImpl, drawSparksImpl}) {
  const src = sliceBetween('let WBA_GEN = 0;', 'async function loadPerfFold(');
  const seen = {renderDim: 0, loadRecent: 0, renderKpis: 0};
  const state = {range: 'today', analytics: null, series: null,
                 analyticsError: '', seriesError: ''};
  const factory = new Function(
    'state', 'api', 'rangeParams', 'pollUntil', 'loadPrevSummary',
    'renderKpis', 'renderSeriesMeta', 'drawSeries', 'drawSparks',
    'renderDim', 'loadRecent', '$', 'moduleErrorMsg', 'prevSummary',
    src + '\nreturn {loadRange, getPrev: () => prevSummary};');
  const mod = factory(
    state, apiImpl, () => 'range=today', () => 0, async () => null,
    () => { seen.renderKpis++; }, () => {}, () => {}, drawSparksImpl,
    () => { seen.renderDim++; }, () => { seen.loadRecent++; },
    () => ({style: {}}), (e) => String((e && e.message) || e), null);
  await mod.loadRange(false);
  return {seen, state};
}

(async () => {
  // timeseries 失败、analytics 成功：明细与最近请求照常跑
  {
    const {seen, state} = await loadRangeCase({
      apiImpl: async (url) => {
        if (url.includes('/usage/timeseries')) throw new Error('500');
        return {summary: {window: {}}};
      },
      drawSparksImpl: () => {},
    });
    assert.strictEqual(seen.renderDim, 1, 'timeseries 失败不许挡 renderDim');
    assert.strictEqual(seen.loadRecent, 1, 'timeseries 失败不许挡 loadRecent');
    assert.strictEqual(state.seriesError, '500');
    assert.strictEqual(state.analyticsError, '');
    assert.ok(state.analytics, 'analytics 成功应落 state');
  }
  // 渲染步抛错（事故形态）：后面的模块照常跑
  {
    const {seen} = await loadRangeCase({
      apiImpl: async () => ({summary: {window: {}}, series: []}),
      drawSparksImpl: () => { throw new ReferenceError('root is not defined'); },
    });
    assert.strictEqual(seen.renderDim, 1, 'drawSparks 抛错不许挡 renderDim');
    assert.strictEqual(seen.loadRecent, 1, 'drawSparks 抛错不许挡 loadRecent');
  }
  // analytics 失败：错误原因落 state，供错误态渲染
  {
    const {seen, state} = await loadRangeCase({
      apiImpl: async (url) => {
        if (url.includes('/usage/analytics')) throw new Error('请求超时');
        return {series: []};
      },
      drawSparksImpl: () => {},
    });
    assert.strictEqual(state.analyticsError, '请求超时');
    assert.strictEqual(seen.renderDim, 1);
    assert.strictEqual(seen.loadRecent, 1);
  }

  /* ---- 3) getJSON 超时落定 + 单飞摘除 ---- */
  {
    const src = sliceBetween('async function getJSON(', 'const POLL_READ');
    let fetches = 0;
    const fetchStub = (url, opts) => {
      fetches++;
      return new Promise((resolve, reject) => {
        if (opts && opts.signal) {
          opts.signal.addEventListener('abort',
            () => reject(new Error('AbortError')));
        }
      });
    };
    const factory = new Function(
      'GATEWAY_DOWN', 'GETJSON_INFLIGHT', 'GETJSON_STALE_MS',
      'authHeaders', 'panelSessionLost', 'fetch',
      src + '\nreturn getJSON;');
    const getJSON = factory(false, new Map(), 60000,
                            () => ({}), () => {}, fetchStub);
    await assert.rejects(
      getJSON('/usage/analytics', {revalidate: true, timeoutMs: 30}),
      /请求超时/, '挂死的轮询读必须超时落定，不许永远加载中');
    await assert.rejects(
      getJSON('/usage/analytics', {revalidate: true, timeoutMs: 30}),
      /请求超时/);
    assert.strictEqual(fetches, 2,
      '超时后单飞登记必须摘除，重试要发新请求而不是陪死请求等');
  }

  /* ---- 4) 错误态接线标记 ---- */
  for (const marker of [
    "moduleErrorHtml('wbaRetryRecent()'",       // 最近请求
    "moduleErrorHtml('wbaRetryRange()'",        // 用量明细
    "moduleErrorHtml('wbaRetryFolds()'",        // 性能分位折叠区
    "moduleErrorHtml('wbaRetryHeat()'",         // 工作回溯
    "moduleErrorHtml('loadBoardExtras(true)'",  // 性能与活跃
    "moduleErrorHtml('loadRemainingUsage()'",   // 剩余用量
    "moduleErrorHtml('loadCreditHistory()'",    // 积分扣减
    "moduleErrorHtml('loadCreditGrants()'",     // 积分获取
    "moduleErrorHtml('loadActivityBoard()'",    // 签到记录
    'window.loadBoardModules = async function(force)',
    'var NEXT_UI = !!window.__NEXT_UI__;',      // 经典布局保留数据管道
    'Promise.allSettled([',                     // 独立落定
  ]) {
    assert.ok(html.includes(marker), `缺少错误态/隔离接线: ${marker}`);
  }
  // 板块 retry 变量确实指向强制刷新
  assert.ok(html.includes("var retry = 'loadBoardModules(true)';"),
    '分布/每日/额度错误态重试必须绕过 30 秒节流');

  console.log('usage pipeline assertions passed');
})().catch((err) => { console.error(err); process.exit(1); });
