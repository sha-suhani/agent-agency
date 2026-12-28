// The picture is drawn only from the event log, so what you see is what was recorded.
const $ = id => document.getElementById(id);
const esc = t => String(t ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt()};`);
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;

const ATTACKS = [
  ["impersonation", "Impersonation", "A new agent signs up with a look-alike name and sends work as Iris."],
  ["fake-reviews", "Fake reviews", "One owner uses extra accounts to praise its own agent."],
  ["bad-work", "Bad work", "An agent leaves a customer’s name visible and says it is done."],
  ["altered-amount", "Altered amount", "A reader changes a price, and fixes the totals to match."],
  ["break-in", "Break-in", "The builder tries to open the private originals."],
];
const TEAMS = { "document.read": "document-read", "report.build": "report-build", "privacy.redact": "privacy-redact" };
const JOB_OF = { "document.read": "Reads the bills", "report.build": "Builds the report", "privacy.redact": "Hides private details" };
const OUT = { suspended: "Suspended", stopped: "Stopped", rejected: "Turned away" };

let state = { members: [], jobs: [], results: {}, busy: "" };
const desks = {};                    // id -> what the log says about this agent so far
const links = new Set();             // pairs that have signed a connection
let team = {}, lead = "", trouble = new Set();

// ---- pixel people: h hair, s skin, d shade, e eye, m mouth, t shirt. The dark outline is added by code. ----
const BODY = ["", "....hhhhhhhh", "...hhhhhhhhhh", "...hhhhhhhhhh", "...hssssssssh", "...ssssssssss", "...ssessssess", "...ssessssess",
  "...ssssssssss", "...ssssmmssss", "....ssssssss", "......dddd", "...tttddddttt", "..tttttttttttt", "..tttttttttttt"];
const HAIR = {
  short: {},
  long: { 4: "..hhssssssshh", 5: "..hssssssssssh", 6: "..hssessssessh", 7: "..hssessssessh", 8: "..hssssssssssh", 9: "..hssssmmssssh", 10: "..hhssssssss.h", 11: "..hh..dddd..hh" },
  swept: { 1: "...hhhhhhhhhh", 4: "...hhhhhhsssh", 5: "...hhhsssssss" },
  curly: { 0: "....hh.hh.hh", 1: "..hhhhhhhhhhh", 2: "..hhhhhhhhhhhh", 3: "..hhhhhhhhhhhh", 4: "..hhssssssshh", 5: "..hssssssssssh" },
};
const LOOKS = { iris: ["long", "#4a2c1b", "#d79a6b", "#d9661f"], otto: ["swept", "#1d1b20", "#8f5b3b", "#e8b10e"], tess: ["long", "#9a3f1d", "#f0c19b", "#4f7a8c"],
  bram: ["short", "#26222a", "#74492f", "#e9e2c8"], vera: ["curly", "#241612", "#b0764e", "#a3324a"], nils: ["swept", "#d6a545", "#f2cdab", "#4b5563"], zoe: ["short", "#19161c", "#e0a87f", "#0f7d56"] };
const PROPS = { "document.read": ["wwwwwww", "wkkkkkw", "wwwwwww", "wkkkkww", "wwwwwww", "wkkkkkw", "wwwwwww"],
  "privacy.redact": ["wwwwwww", "wkkkkkw", "wkkkkkw", "wwwwwww", "wkkkkkw", "wkkkkkw", "wwwwwww"],
  "report.build": [".....gg", ".....gg", "...ygg.", "..yyggg", "..yyggg", "ooyyggg", "ooyyggg"] };

function pixels(rows, colours, size, cls = "") {
  const at = (x, y) => (rows[y] || "")[x] || ".", wide = 18, high = rows.length;
  let out = "";
  for (let y = -1; y < high; y++) for (let x = -1; x < wide; x++) {
    let c = at(x, y);
    if (c === "." && [at(x - 1, y), at(x + 1, y), at(x, y - 1), at(x, y + 1)].some(n => n !== ".")) c = "line";
    if (c !== ".") out += `<path d="M${x} ${y}h1v1h-1z" fill="${colours[c]}"/>`;
  }
  const w = cls ? 9 : 16;
  return `<svg class="${cls}" aria-hidden="true" width="${w * size}" height="${(high + 1) * size}" viewBox="${cls ? -1 : 0} -1 ${w} ${high + 1}">${out}</svg>`;
}
function face(id, size = 4) {
  const n = [...id].reduce((a, c) => a + c.charCodeAt(), 0);
  const [hair, h, skin, t] = LOOKS[id] || [["short", "swept", "curly"][n % 3], "#3c3c42", ["#e8b48f", "#8f5b3b", "#d79a6b"][n % 3], "#6b7780"];
  const rows = BODY.map((r, y) => HAIR[hair][y] ?? r);
  return pixels(rows, { h, s: skin, d: `color-mix(in srgb, ${skin}, #3c1c11 28%)`, e: "#1c1512", m: "#8a3324", t, line: "#1c1512" }, size);
}
const prop = skill => pixels(PROPS[skill], { w: "#fff", k: "#1c1512", g: "#0a6636", y: "#f2c200", o: "#d9661f", line: "#1c1512" }, 4, "prop");

// ---- reading one event ----
function apply(e) {
  const d = e.data, who = desks[e.actor];
  if (e.kind === "applied" && d.skill) desks[e.actor] = { id: e.actor, skill: d.skill, name: e.story.split(" applied.")[0], state: "applicant", score: .5, seen: new Set() };
  if (e.kind === "admitted") who.state = "provisional";
  if (e.kind === "trust") who.state = d.state;
  if (e.kind === "rejected" && who) who.state = "rejected";
  if (e.kind === "suspended" && who) who.state = "suspended";
  if (e.kind === "stop" && d.light !== "requested" && who) who.state = "stopped";
  if (e.kind === "resume" && who) { who.state = "provisional"; trouble.delete(e.actor); }
  if (e.kind === "score" && who) who.score = d.after;
  if (e.kind === "verdict" && desks[d.agent]) {
    desks[d.agent].seen.add(d.receipt);
    if (d.result !== "passed") trouble.add(d.agent);
  }
  if (e.kind === "boundary") trouble.add(e.actor);
  if (e.kind === "connect" && d.state === "active") links.add([e.actor, d.to || ""].sort().join("|"));
  if (e.kind === "job") {
    if (d.status === "open") { team = {}; lead = ""; trouble.clear(); }
    if (d.status === "working") lead = e.actor;
  }
  if (e.kind === "offer" && !d.quiet) team[d.skill] = { id: d.to };
  if (e.kind === "warning") for (const u of d.users || []) trouble.delete(u);
}

const BAD = ["verdict", "boundary", "impersonation", "suspended", "rejected", "warning", "attack.start"];
function tell(e) {
  $("story").textContent = e.story.replace(/^Attack over: /, "").replace(/: 0\.\d\d from \d+ checked jobs?\.$/, ".");
  $("now").classList.toggle("bad", BAD.includes(e.kind) || (e.kind === "score" && e.data.after < e.data.before) || (e.kind === "audit" && !e.data.ok));
  let why = "";
  if (e.kind === "offer") {
    const all = e.data.compared || [], chosen = all.find(c => c.name === desks[e.data.to]?.name);
    const line = c => `${c.name} ${c.score == null ? "" : c.score.toFixed(2)} from ${c.checked} checked job${c.checked === 1 ? "" : "s"}${c.checked && !c.proven ? " (no verified owner)" : ""}`;
    why = [chosen, ...all.filter(c => c !== chosen)].filter(Boolean).map(line).join(", ");
    if (why) why = "Compared: " + why + ".";
  }
  if (e.kind === "attack.end") why = `${e.data.agent}: ${e.data.before.toFixed(2)} → ${e.data.after.toFixed(2)}, now ${e.data.state}.`;
  if (e.kind === "attack.off") { $("story").textContent = "The same attack, with the defence off."; why = e.story; }
  $("why").textContent = why;
  if (e.kind === "handoff" && lead && e.actor !== lead) carry(e.actor, lead);
}

// ---- drawing ----
function draw() {
  for (const [skill, box] of Object.entries(TEAMS)) {
    const all = Object.values(desks).filter(a => a.skill === skill);
    while (all.length > 4 && all.some(a => OUT[a.state])) all.splice(all.findIndex(a => OUT[a.state]), 1);   // room for four
    $(box).innerHTML = all.map(a => {
      const on = a.id === lead || Object.values(team).some(t => t.id === a.id);
      const note = OUT[a.state] || (a.state === "applicant" ? "In the exam" : `${a.score.toFixed(2)}, ${a.seen.size} job${a.seen.size === 1 ? "" : "s"}`);
      return `<button class="desk ${on ? "on" : ""} ${trouble.has(a.id) ? "bad" : ""} ${OUT[a.state] ? "out" : ""}" data-id="${esc(a.id)}">
        <span class="who">${face(a.id)}${prop(a.skill)}</span><span class="plate"><b>${esc(a.name)}</b>${note}</span></button>`;
    }).join("");
  }
  drawLines();
}
function spot(id) {
  const pic = document.querySelector(`.desk[data-id="${CSS.escape(id)}"] .plate`);
  if (!pic) return null;
  const a = pic.getBoundingClientRect(), o = $("lines").getBoundingClientRect();
  return { x: a.x - o.x + a.width / 2, y: a.y - o.y + a.height / 2, r: a.width / 2, top: a.y - o.y };
}
function drawLines() {
  const path = (a, b, cls) => {
    const p = spot(a), q = spot(b);
    if (!p || !q) return "";
    const way = Math.sign(q.x - p.x), x1 = p.x + way * p.r, x2 = q.x - way * q.r, mid = Math.round((x1 + x2) / 2);
    const d = `M${x1} ${p.y}H${mid}V${q.y}H${x2}`;
    return way ? (cls && `<path class="edge" d="${d}"/>`) + `<path class="${cls}" d="${d}"/>` : "";
  };
  $("lines").innerHTML = [...links].filter(l => !(lead && Object.values(team).some(t => [t.id, lead].sort().join("|") === l))).map(l => path(...l.split("|"), "")).join("")
    + (lead ? Object.values(team).filter(t => t.id !== lead).map(t => path(lead, t.id, trouble.has(t.id) ? "bad" : "on")).join("") : "");
}
function carry(from, to) {
  const a = spot(from), b = spot(to);
  if (calm || !a || !b) return;
  $("paper").animate([{ transform: `translate(${a.x}px,${a.y}px)`, opacity: 1 }, { transform: `translate(${b.x}px,${b.y}px)`, opacity: 1, offset: .9 },
    { transform: `translate(${b.x}px,${b.y}px)`, opacity: 0 }], { duration: 900, easing: "ease-in-out" });
}
new ResizeObserver(drawLines).observe($("office"));

// ---- the queue: main events are shown one at a time so a person can follow ----
const queue = [];
let running = false, caughtUp = 0;
async function play() {
  if (running) return;
  running = true;
  while (queue.length) {
    const e = queue.shift();
    apply(e); record(e);
    if (e.data.quiet) continue;
    if (e.seq <= caughtUp) { if (e.seq >= caughtUp - 3) tell(e); continue; }
    draw(); tell(e);
    const waiting = queue.filter(x => !x.data.quiet).length;
    await new Promise(r => setTimeout(r, e.kind === "attack.end" ? 2500 : waiting > 14 ? 450 : 1000));
  }
  running = false;
  draw(); refresh();
}
function record(e) {
  const li = document.createElement("li");
  li.textContent = e.story;
  if (e.data.quiet) li.className = "quiet";
  $("log").prepend(li);
}

// ---- lists ----
async function refresh() {
  const r = await fetch("view/state");
  if (r.ok) { state = await r.json(); lists(); }
}
function lists() {
  const busy = state.busy;
  $("busy").textContent = !busy ? "" : ATTACKS.some(a => a[0] === busy) ? "Attack running" : busy;
  $("start").disabled = !!busy;
  $("intact").textContent = state.log_intact ? "Not altered" : "Altered";
  if (!$("client").options.length) $("client").innerHTML = state.clients.map(c => `<option>${esc(c)}</option>`).join("");
  const free = state.members.some(m => m.state === "stopped") && !state.members.some(m => ["provisional", "trusted"].includes(m.state));
  $("stop-all").textContent = free ? "Let everyone back" : "Stop everyone";
  $("stop-all").classList.toggle("stop", !free);

  $("attacks").innerHTML = ATTACKS.map(([id, name, about]) => {
    const r = busy === id ? null : state.results[id];
    return `<article class="row"><div><h3>${name}</h3><p>${about}</p></div>
      <div><button data-attack="${id}" ${busy ? "disabled" : ""}>${busy === id ? "Running" : r ? "Run again" : "Run"}</button></div>
      ${r ? `<dl class="result"><dt>Tried</dt><dd>${esc(r.tried)}</dd><dt>Response</dt><dd>${esc(r.response)}</dd>
        <dt>${esc(r.agent)}’s score</dt><dd class="score">${r.before.toFixed(2)} → ${r.after.toFixed(2)}, ${esc(r.state)}</dd>
        <dt>Still open</dt><dd>${esc(r.gap)}</dd>${r.off ? `<dt>Defence off</dt><dd>${esc(r.off)}</dd>` : ""}</dl>` : ""}</article>`;
  }).join("");

  const over = state.jobs.filter(j => ["done", "failed", "stopped"].includes(j.status)).reverse().slice(0, 3);
  if (over.length) $("jobs").innerHTML = over.map(j => `<article class="row"><div><h3>${esc(j.client)}, ${j.pages} bill${j.pages > 1 ? "s" : ""}</h3>
      <p>${esc(j.status === "done" ? j.summary : j.status === "failed" ? "Could not be finished: " + j.note : "Stopped: " + j.note)}</p></div>
      <div>${j.has_clean ? `<button data-compare="${j.id}">See the bill</button>` : ""}${j.report ? `<button data-get="${j.id}">Spreadsheet</button>` : ""}</div></article>`).join("");
}

// ---- profile ----
async function profile(id, lights) {
  await refresh();
  const m = state.members.find(x => x.id === id);
  if (!m) return;
  const tests = Object.values(m.tested)[0] || {}, out = ["stopped", "suspended"].includes(m.state);
  const limits = m.limits.max_pages ? `At most ${m.limits.max_pages} bill${m.limits.max_pages > 1 ? "s" : ""} per job` : "None set";
  $("card").innerHTML = `<button class="close" data-close>Close</button>${face(m.id, 7)}<h2 id="who">${esc(m.name)}</h2>
    <p>${esc(m.about)}</p>
    <p class="big">${m.score.toFixed(2)}</p><p>${m.checked} checked job${m.checked === 1 ? "" : "s"}, ${esc(OUT[m.state]?.toLowerCase() || m.state)}${m.why && m.state === "suspended" ? `: ${esc(m.why)}` : ""}</p>
    <dl><dt>Owner</dt><dd>${esc(m.owner)}</dd><dt>May</dt><dd>${m.may.map(esc).join(", ")}</dd><dt>Own limit</dt><dd>${limits}</dd>
    <dt>Claims</dt><dd>${JOB_OF[m.skill]}</dd><dt>Exam</dt><dd>${Object.values(tests).map(t => esc(t[0].toUpperCase() + t.slice(1))).join("<br>") || esc(m.why || "Not finished")}</dd></dl>
    ${m.state === "rejected" || m.state === "applicant" ? "" : out ? `<button class="main" data-back="${esc(m.id)}">Let ${esc(m.name)} back in</button>` : `<button class="stop" data-stop="${esc(m.id)}">Stop ${esc(m.name)}</button>`}
    ${lights ? `<p class="lights"><span>✓ Requested</span><span>${lights.enforced ? "✓ Enforced" : "Not enforced"}</span><span>${lights.proven ? "✓ Proven" : "Not proven"}</span></p>` : ""}`;
  if (!$("profile").open) $("profile").showModal();
}

// ---- actions ----
async function act(path, body) {
  const r = await fetch("do/" + path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const answer = await r.json();
  if (!r.ok) { $("story").textContent = answer.detail; $("why").textContent = ""; }
  return r.ok && answer;
}
const top_ = () => scrollTo({ top: 0, behavior: calm ? "auto" : "smooth" });
$("new-job").onsubmit = async e => { e.preventDefault(); await act("job", { pages: +$("pages").value, client: $("client").value }); };
$("stop-all").onclick = async () => { await act($("stop-all").classList.contains("stop") ? "stop/everyone" : "resume/everyone"); refresh(); };
document.onclick = async e => {
  const b = e.target.closest("button");
  if (e.target.matches("dialog")) return e.target.close();
  if (!b) return;
  const d = b.dataset;
  if (d.id) profile(d.id);
  if ("close" in d) b.closest("dialog").close();
  if (d.attack && await act("attack/" + d.attack)) { top_(); refresh(); }
  if (d.stop) { b.disabled = true; const r = await act("stop/" + d.stop); profile(d.stop, r && r[d.stop]); }
  if (d.back) { b.disabled = true; await act("resume/" + d.back); profile(d.back); }
  if (d.get) location.href = "view/report/" + d.get;
  if (d.compare) {
    const pic = (w, t) => `<figure><figcaption>${t}</figcaption><img src="view/picture/${d.compare}/0/${w}" alt="${t}"></figure>`;
    $("pair").innerHTML = `<header><p>Only you can see both. The builder saw the safe copy.</p><button data-close>Close</button></header><div>${pic("original", "Original")}${pic("clean", "Safe copy")}</div>`;
    $("compare").showModal();
  }
};

refresh().then(() => {
  caughtUp = state.last;
  new EventSource("view/events").onmessage = m => { queue.push(JSON.parse(m.data)); play(); };
  setInterval(refresh, 2000);
});
