// Lets the scanner page run outside Claude: the same window.claude calls, answered by this server (web.py).
(() => {
  const web = { use: null, show: null, check: () => send('POST', '/api/watch', {}) };
  async function call(url, o = {}) {
    let r;
    try { r = await fetch(url, { ...o, headers: { 'X-Scanner': '1', ...o.headers } }); }
    catch (e) { throw e?.name === 'AbortError' ? { code: 'cancelled' } : { code: 'offline', retryable: true, say: 'No connection right now. Try again when you have a signal.' }; }
    if (r.status === 401) { location.reload(); throw { code: 'signed_out', say: 'Signing in again.' }; }
    if (!r.ok) { const e = await r.json().catch(() => ({})); throw { code: e.code || 'server', retryable: r.status >= 500, say: e.say || 'The server had a problem. Try again.' }; }
    return r;
  }
  const send = (method, url, body) => call(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(r => r.json());
  const spent = u => { if (u) { web.use = u; web.show?.(); } };

  // ---- photos: Claude reads them on the server; the server picks the prompt and keeps the monthly limit
  async function read(kind, o = {}) {
    const { images = [], signal, onText } = o;                 // the server always uses its own model, the one the page asks for
    const f = new FormData(); images.forEach((b, i) => f.append('image', b, `${i}.jpg`));
    let text = '', end = null;
    try {
      const r = await call('/api/read/' + kind, { method: 'POST', body: f, signal }), d = r.body.pipeThrough(new TextDecoderStream()).getReader(); let buf = '';
      for (;;) {
        const { value, done } = await d.read(); if (done) break;
        buf += value; const lines = buf.split('\n'); buf = lines.pop();
        for (const l of lines) { const m = JSON.parse(l); if (m.t) { text += m.t; onText?.({ text, delta: m.t }); } if (m.use) spent(m.use); if (m.end) end = m; }
      }
    } catch (e) { throw { ...(e?.code && typeof e.code === 'string' ? e : { code: signal?.aborted ? 'cancelled' : 'offline', say: 'The connection dropped while Claude was reading.' }), text }; }
    if (!end) throw { code: 'offline', say: 'The connection dropped while Claude was reading.', text };
    if (end.end !== 'ok') throw { code: end.end, say: end.say, text };
    return { text, truncated: !!end.cut, modelApplied: o.model };
  }
  const sample = (_, o) => read('shelf', o);
  sample.limits = async () => ({ images: { maxCount: 5 }, webSearch: false });
  sample.json = async (_, o) => { const { text } = await read('cover', o); try { return JSON.parse(text.match(/\{[\s\S]*\}/)[0]); } catch { return {}; } };

  // ---- the shared list: checked every few seconds while the page is on screen
  const docs = new Map(), subs = new Set(); let since = '', going = false, loaded = false;
  const tell = paths => { for (const s of subs) if (!paths || paths.some(p => s.takes(p))) s.go(); };
  const take = (path, d) => { const h = docs.get(path); if (h && h.rev >= d.rev) return false; docs.set(path, d); return true; };
  async function look() {
    if (going || document.visibilityState !== 'visible') return; going = true;
    try {
      const r = await (await call('/api/data?since=' + since)).json(), hit = [];
      if (r.all) { for (const p of docs.keys()) hit.push(p); docs.clear(); }
      for (const [p, d] of Object.entries(r.docs)) if (take(p, d)) hit.push(p);
      since = r.now; if (!loaded) { loaded = true; tell(); } else if (hit.length) tell(hit);
    } catch {} going = false;
  }
  const live = path => { const d = docs.get(path); return d && d.data !== null ? d : null; };
  const snap = path => ({ id: path.split('/').pop(), exists: !!live(path), data: () => live(path)?.data, metadata: { fromCache: false } });
  const sub = (takes, go) => { const s = { takes, go }; subs.add(s); if (loaded) setTimeout(go); return () => subs.delete(s); };
  async function write(path, body) {
    const r = await send('POST', '/api/data/' + path, body); if (r.gone) return false;
    take(path, r); setTimeout(() => tell([path])); return true;
  }
  const doc = path => ({
    set: v => write(path, { set: v }), delete: () => write(path, { set: null }),
    merge: (v, base) => write(path, { changes: changes(base, v) }),       // changes() is in the page
    onSnapshot: cb => sub(p => p === path, () => cb(snap(path))),
  });
  const collection = c => ({ doc: id => doc(c + '/' + id), onSnapshot: cb => sub(p => p.startsWith(c + '/'), () => cb({ docs: [...docs.keys()].filter(p => p.startsWith(c + '/') && live(p)).map(snap), metadata: { fromCache: false } })) });
  look(); setInterval(look, 3000); document.addEventListener('visibilitychange', look);

  const mcp = { callTool: async (_, tool, input) => ({ payload: await send('POST', '/api/prices/' + tool, input) }) };
  const downloads = { save: async ({ filename, data }) => { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([data], { type: filename.endsWith('.json') ? 'application/json' : 'text/csv' })); a.download = filename; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 30000); } };
  const assets = {                        // shelf photos, kept on the server and shown from /_blob/<id>
    upload: async b => (await call('/api/photos', { method: 'POST', headers: { 'Content-Type': 'image/jpeg' }, body: b })).json(),
    delete: async id => (await call('/api/photos/' + id, { method: 'DELETE' })).json(),
  };
  const all = { sample, mcp, downloads, assets, db: { doc, collection } };
  window.claude = { web, use: async n => all[n] || null };
  call('/api/use').then(r => r.json()).then(spent).catch(() => {});
})();
