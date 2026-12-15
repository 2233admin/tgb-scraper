const { spawn } = require('node:child_process');
const { join } = require('node:path');
const { createInterface } = require('node:readline');
const { setTimeout: sleep } = require('node:timers/promises');

const NAVIGATION_GAP_MS = 4000;

function connect(launcher, deadline) {
  const child = spawn(process.env.ComSpec || 'cmd.exe', ['/d', '/s', '/c', `""${launcher}""`], {
    stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true, windowsVerbatimArguments: true,
  });
  let id = 0;
  let pending;
  let stderr = '';
  let closed;
  const send = message => child.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n');
  const fail = error => {
    closed = error;
    pending?.finish(error);
  };
  child.stderr.setEncoding('utf8');
  child.stderr.on('data', chunk => { stderr = (stderr + chunk).slice(-400); });
  child.stdin.on('error', fail);
  child.on('error', fail);
  child.on('close', code => fail(Error(`Kaze connector exited ${code}: ${stderr.trim()}`)));
  createInterface({ input: child.stdout }).on('line', line => {
    let reply;
    try { reply = JSON.parse(line); } catch { return; }
    if (!pending || reply.id !== pending.id) return;
    pending.finish(reply.error ? Error(reply.error.message) : null, reply.result);
  });

  return {
    send,
    request(method, params, limit = 30000) {
      if (closed) return Promise.reject(closed);
      const timeout = Math.min(limit, deadline - performance.now());
      if (timeout <= 0) return Promise.reject(Error('batch deadline exceeded'));
      return new Promise((resolve, reject) => {
        const requestId = ++id;
        const timer = setTimeout(() => {
          send({ method: 'notifications/cancelled', params: { requestId } });
          pending?.finish(Error(`Kaze request timeout: ${method}`));
        }, timeout);
        pending = { id: requestId, finish(error, value) {
          clearTimeout(timer);
          pending = undefined;
          if (error) reject(error);
          else resolve(value);
        } };
        send({ id: requestId, method, params });
      });
    },
    close() { child.stdin.end(); },
  };
}

async function readSearch(pathname) {
  const visible = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility === 'visible';
  const count = /^(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)([万亿])?$/;
  const metadata = /^(?:\d{1,2}:\d{2}(?::\d{2})?|\d{4}[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?|刚刚|今天|昨天|前天|\d+\s*(?:秒|分钟|小时|天|周|个月|月|年)前|合集|视频|作者)$/;

  function read() {
    if (location.hostname !== 'www.douyin.com' || decodeURIComponent(location.pathname) !== pathname) {
      return { state: 'blocked', reason: 'unexpected search destination' };
    }
    const body = document.body?.innerText ?? '';
    const banners = body.split('\n').map(text => text.trim());
    if (banners.some(line => /^(?:请完成安全验证|请完成验证|滑块验证|安全验证|访问过于频繁|操作过于频繁|请求过于频繁|请稍后再试)$/.test(line)) ||
        [...document.querySelectorAll('#captcha-verify-image,[id^="captcha_container"]')].some(visible)) {
      return { state: 'blocked', reason: 'site verification or rate limit' };
    }
    if (banners.some(line => /^(?:登录后查看更多内容|登录后查看全部结果|请先登录|登录后继续搜索)$/.test(line)) ||
        [...document.querySelectorAll('[class*="login-mask"],[class*="LoginMask"],[class*="login-modal"]')].some(visible)) {
      return { state: 'blocked', reason: 'site login required' };
    }

    const rows = [];
    const withoutCaption = [];
    const seen = new Set();
    let invalidCard = false;
    for (const card of document.querySelectorAll('[data-e2e="scroll-list"] li')) {
      if (seen.size >= 20) break;
      const a = [...card.querySelectorAll('a[href*="/video/"]')].find(visible);
      if (!a) continue;
      const url = new URL(a.href);
      if (url.hostname !== 'www.douyin.com' || !/^\/video\/\d+$/.test(url.pathname) || seen.has(url.pathname)) continue;
      seen.add(url.pathname);
      const labels = [...card.querySelectorAll('*')].filter(e => !e.children.length && visible(e))
        .map(e => e.innerText?.trim()).filter(Boolean);
      const authorMarker = labels.indexOf('@');
      const author = authorMarker < 0 ? '' : labels[authorMarker + 1] ?? '';
      const firstCount = labels.slice(0, authorMarker < 0 ? labels.length : authorMarker).map(label => label.match(count)).find(Boolean);
      const likes = firstCount && Math.round(Number(firstCount[1].replaceAll(',', '')) * ({ 万: 10000, 亿: 100000000 }[firstCount[2]] ?? 1));
      const desc = labels.filter((label, i) => (authorMarker < 0 || i < authorMarker) && !metadata.test(label) && !count.test(label))
        .reduce((longest, label) => label.length > longest.length ? label : longest, '');
      if (!Number.isSafeInteger(likes)) {
        invalidCard = true;
      } else if (desc) {
        rows.push({ rank: seen.size, url: 'https://www.douyin.com' + url.pathname, desc: desc.slice(0, 500), author, likes });
      } else {
        const remaining = card.innerText.split('\n').map(line => line.trim()).filter(Boolean);
        const cardMetadata = new Set(['@', author, '@' + author, '@ ' + author]);
        if (author && remaining.every(line => cardMetadata.has(line) || metadata.test(line) || count.test(line))) {
          withoutCaption.push(seen.size);
        } else {
          invalidCard = true;
        }
      }
    }
    if (rows.length && !invalidCard) return { state: 'results', rows, without_caption: withoutCaption };
    if (!seen.size && banners.some(line => /^(?:暂无相关搜索结果|没有找到相关结果|搜索结果为空)$/.test(line))) {
      return { state: 'empty' };
    }
    return { state: 'failed', reason: seen.size ? 'visible video cards have incomplete text or engagement' : 'no recognized result cards or empty state' };
  }

  const ready = result => result.state !== 'failed' && !result.without_caption?.length;
  const first = read();
  if (ready(first)) return first;
  return await new Promise(resolve => {
    const stop = result => { observer.disconnect(); clearTimeout(timer); resolve(result); };
    const observer = new MutationObserver(() => {
      const result = read();
      if (ready(result)) stop(result);
    });
    const timer = setTimeout(() => stop(read()), 12000);
    observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true });
  });
}

async function run(keywords, deadline) {
  if (process.platform !== 'win32' || !process.env.APPDATA) throw Error('Kaze launcher requires the Windows desktop user');
  const launcher = join(process.env.APPDATA, 'Kite', 'bin', 'kaze-mcp.cmd');
  const client = connect(launcher, deadline);
  try {
    await client.request('initialize', { protocolVersion: '2025-03-26', capabilities: {},
      clientInfo: { name: 'tgb-douyin-search', version: '1' } });
    client.send({ method: 'notifications/initialized' });
    const { tools } = await client.request('tools/list', {});
    const properties = tools.find(tool => tool.name === 'js')?.inputSchema?.properties ?? {};
    const input = ['code', 'script'].find(key => Object.hasOwn(properties, key));
    if (!input) throw Error('Kaze did not advertise its browser script tool');

    let previous = -Infinity;
    for (const keyword of keywords) {
      const pause = Math.max(0, previous + NAVIGATION_GAP_MS - performance.now());
      if (performance.now() + pause >= deadline) throw Error('batch deadline exceeded');
      if (pause) await sleep(pause);
      console.error(`搜索 ${keyword}`);
      const pathname = '/search/' + keyword;
      const url = 'https://www.douyin.com/search/' + encodeURIComponent(keyword) + '?type=video';
      const options = JSON.stringify({ arg: pathname, timeoutMs: 15000 });
      const source = `let t=await browser.tabs.new(${JSON.stringify(url)});let value;try{value=await t.evaluate(${readSearch.toString()},${options});}finally{await t.close();}value;`;
      previous = performance.now();
      let result;
      try {
        const reply = await client.request('tools/call', { name: 'js', arguments: { [input]: source, maxChars: 45000 } }, 45000);
        const text = reply.content?.find(item => item.type === 'text')?.text;
        if (reply.isError) throw Error(text?.slice(0, 300) || 'Kaze refused browser request');
        const decoded = JSON.parse(text);
        if (!decoded.ok || !decoded.value?.state) throw Error(text.slice(0, 300));
        result = decoded.value;
      } catch (error) {
        result = { state: 'failed', reason: error.message };
      }
      console.log(JSON.stringify({ keyword, ...result }));
      if (result.state !== 'results' && result.state !== 'empty') return 1;
    }
    return 0;
  } finally {
    client.close();
  }
}

const [budget, words] = process.argv.slice(2);
run(JSON.parse(words), performance.now() + Number(budget)).then(code => { process.exitCode = code; }, error => {
  console.error(`Kaze: ${error.message}`);
  process.exitCode = 1;
});
