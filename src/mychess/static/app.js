"use strict";
const $app = document.getElementById("app");
const $player = document.getElementById("player");
$player.value = localStorage.getItem("mychess.player") || "";
$player.onchange = () => localStorage.setItem("mychess.player", $player.value.trim());

/* Settings live in the browser (localStorage). llm / commentary are server profile names
   ("" = the server's default [llm]); commentary "off" = no commentator. */
const OFF = "off";
const settings = {llm: "", llmName: "", commentary: "", tts: false, voice: "",
  ...JSON.parse(localStorage.getItem("mychess.settings") || "{}")};
if (!localStorage.getItem("mychess.settings") && localStorage.getItem("mychess.tts") === "1") settings.tts = true;
const saveSettings = () => localStorage.setItem("mychess.settings", JSON.stringify(settings));
const me = () => $player.value.trim();

const GLYPH = {K:"♔",Q:"♕",R:"♖",B:"♗",N:"♘",P:"♙",k:"♚",q:"♛",r:"♜",b:"♝",n:"♞",p:"♟"};
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstChild; };

async function api(path, method = "GET", body) {
  const r = await fetch("/api" + path, {
    method, headers: body ? {"Content-Type": "application/json"} : {},
    body: body ? JSON.stringify(body) : undefined});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || r.status));
  return data;
}

let profilesP = null;
const profiles = () => profilesP || (profilesP = api("/llm-profiles").catch(x => { profilesP = null; throw x; }));
const profileLabel = p => `${p.name || "default"} — ${p.model}${p.ready ? "" : " (no API key on the server)"}`;
const profileOptions = (ps, sel, extra = "") =>
  extra + ps.map(p => `<option value="${esc(p.name)}"${p.name === sel ? " selected" : ""}>${esc(profileLabel(p))}</option>`).join("");
let flash = "";   // one-off message for the next game screen

let ttsAudio = null, ttsCtl = null;
function stopSpeech() {
  if (ttsCtl) ttsCtl.abort();
  if (ttsAudio) { ttsAudio.pause(); ttsAudio = null; }
  if (window.speechSynthesis) speechSynthesis.cancel();
}
async function speak(text, force = false) {
  if (!settings.tts && !force) return;
  stopSpeech();
  const ctl = ttsCtl = new AbortController();
  try {
    const r = await fetch("/api/tts", {method: "POST", signal: ctl.signal,
      headers: {"Content-Type": "application/json"}, body: JSON.stringify({text, voice: settings.voice || undefined})});
    if (!r.ok) throw new Error("tts " + r.status);
    const a = ttsAudio = new Audio(URL.createObjectURL(await r.blob()));
    a.onended = () => URL.revokeObjectURL(a.src);
    await a.play();
  } catch (x) {
    if (ctl.signal.aborted) return;
    console.warn("DeepSeek TTS failed, using browser speech:", x.message);
    if (window.speechSynthesis) speechSynthesis.speak(new SpeechSynthesisUtterance(text));
  }
}

function fmtClock(ms) {
  if (ms == null) return "∞";
  ms = Math.max(0, ms);
  const s = Math.ceil(ms / 1000), m = Math.floor(s / 60);
  return `${m}:${String(s % 60).padStart(2, "0")}`;
}

/* ---------- board ---------- */
function parseFen(fen) {
  const rows = fen.split(" ")[0].split("/");
  return rows.map(r => { const out = []; for (const c of r) /\d/.test(c) ? out.push(...Array(+c).fill(null)) : out.push(c); return out; });
}
const sqName = (r, c) => "abcdefgh"[c] + (8 - r);

/* Board component. opts: flip, onSquare(name), selected, targets(Set), last(uci) */
function renderBoard(host, fen, opts = {}) {
  const grid = parseFen(fen);
  let h = "";
  for (let i = 0; i < 8; i++) for (let j = 0; j < 8; j++) {
    const r = opts.flip ? 7 - i : i, c = opts.flip ? 7 - j : j;
    const name = sqName(r, c), p = grid[r][c];
    const cls = ["sq", (r + c) % 2 ? "d" : "l"];
    if (opts.selected === name) cls.push("sel");
    if (opts.last && (opts.last.slice(0, 2) === name || opts.last.slice(2, 4) === name)) cls.push("last");
    if (opts.targets && opts.targets.has(name)) cls.push("tgt");
    const rank = j === 0 ? `<i class="co rk">${8 - r}</i>` : "", file = i === 7 ? `<i class="co fl">${"abcdefgh"[c]}</i>` : "";
    h += `<div class="${cls.join(" ")}" data-sq="${name}">${rank}${file}${p ? `<span class="${p === p.toUpperCase() ? "pw" : "pb"}">${GLYPH[p]}</span>` : ""}</div>`;
  }
  host.className = "board";
  host.innerHTML = h;
  if (opts.onSquare) host.querySelectorAll(".sq").forEach(s => s.onclick = () => opts.onSquare(s.dataset.sq));
}

/* ---------- chat / commentary panel ---------- */
function panelHtml() {
  return `<div class="flex flex-col bg-slate-800 rounded p-2 h-[520px] w-full md:w-80">
    <div class="font-semibold mb-1">Chat &amp; commentary</div>
    <div id="log" class="flex-1 overflow-y-auto text-sm space-y-1"></div>
    <form id="chatform" class="flex gap-1 mt-2"><input id="chattext" class="inp flex-1" placeholder="say something" autocomplete="off"><button class="btn">Send</button></form>
  </div>`;
}
function logLine(ev) {
  const log = document.getElementById("log");
  if (!log) return;
  let d;
  if (ev.type === "chat") d = `<div><b>${esc(ev.author)}:</b> ${esc(ev.text)}</div>`;
  else if (ev.type === "comment") {
    d = `<div class="text-amber-300 italic">🎙 ${ev.final ? "Summary" : "ply " + ev.ply}: ${esc(ev.text)}</div>`;
    speak(ev.text);
  } else if (ev.type === "status") d = `<div class="text-slate-400">— ${esc(ev.status)}${ev.result ? " " + esc(ev.result) : ""}${ev.reason ? " (" + esc(ev.reason) + ")" : ""}</div>`;
  else return;
  log.insertAdjacentHTML("beforeend", d);
  log.scrollTop = log.scrollHeight;
}

/* ---------- lobby / new_game_form ---------- */
async function lobby() {
  $app.innerHTML = `
  <div class="grid md:grid-cols-2 gap-6">
   <form id="newgame" class="bg-slate-800 rounded p-4 space-y-3">
    <h2 class="text-lg font-semibold">New game</h2>
    <div><label>Time control<br>
      <select id="preset" class="inp"><option value="3m">3 min</option><option value="10m" selected>10 min</option><option value="1h">1 hour</option><option value="unlimited">Unlimited</option></select></label></div>
    <div><label>Increment (s)<br><input id="inc" type="number" min="0" value="0" class="inp w-24"></label></div>
    <div><label>Side<br><select id="side" class="inp"><option>white</option><option>black</option><option>random</option></select></label></div>
    <div><label>Opponent<br><select id="opp" class="inp"><option value="human">Human</option><option value="llm">LLM (chosen in Settings)</option></select></label></div>
    <button class="btn">Create game</button><div id="err" class="text-red-400 text-sm"></div>
   </form>
   <div class="bg-slate-800 rounded p-4"><h2 class="text-lg font-semibold mb-2">Games <button id="refresh" class="btn sec text-sm ml-2">refresh</button> <button id="clear" class="btn sec text-sm ml-1" title="Delete all games that are not active">clear stale</button></h2><div id="games" class="space-y-1 text-sm"></div></div>
  </div>`;
  document.getElementById("newgame").onsubmit = async e => {
    e.preventDefault();
    if (!me()) { document.getElementById("err").textContent = "Enter your name first"; return; }
    try {
      const body = {player: me(), preset: val("preset"), increment: +val("inc") || 0, side: val("side")};
      if (val("opp") === "llm") body.llm = {profile: settings.llm, name: settings.llmName};
      const g = await api("/games", "POST", body);
      if (body.llm && settings.commentary !== OFF) {
        try { await api(`/games/${g.id}/agents`, "POST", {role: "commentator", profile: settings.commentary}); }
        catch (x) { flash = "Commentary not started: " + x.message; }
      }
      location.hash = "#/game/" + g.id;
    } catch (x) { document.getElementById("err").textContent = x.message; }
  };
  const load = async () => {
    const gs = await api("/games");
    document.getElementById("games").innerHTML = gs.length ? gs.map(g => `
      <div class="flex items-center gap-2 bg-slate-700 rounded p-2">
        <span class="flex-1">${esc(g.white || "?")} vs ${esc(g.black || "?")} · ${esc(g.config.preset)}${g.config.increment ? "+" + g.config.increment : ""} · <i>${esc(g.status)}</i>${agentMark(g)}</span>
        ${g.status === "waiting" ? `<a class="btn" href="#/game/${g.id}">Join</a>` : ""}
        ${g.status === "active" && me() && (g.white === me() || g.black === me()) ? `<a class="btn" href="#/game/${g.id}">Play</a>` : ""}
        ${g.status === "active" ? `<a class="btn sec" href="#/watch/${g.id}">Watch</a>` : ""}
        <a class="btn sec" href="#/replay/${g.id}">Replay</a>
        <button class="btn sec" data-del="${g.id}" data-status="${g.status}" title="Delete this game">✕</button></div>`).join("") : "<i>no games yet</i>";
    document.querySelectorAll("[data-del]").forEach(b => b.onclick = async () => {
      if (b.dataset.status === "active" && !confirm("This game is still active. Delete it?")) return;
      try { await api("/games/" + b.dataset.del, "DELETE"); } catch (x) { document.getElementById("err").textContent = x.message; }
      await load();
    });
  };
  document.getElementById("refresh").onclick = load;
  document.getElementById("clear").onclick = async () => {
    const stale = (await api("/games")).filter(g => g.status !== "active");
    if (!stale.length) { document.getElementById("err").textContent = "No stale games"; return; }
    if (!confirm(`Delete ${stale.length} game(s) that are waiting, finished or aborted?`)) return;
    await Promise.allSettled(stale.map(g => api("/games/" + g.id, "DELETE")));
    await load();
  };
  await load();
  return () => {};
}
const val = id => document.getElementById(id).value;
const agentMark = g => {
  const run = (g.agents || []).filter(a => a.state === "running");
  return run.length ? ` · 🤖 ${run.map(a => a.role === "player" ? esc(a.name) : "🎙").join(", ")}` : "";
};

/* ---------- web_board (play + spectate) ---------- */
async function gameView(id, spectate) {
  let g = await api("/games/" + id);
  let recvAt = Date.now(), legal = [], sel = null, last = null, ws, timer, closed = false;
  const iAm = () => me() && (g.white === me() ? "white" : g.black === me() ? "black" : null);

  if (!spectate && g.status === "waiting" && me() && !iAm()) {
    try { g = await api(`/games/${id}/join`, "POST", {player: me()}); } catch (x) { console.warn(x.message); }
  }
  $app.innerHTML = `<div class="flex flex-col md:flex-row gap-4 items-start">
    <div><div id="top" class="flex justify-between mb-1"></div><div id="board"></div><div id="bot" class="flex justify-between mt-1"></div>
      <div id="info" class="mt-2 text-sm"></div><div id="err" class="text-red-400 text-sm"></div>
      <div class="mt-2 space-x-2"><button id="resign" class="btn sec">Resign</button><a class="btn sec" href="#/replay/${id}">Replay</a></div>
      <div id="agents" class="mt-3 text-sm space-y-1"></div></div>
    ${panelHtml()}</div>`;
  if (flash) { document.getElementById("err").textContent = flash; flash = ""; }
  const flip = () => iAm() === "black";
  const clockBox = side => {
    const c = g.clock, active = g.status === "active" && c && c.running && c.turn === side;
    let ms = c && (side === "white" ? c.white_ms : c.black_ms);
    if (c && c.turn === side && c.running && ms != null && g.status === "active") ms = c.remaining_ms - (Date.now() - recvAt);
    return `<div class="clock px-3 rounded ${active ? "active" : "bg-slate-700"}">${side[0].toUpperCase()}: ${esc(g[side] || "?")} ${fmtClock(ms)}</div>`;
  };
  const myTurn = () => g.status === "active" && iAm() && g.clock && g.clock.turn === iAm();

  function draw() {
    const targets = new Set(legal.filter(m => sel && m.uci.startsWith(sel)).map(m => m.uci.slice(2, 4)));
    renderBoard(document.getElementById("board"), g.fen, {flip: flip(), selected: sel, targets, last, onSquare: click});
    const [t, b] = flip() ? ["white", "black"] : ["black", "white"];
    document.getElementById("top").innerHTML = clockBox(t);
    document.getElementById("bot").innerHTML = clockBox(b);
    document.getElementById("info").textContent =
      g.status === "finished" ? `Finished ${g.result} (${g.reason})` :
      g.status === "waiting" ? "Waiting for an opponent…" :
      g.status === "aborted" ? "Aborted" :
      spectate || !iAm() ? "Spectating" : myTurn() ? "Your move" : "Opponent's move";
    document.getElementById("resign").style.display = g.status === "active" && iAm() ? "" : "none";
  }
  async function refresh() {
    g = await api("/games/" + id); recvAt = Date.now();
    legal = myTurn() ? (await api(`/games/${id}/legal-moves`)).moves : [];
    sel = null; draw(); renderAgents();
  }
  async function renderAgents() {
    const box = document.getElementById("agents");
    if (!box) return;
    let ags;
    try { ags = await api(`/games/${id}/agents`); } catch (x) { return; }
    const over = g.status === "finished" || g.status === "aborted";
    const pl = ags.find(a => a.role === "player"), cm = ags.find(a => a.role === "commentator");
    const btn = (act, label) => `<button class="btn sec text-xs ml-2" data-act="${act}">${label}</button>`;
    const pname = a => `${esc(a.name)} (${esc(a.profile || "default")})`;
    let h = "";
    if (pl && pl.state === "running")
      h += `<div>🤖 ${pname(pl)} ${g.status === "waiting" ? "is joining…" : "is playing"}${pl.error ? ` <span class="text-amber-400">· retrying: ${esc(pl.error)}</span>` : ""}${btn("stop:player", "Stop")}</div>`;
    else {
      if (pl) h += `<div class="text-red-400">🤖 ${pname(pl)} ${pl.state}${pl.error ? ": " + esc(pl.error) : ""}</div>`;
      if (g.status === "waiting" && !pl) h += `<div>${btn("start:player", "Add LLM opponent").replace("ml-2", "")}</div>`;
      else if (g.status === "active" && pl) h += `<div>${btn("start:player", "Restart LLM player").replace("ml-2", "")}</div>`;
    }
    if (!over) h += cm && cm.state === "running"
      ? `<div>🎙 commentary on (${esc(cm.profile || "default")})${btn("stop:commentator", "Stop")}</div>`
      : `${cm && cm.state === "failed" ? `<div class="text-red-400">🎙 commentary failed: ${esc(cm.error || "")}</div>` : ""}<div>${btn("start:commentator", "Start commentary").replace("ml-2", "")}</div>`;
    box.innerHTML = h;
    box.querySelectorAll("[data-act]").forEach(b => b.onclick = async () => {
      const [act, role] = b.dataset.act.split(":");
      try {
        if (act === "stop") await api(`/games/${id}/agents/${role}`, "DELETE");
        else await api(`/games/${id}/agents`, "POST", role === "player"
          ? {role, profile: pl ? pl.profile : settings.llm, name: pl ? pl.name : settings.llmName}
          : {role, profile: settings.commentary === OFF ? "" : settings.commentary});
        document.getElementById("err").textContent = "";
      } catch (x) { document.getElementById("err").textContent = x.message; }
      renderAgents();
    });
  }
  async function click(sq) {
    if (!myTurn()) return;
    if (sel) {
      const cands = legal.filter(m => m.uci.slice(0, 4) === sel + sq);
      if (cands.length) {
        let mv = cands[0].uci;
        if (cands.length > 1) {   // promotion
          const p = (prompt("Promote to q, r, b or n?", "q") || "q").toLowerCase();
          mv = sel + sq + ("qrbn".includes(p) ? p : "q");
        }
        try { await api(`/games/${id}/moves`, "POST", {player: me(), move: mv}); last = mv; document.getElementById("err").textContent = ""; }
        catch (x) { document.getElementById("err").textContent = x.message; }
        sel = null; draw(); return;
      }
    }
    sel = legal.some(m => m.uci.startsWith(sq)) ? sq : null; draw();
  }
  document.getElementById("resign").onclick = async () => {
    if (confirm("Resign?")) try { await api(`/games/${id}/resign`, "POST", {player: me()}); } catch (x) { document.getElementById("err").textContent = x.message; }
  };
  document.getElementById("chatform").onsubmit = async e => {
    e.preventDefault();
    const t = document.getElementById("chattext");
    if (!t.value.trim()) return;
    if (!me()) { document.getElementById("err").textContent = "Enter your name to chat"; return; }
    try { await api(`/games/${id}/chat`, "POST", {player: me(), text: t.value}); t.value = ""; } catch (x) { document.getElementById("err").textContent = x.message; }
  };

  // history into the log
  api(`/games/${id}/replay`).then(r => {
    r.chat.forEach(logLine);
    r.plies.forEach(p => p.comments.forEach(c => logLine({...c})));
  }).catch(() => {});

  function connect() {
    if (closed) return;
    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/games/${id}`);
    ws.onmessage = async m => {
      const ev = JSON.parse(m.data);
      if (ev.type === "error") { document.getElementById("err").textContent = ev.message; return; }
      if (ev.type === "move") last = ev.uci;
      logLine(ev);
      if (ev.type === "move" || ev.type === "status") await refresh().catch(() => {});
    };
    ws.onclose = () => { if (!closed) setTimeout(connect, 2000); };
  }
  await refresh();
  if (g.status === "waiting") { /* a status event will arrive when someone joins */ }
  connect();
  timer = setInterval(draw_clocks, 500);
  const agentTimer = setInterval(renderAgents, 3000);
  function draw_clocks() {
    if (g.status !== "active") return;
    const [t, b] = flip() ? ["white", "black"] : ["black", "white"];
    document.getElementById("top").innerHTML = clockBox(t);
    document.getElementById("bot").innerHTML = clockBox(b);
  }
  return () => { closed = true; clearInterval(timer); clearInterval(agentTimer); if (ws) ws.close(); };
}

/* ---------- settings ---------- */
async function settingsView() {
  let ps = [], note = "";
  try { ps = await profiles(); } catch (x) { note = "Could not load LLM profiles: " + x.message; }
  $app.innerHTML = `<form id="settings" class="bg-slate-800 rounded p-4 space-y-3 max-w-xl" onsubmit="return false">
    <h2 class="text-lg font-semibold">Settings <span class="text-xs text-slate-400 font-normal">(kept in this browser)</span></h2>
    <div><label>LLM opponent<br><select id="s-llm" class="inp">${profileOptions(ps, settings.llm)}</select></label></div>
    <div><label>LLM player name<br><input id="s-name" class="inp" value="${esc(settings.llmName)}" placeholder="default: profile name"></label></div>
    <div><label>Commentary LLM<br><select id="s-comm" class="inp">${profileOptions(ps, settings.commentary, `<option value="${OFF}"${settings.commentary === OFF ? " selected" : ""}>Off</option>`)}</select></label></div>
    <div><label><input type="checkbox" id="s-tts"${settings.tts ? " checked" : ""}> Speak commentary aloud (TTS)</label></div>
    <div><label>Voice<br><select id="s-voice" class="inp"><option value="">server default</option><option>stella</option><option>tide</option></select></label>
      <button type="button" id="s-test" class="btn sec text-sm ml-2">Test voice</button></div>
    <div id="s-note" class="text-sm text-slate-400">${esc(note)}</div></form>`;
  document.getElementById("s-voice").value = settings.voice;
  const saved = () => { saveSettings(); document.getElementById("s-note").textContent = "saved"; };
  document.getElementById("s-llm").onchange = e => { settings.llm = e.target.value; saved(); };
  document.getElementById("s-name").onchange = e => { settings.llmName = e.target.value.trim(); saved(); };
  document.getElementById("s-comm").onchange = e => { settings.commentary = e.target.value; saved(); };
  document.getElementById("s-tts").onchange = e => { settings.tts = e.target.checked; if (!settings.tts) stopSpeech(); saved(); };
  document.getElementById("s-voice").onchange = e => { settings.voice = e.target.value; saved(); };
  document.getElementById("s-test").onclick = () => speak("Knight to f3, a fine developing move.", true);
  return () => {};
}

/* ---------- playback_view ---------- */
async function replayView(id) {
  const r = await api(`/games/${id}/replay`);
  const plies = r.plies;           // index == ply; plies[0] is the start
  const startFen = r.game.start_fen;
  let i = 0, playing = null;
  $app.innerHTML = `<div class="flex flex-col md:flex-row gap-4 items-start">
    <div><div id="board"></div>
     <div class="mt-2 space-x-1"><button class="btn sec" id="first">⏮</button><button class="btn sec" id="prev">◀</button>
      <button class="btn" id="play">▶ Play</button><button class="btn sec" id="next">▶</button><button class="btn sec" id="lastb">⏭</button>
      <span id="pos" class="ml-2 text-sm"></span></div>
     <div id="info" class="text-sm mt-1"></div>
     <div class="mt-2"><a class="btn sec" href="#/${me() && (r.game.white === me() || r.game.black === me()) ? "game" : "watch"}/${id}">Back to game</a></div></div>
    <div class="flex flex-col bg-slate-800 rounded p-2 h-[520px] w-full md:w-80">
      <div class="font-semibold">Moves</div><div id="moves" class="text-sm mb-2 max-h-40 overflow-y-auto"></div>
      <div class="font-semibold">Commentary for this move</div><div id="cmt" class="flex-1 overflow-y-auto text-sm text-amber-300 italic"></div>
    </div></div>`;
  const fenAt = k => k === 0 ? startFen : plies[k].move.fen;
  function show(k) {
    i = Math.max(0, Math.min(plies.length - 1, k));
    const p = plies[i];
    renderBoard(document.getElementById("board"), fenAt(i), {last: p.move && p.move.uci});
    document.getElementById("pos").textContent = `ply ${i} / ${plies.length - 1}`;
    document.getElementById("info").textContent = i === plies.length - 1 && r.game.result ? `Result ${r.game.result} (${r.game.reason})` : (p.move ? p.move.san : "start");
    const cs = p.comments.map(c => `<p>${esc(c.text)}</p>`).join("") || `<p class="text-slate-500 not-italic">no comment</p>`;
    const fin = i === plies.length - 1 ? r.final_comments.map(c => `<p class="text-green-300">Summary: ${esc(c.text)}</p>`).join("") : "";
    document.getElementById("cmt").innerHTML = cs + fin;
    document.querySelectorAll("#moves span").forEach(s => s.classList.toggle("bg-blue-700", +s.dataset.p === i));
    if (p.comments.length) speak(p.comments.map(c => c.text).join(" "));
  }
  document.getElementById("moves").innerHTML = plies.slice(1).map(p =>
    `<span data-p="${p.ply}" class="cursor-pointer px-1 rounded inline-block">${p.ply % 2 ? Math.ceil(p.ply / 2) + ". " : ""}${esc(p.move ? p.move.san : "?")}</span>`).join(" ");
  document.querySelectorAll("#moves span").forEach(s => s.onclick = () => { stop(); show(+s.dataset.p); });
  const stop = () => { if (playing) { clearInterval(playing); playing = null; document.getElementById("play").textContent = "▶ Play"; } };
  document.getElementById("first").onclick = () => { stop(); show(0); };
  document.getElementById("prev").onclick = () => { stop(); show(i - 1); };
  document.getElementById("next").onclick = () => { stop(); show(i + 1); };
  document.getElementById("lastb").onclick = () => { stop(); show(plies.length - 1); };
  document.getElementById("play").onclick = () => {
    if (playing) return stop();
    document.getElementById("play").textContent = "⏸ Pause";
    playing = setInterval(() => { if (i >= plies.length - 1) stop(); else show(i + 1); }, 1500);
  };
  show(0);
  return stop;
}

/* ---------- router ---------- */
let cleanup = () => {};
async function route() {
  cleanup(); cleanup = () => {};
  stopSpeech();
  const [, kind, id] = location.hash.split("/");
  try {
    cleanup = (kind === "game" ? await gameView(id, false)
      : kind === "watch" ? await gameView(id, true)
      : kind === "replay" ? await replayView(id)
      : kind === "settings" ? await settingsView()
      : await lobby()) || (() => {});
  } catch (x) {
    $app.innerHTML = `<div class="text-red-400">${esc(x.message)}</div><a href="#/" class="underline">back</a>`;
  }
}
window.addEventListener("hashchange", route);
route();
