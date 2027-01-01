"use strict";
// Current in the copper: the "Current in copper" tab of Heat sources (which
// pads, how many amps, Check copper) and the current density and voltage views
// of Results. The pictures come from the server one copper layer at a time
// (kitherm/current/view.py) and are coloured here.
const CU = { tab: "parts", net: null, kind: "dc", mode: "pads", layer: null, state: null, T: null, pics: new Map(), labelPositions: new Map(), dir: new WeakMap(), shown: null };
const CU_IN = "#15803d", CU_OUT = "#2563eb";
const VIRIDIS = ["#440154", "#46327e", "#365c8d", "#277f8e", "#1fa187", "#4ac16d", "#a0da39", "#fde725"];
const CU_LUT = (() => {
  const c = VIRIDIS.map((h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))), lut = new Uint8Array(256 * 3);
  for (let k = 0; k < 256; k++) {
    const t = (k / 255) * (c.length - 1), i = Math.min(c.length - 2, Math.floor(t));
    for (let q = 0; q < 3; q++) lut[3 * k + q] = Math.round(c[i][q] + (c[i + 1][q] - c[i][q]) * (t - i));
  }
  return lut;
})();
const sig = (v, n = 3) => (v === null || v === undefined || !isFinite(v) ? "–" : String(+(+v).toPrecision(n)));
// 0.0137, "V" -> "13.7mV"
const siNum = (v, u) => { const a = Math.abs(v), [f, p] = a >= 1 || a === 0 ? [1, ""] : a >= 1e-3 ? [1e3, "m"] : [1e6, "µ"]; return sig(v * f) + p + u; };

// ------------------------------------------------------------------ the project's currents
const cuAll = () => (S.proj.currents = S.proj.currents || []);
const cuKind = (e) => e.kind || "dc";
const cuSets = (net) => cuAll().filter((e) => e.net === net);
const cuEntry = (net, kind) => cuSets(net).find((e) => cuKind(e) === kind);
const cuFirst = (net) => cuEntry(net, "dc") ? "dc" : cuKind(cuSets(net)[0] || {});
const cuState = (kind) => /^state:[0-9]+$/.test(kind);
const cuKindLabel = (kind) => cuState(kind) ? `State ${kind.slice(6)}` : kind === "ripple" ? "Ripple" : "DC";
const cuNets = () => [...new Set(cuAll().map((e) => e.net))];
const cuOn = (net) => cuAll().some((e) => e.net === net && e.enabled !== false);
const cuNum = (p) => (p.A === null || p.A === undefined || p.A === "" || isNaN(+p.A) ? null : +p.A);
// amps of each pad, "rest" worked out (as current/spec.py); null: not typed yet
function cuAmps(e) {
  const typed = e.pads.map(cuNum), sum = typed.reduce((a, v) => a + (v || 0), 0);
  return e.pads.map((p, i) => (p.A === "rest" ? (e.pads.some((q, k) => q.A !== "rest" && typed[k] === null) ? null : -sum) : typed[i]));
}
// the pads a name ("L4.2", or "Q2" for all of Q2's) stands for on a net
function cuPads(net, name) {
  let f = fpByRef(name), num = null;
  if (!f && name.includes(".")) { const i = name.lastIndexOf("."); num = name.slice(i + 1); f = fpByRef(name.slice(0, i)); }
  return f ? f.pads.filter((p) => p.net === net && (num === null || p.num === num)) : [];
}
const cuRef = (name) => (fpByRef(name) ? name : name.slice(0, name.lastIndexOf(".")));
const cuNums = (net, ref) => [...new Set((fpByRef(ref) || { pads: [] }).pads.filter((p) => p.net === net).map((p) => p.num))];
function cuAddPad(net, ref) {
  const kind = cuEntry(net, CU.kind) ? CU.kind : cuFirst(net);
  let e = cuEntry(net, kind);
  if (!e) { e = { net, kind, pads: [] }; cuAll().push(e); }
  const on = e.pads.findIndex((p) => cuRef(p.pad) === ref);
  if (on >= 0) {
    e.pads.splice(on, 1);
    if (!e.pads.length && !cuState(kind)) cuAll().splice(cuAll().indexOf(e), 1);
  }
  else {
    const nums = cuNums(net, ref);
    e.pads.push({ pad: nums.length > 1 ? ref : `${ref}.${nums[0]}`, A: e.pads.length && !e.pads.some((p) => p.A === "rest") ? "rest" : null });
  }
}
function cuChanged() { changed(); cuRender(); cuFetchSoon(); }

// ------------------------------------------------------------------ the tab
let cuTimer = null;
function cuFetchSoon() { clearTimeout(cuTimer); cuTimer = setTimeout(cuFetch, 300); }
async function cuFetch() {
  if (!S.proj) return;
  const path = S.path;
  let r;
  try { r = await api("current", { project: S.proj, project_path: S.path }); } catch (e) { return; }
  if (S.path !== path) return;
  CU.state = r;
  if (CU.T === null && r.check) CU.T = r.check.T_C;
  if (S.step === 2) cuRender();
}
function cuTotal() {
  const c = CU.state && CU.state.check;
  return !cuAll().length ? "" : c && c.fresh ? ` · ${fmt(c.loss_W, 3)} W` : ` · ${cuNets().length} net${cuNets().length > 1 ? "s" : ""}`;
}
// Heat sources, after renderStep2 has drawn the parts
function renderCurrents() {
  if (CU.path !== S.path) { Object.assign(CU, { path: S.path, tab: "parts", net: null, checkNet: null, kind: "dc", mode: "pads", layer: null, state: null, T: null }); CU.pics.clear(); CU.labelPositions.clear(); cuFetch(); }
  cuRender();
}
function cuRender() {
  const on = CU.tab === "cu";
  $$("#srcSeg button").forEach((b) => b.classList.toggle("on", b.dataset.tab === CU.tab));
  $("#cuTotal").textContent = cuTotal();
  for (const [id, show] of [["#srcParts", !on], ["#cuBox", on], ["#hint2parts", !on], ["#hint2cu", on], ["#v2Seg", !on], ["#v2pick", !on], ["#cuBar", on], ["#hintPick", !on], ["#cuHint", on]]) $(id).classList.toggle("hidden", !show);
  $("#v2_2d").classList.toggle("hidden", !on && S.view2 === "3d"); $("#v2_3d").classList.toggle("hidden", on || S.view2 !== "3d");
  $("#cuLegend").classList.toggle("hidden", !on || CU.mode === "pads");
  if (!on) return;
  cuCards(); cuBoard();
}
const cuSetTab = (t) => { CU.tab = t; renderStep2(); if (t === "cu") cuFetch(); };

function cuSet(e, unit, result) {
  const amps = cuAmps(e), kind = cuKind(e), label = cuKindLabel(kind), state = cuState(kind);
  const rows = e.pads.map((p, i) => {
    const a = amps[i], out = a === null || a === 0 ? CU.dir.get(p) === "out" : a < 0, ref = cuRef(p.pad), nums = cuNums(e.net, ref);
    const who = nums.length > 1 ? `<select data-pad="${i}" title="all of ${esc(ref)}'s pads on ${esc(e.net)}, or one of them"><option value="${esc(ref)}">${esc(ref)} (all ${nums.length})</option>` +
      nums.map((n) => `<option ${p.pad === `${ref}.${n}` ? "selected" : ""}>${esc(ref)}.${esc(n)}</option>`).join("") + "</select>" : `<b>${esc(p.pad)}</b>`;
    const rest = p.A === "rest";
    return `<div class="r"><i class="cudot" style="background:${out && !(rest && a === null) ? CU_OUT : rest && a === null ? "var(--muted)" : CU_IN}"></i>${who}
      ${rest ? `<span class="rest">${a === null ? "the rest" : `<b>${sig(Math.abs(a), 4)}</b>`}</span>` : `<input type="number" min="0" step="any" data-a="${i}" value="${a === null ? "" : Math.abs(a)}" placeholder="amps" aria-label="amps at ${esc(p.pad)}">`}
      <span>${unit}</span><select data-dir="${i}" aria-label="direction at ${esc(p.pad)}">
        <option value="in" ${!rest && !out ? "selected" : ""}>into the copper</option><option value="out" ${!rest && out ? "selected" : ""}>out of the copper</option>
        <option value="rest" ${rest ? "selected" : ""}>${rest && a !== null ? `the rest: ${a < 0 ? "out" : "in"}` : "takes the rest"}</option></select>
      <button class="x" data-rm="${i}" title="Remove this pad">×</button></div>`;
  }).join("") || `<p class="hint">Click a pad of ${esc(e.net)} on the board.</p>`;
  const multiple = cuSets(e.net).length > 1;
  return `<div class="cuset${CU.kind === kind && multiple ? " act" : ""}" data-kind="${esc(kind)}"><div class="row tight">
    <div class="grow">${multiple ? `<button class="linkbtn" data-select aria-pressed="${CU.kind === kind}" title="Select for board pad editing">${label}</button>` : `<span class="vcap">${label}</span>`}${kind === "ripple" ? " (A RMS)" : ""}</div>
    ${state ? `<label class="row tight">Time share <input class="cu-duty" data-duty type="number" min="0" max="100" step="any" value="${esc(e.duty_percent ?? "")}" aria-label="${label} time share in percent">%</label>` : ""}
    ${state || multiple ? `<button class="linkbtn" data-rmset aria-label="Remove ${label}">Remove</button>` : ""}</div>${rows}
    ${state && result ? `<p class="hint">${siNum(result.drop_V, "V")} resistive drop while active &middot; ${siNum(result.loss_W, "W")} cycle-average loss</p>` : ""}</div>`;
}

function cuCards() {
  const nets = cuNets(), st = CU.state || {}, chk = st.check, list = $("#cuList");
  if (CU.net && !nets.includes(CU.net)) CU.net = null;
  const left = [...(st.problems || [])], old = chk && !chk.fresh;
  const say = (p, both) => {                    // "Current in GND (DC): needs at least ..." -> "Needs at least ..."
    const [, kind, what] = p.match(/\((DC|ripple|State \d+|switching states)\): ([\s\S]*)/) || [null, "", p], t = what.replace(' or "rest"', "").replace('"rest"', "rest");
    return both && kind ? `${kind === "ripple" ? "Ripple" : kind}: ${t}` : t[0].toUpperCase() + t.slice(1);
  };
  list.innerHTML = nets.map((net) => {
    const open = CU.net === net, es = cuSets(net), states = es.filter((e) => cuState(cuKind(e))), on = cuOn(net), c = chk && chk.nets[net];
    if (open && !cuEntry(net, CU.kind)) CU.kind = cuFirst(net);
    const through = (e) => cuAmps(e).reduce((a, v) => a + Math.max(0, v || 0), 0);
    const what = states.length ? `${states.length} switching state${states.length === 1 ? "" : "s"}` :
      es.map((e) => `${through(e) ? sig(through(e)) + "A" : ""}${e.kind === "ripple" ? " ripple" : ""}${through(e) ? "" : " (no amps yet)"}`).join(" + ");
    const drop = c && Math.max(...Object.values(c.sets).map((s) => s.drop_V));
    const probs = left.filter((p) => p.startsWith(`Current in ${net} (`));
    probs.forEach((p) => left.splice(left.indexOf(p), 1));
    return `<div class="src cu${open ? " act" : ""}${on ? "" : " off"}" data-net="${esc(net)}"><div class="hd"><button class="tog" title="Show / hide the pads">${open ? "▾" : "▸"}</button><b class="name">${esc(net)}</b>
      <span class="val">${what}${c && on ? ` · <span class="${old ? "old" : ""}">drop ${siNum(drop, "V")}</span>` : ""}</span>
      ${c && on ? `<b class="loss${old ? " old" : ""}"${old ? ' title="before the last change"' : ""}>${siNum(c.loss_W, "W")}</b>` : ""}
      <input type="checkbox" data-on ${on ? "checked" : ""} title="Use this current" aria-label="use the current in ${esc(net)}"><button class="x" data-del title="Remove">×</button></div>
      ${open ? es.map((e) => cuSet(e, "A", on && !old && c?.sets[cuKind(e)])).join("") + `<div class="row tight" style="margin-top:.5rem">
        ${!states.length && es.length < 2 ? `<button data-add="${cuFirst(net) === "ripple" ? "dc" : "ripple"}">+ Add ${cuFirst(net) === "ripple" ? "DC" : "ripple"}</button>` : ""}
        <button data-add-state>+ Add switching state</button></div>
      ${states.length ? `<p class="hint">Unassigned time is idle.</p>` : ""}` : ""}
      ${probs.map((p) => `<p class="warn">${esc(say(p, es.length > 1))}</p>`).join("")}</div>`;
  }).join("") || `<p class="hint">No currents yet. Click a pad on the board, or add a net: amps go into its copper at one pad and out at another.</p>`;
  const has = {};
  for (const f of S.data.board.footprints) for (const p of f.pads) if (p.net) (has[p.net] = has[p.net] || new Set()).add(`${f.ref}.${p.num}`);
  $("#cuAdd").innerHTML = `<option value="">Add a net…</option>` + Object.keys(has).filter((n) => has[n].size > 1 && !nets.includes(n))
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true })).map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
  if (document.activeElement !== $("#cuT")) $("#cuT").value = CU.T === null ? 60 : CU.T;
  const busy = !!S.polling, bad = (st.problems || []).length > 0;
  $("#cuCheck").disabled = busy || bad || !cuAll().some((e) => e.enabled !== false);
  if (!CU.job) {
    $("#cuState").innerHTML = left.map((p) => `<span class="warnc">${esc(p)}</span><br>`).join("") + (!nets.length ? "" : CU.error ? `<span class="warnc">${esc(CU.error)}</span>` : bad ? "Fix the lines in orange, then check the copper."
      : !chk ? "Check copper works out the voltage drop, density and loss of these currents, without a thermal run."
      : old ? "The currents changed after the last check: check the copper again."
      : `Checked in ${fmt(chk.seconds, 0)}s: <b>${siNum(chk.loss_W, "W")}</b> lost with all copper at ${sig(chk.T_C)}°C. The thermal run works out its own copper temperature.`);
  }
  const sv = (S.proj.solver || {}).engine || ((S.env && S.env.settings) || {}).solver_engine;
  $("#cuElmer").classList.toggle("hidden", !(sv === "elmer" && !isVoxel() && cuAll().some((e) => e.enabled !== false)));
  $$(".src", list).forEach((card) => cuWire(card, card.dataset.net));
}
function cuWire(card, net) {
  const pick = () => { CU.net = CU.net === net ? null : net; CU.kind = cuFirst(net); cuRender(); };
  $(".tog", card).onclick = $(".name", card).onclick = $(".val", card).onclick = pick;
  $("[data-on]", card).onchange = (ev) => { for (const e of cuAll()) if (e.net === net) { if (ev.target.checked) delete e.enabled; else e.enabled = false; } cuChanged(); };
  $("[data-del]", card).onclick = () => { S.proj.currents = cuAll().filter((e) => e.net !== net); cuChanged(); };
  const add = $("[data-add]", card);
  if (add) add.onclick = () => { CU.kind = add.dataset.add; cuAll().push({ net, kind: CU.kind, pads: [], ...(cuOn(net) ? {} : { enabled: false }) }); cuChanged(); };
  const addState = $("[data-add-state]", card);
  if (addState) addState.onclick = () => {
    const on = cuOn(net), states = cuSets(net).filter((e) => cuState(cuKind(e)));
    const next = 1 + Math.max(0, ...states.map((e) => +e.kind.slice(6)));
    const remaining = 100 - states.reduce((sum, e) => sum + (+e.duty_percent || 0), 0);
    S.proj.currents = cuAll().filter((e) => e.net !== net || cuState(cuKind(e)) || e.pads.length);
    CU.kind = `state:${next}`;
    cuAll().push({ net, kind: CU.kind, pads: [], duty_percent: !states.length ? 50 : remaining > 1e-10 ? +remaining.toFixed(10) : null,
      ...(on ? {} : { enabled: false }) });
    cuChanged();
  };
  $$(".cuset[data-kind]", card).forEach((box) => {
    const e = cuEntry(net, box.dataset.kind);
    const select = () => {
      if (CU.kind === cuKind(e)) return;
      CU.kind = cuKind(e);
      $$(".cuset", card).forEach((item) => {
        item.classList.toggle("act", item === box);
        $("[data-select]", item)?.setAttribute("aria-pressed", item === box);
      });
      cuBoard();
    };
    box.addEventListener("pointerdown", select);
    box.addEventListener("focusin", select);
    const rs = $("[data-rmset]", box);
    if (rs) rs.onclick = () => { cuAll().splice(cuAll().indexOf(e), 1); CU.kind = cuFirst(net); cuChanged(); };
    const duty = $("[data-duty]", box);
    if (duty) duty.onchange = () => { e.duty_percent = Number.isFinite(duty.valueAsNumber) ? duty.valueAsNumber : null; cuChanged(); };
    $$("[data-rm]", box).forEach((b) => (b.onclick = () => { e.pads.splice(+b.dataset.rm, 1); cuChanged(); }));
    $$("[data-pad]", box).forEach((s) => (s.onchange = () => { e.pads[+s.dataset.pad].pad = s.value; cuChanged(); }));
    $$("[data-a]", box).forEach((inp) => (inp.onchange = () => {
      const p = e.pads[+inp.dataset.a], v = parseFloat(inp.value), dir = $(`[data-dir="${inp.dataset.a}"]`, box).value;
      if (dir === "out") CU.dir.set(p, "out"); else CU.dir.delete(p);
      p.A = isFinite(v) ? (dir === "out" ? -Math.abs(v) : Math.abs(v)) : null; cuChanged();
    }));
    $$("[data-dir]", box).forEach((s) => (s.onchange = () => {
      const p = e.pads[+s.dataset.dir], was = cuAmps(e);
      if (s.value === "rest") {                       // one pad takes the rest: the one that did keeps its amps
        e.pads.forEach((q, i) => { if (q !== p && q.A === "rest") q.A = was[i]; });
        p.A = "rest";
      } else {
        const v = was[+s.dataset.dir];
        if (s.value === "out") CU.dir.set(p, "out"); else CU.dir.delete(p);
        p.A = v === null ? null : s.value === "out" ? -Math.abs(v) : Math.abs(v);
      }
      cuChanged();
    }));
  });
}

// ------------------------------------------------------------------ the board beside it
function cuSegs() {
  const have = !!(CU.state && CU.state.check);
  if (!have) CU.mode = "pads";
  $$("#cuMode button").forEach((b) => { b.classList.toggle("on", b.dataset.m === CU.mode); b.disabled = b.dataset.m !== "pads" && !have; b.title = b.disabled ? "after Check copper" : ""; });
  cuLayerSeg($("#cuLayers"), CU.layer, (l) => { CU.layer = l; cuBoard(); });
}
function cuLayerSeg(el, layer, pick) {
  const ls = S.data.board.copper_layers;
  if (ls.length > 4) {
    el.className = ""; el.innerHTML = `<select aria-label="copper layer">${ls.map((l) => `<option ${l === layer ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
    $("select", el).onchange = (e) => pick(e.target.value);
  } else {
    el.className = "seg"; el.innerHTML = ls.map((l) => `<button class="${l === layer ? "on" : ""}">${esc(l)}</button>`).join("");
    $$("button", el).forEach((b, i) => (b.onclick = () => pick(ls[i])));
  }
}
function cuNetOptions(select, nets, ...preferred) {
  const names = nets.map((n) => n.name);
  const net = preferred.find((name) => names.includes(name)) ?? names[0];
  if (select.options.length !== names.length || names.some((name, i) => select.options[i].value !== name)) {
    select.innerHTML = names.map((name) => `<option value="${esc(name)}">${esc(name)}</option>`).join("");
  }
  select.value = net ?? "";
  return net;
}
function cuMarkers() {
  $("#bv2").classList.toggle("cu-hide-markers", !$("#cuMarkers").checked);
}
const cuBox = (pads) => { const xs = [], ys = []; for (const p of pads) for (let i = 0; i < p.pts.length; i += 2) { xs.push(p.pts[i]); ys.push(p.pts[i + 1]); } return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]; };
async function cuBoard() {
  CU.layer = CU.layer || S.data.board.copper_layers[0];
  cuSegs();
  const el = $("#bv2"), mode = CU.mode, run = (CU.run = (CU.run || 0) + 1);
  $("#cuCheckNetL").classList.toggle("hidden", mode !== "V");
  const current = () => run === CU.run && CU.tab === "cu" && S.step === 2;
  let pic = null;
  if (mode !== "pads") {
    try {
      pic = await cuPic({ project: S.path }, "check" + (CU.state.check.key + CU.state.check.T_C), CU.layer);
    } catch (e) {
      if (current()) { CU.mode = "pads"; cuBoard(); }
      return;
    }
    if (!current()) return;
    if (mode === "V" && !pic.nets.length) { CU.mode = "J"; return cuBoard(); }
  }
  $("#cuLegend").classList.toggle("hidden", !pic);
  boardView(el, { mode: "cu", layer: CU.layer });
  el.classList.add("cu");
  cuMarkers();
  const svg = $("svg", el), b = S.data.board, layer = CU.layer, net = CU.net;
  const vnet = mode === "V" ? (CU.checkNet = cuNetOptions($("#cuCheckNet"), pic.nets, CU.checkNet, net)) : null;
  const markerNet = mode === "V" ? vnet : net;
  const markerKind = mode === "V" ? pic.nets.find((n) => n.name === vnet).kind : CU.kind;
  [...svg.children].forEach((c) => { if (c.tagName === "g") c.setAttribute("opacity", pic ? 0.1 : 0.4); });
  let g = "";
  if (pic) {
    const im = cuImage(pic, mode, vnet, mode === "J" ? pic.J_show : null);
    g += `<image x="${pic.x0}" y="${pic.y0}" width="${pic.w * pic.px}" height="${pic.h * pic.px}" href="${im.canvas.toDataURL()}"/>`;
    cuLegend("#cuLegend", im, mode, vnet);
  } else if (net) {
    g += `<g class="cunet">` + (b.zones[layer] || []).filter((_, i) => b.zone_nets[layer][i] === net).map((p) => `<polygon points="${polyPts(p)}"/>`).join("") +
      (b.tracks[layer] || []).filter((t) => t[5] === net).map((t) => `<line x1="${t[0]}" y1="${t[1]}" x2="${t[2]}" y2="${t[3]}" stroke-width="${t[4]}"/>`).join("") + "</g>";
  }
  const pads = b.footprints.flatMap((f) => (f.ref ? f.pads.filter((p) => p.net && p.layers.includes(layer)).map((p) => [f.ref, p]) : []));
  g += pads.map(([ref, p]) => `<polygon class="cupad${p.net === markerNet ? " on" : ""}" data-ref="${esc(ref)}" data-net="${esc(p.net)}" points="${polyPts(p.pts)}"><title>${esc(ref)}.${esc(p.num)} · ${esc(p.net)}</title></polygon>`).join("");
  g += cuChips(markerNet, layer, el._home, markerKind);
  svg.insertAdjacentHTML("beforeend", g);
  $$(".cuchip-grip", svg).forEach((grip) => cuDragLabel(svg, grip));
  svg.addEventListener("click", (ev) => {
    const t = ev.target.closest(".cupad");
    if (el._dragged || !t) return;
    const n = t.dataset.net;
    if (n !== CU.net) CU.kind = cuFirst(n);
    if (n === CU.net || !cuNets().includes(n)) cuAddPad(n, t.dataset.ref);     // the open net, or a new one: this pad too
    CU.net = n; cuChanged();
  });
  if (pic) {
    el.insertAdjacentHTML("beforeend", `<div class="tip hidden"></div>`);
    const tip = $(".tip", el);
    svg.addEventListener("pointermove", (ev) => {
      const m = svg.getScreenCTM(), r = el.getBoundingClientRect();
      cuTip(tip, pic, (ev.clientX - m.e) / m.a, (ev.clientY - m.f) / m.d, ev.clientX - r.left, ev.clientY - r.top, r.width);
    });
    svg.addEventListener("pointerleave", () => tip.classList.add("hidden"));
  }
  $("#cuHint").textContent = pic ? `Seen from above. ${mode === "V" ? `Voltage of ${vnet}. ` : ""}Pale: no current set.`
    : (net ? `Click a pad of ${net} to add or remove it${cuSets(net).length > 1 ? ` from ${cuKindLabel(CU.kind)}` : ""}, or a pad of another net to open that one.` : "Click a pad to give its net a current.") + " Inner and bottom layers are seen from above.";
  if ($(".cuchip-grip", svg)) $("#cuHint").append(" Drag a label by its left grip.");
}

function cuDragLabel(svg, grip) {
  const label = grip.parentElement, key = label.dataset.label;
  let drag = null;
  const point = (ev) => new DOMPoint(ev.clientX, ev.clientY).matrixTransform(svg.getScreenCTM().inverse());
  grip.addEventListener("pointerdown", (ev) => {
    ev.stopPropagation();
    if (ev.button !== 0 || drag) return;
    const { e: x, f: y } = label.transform.baseVal.getItem(0).matrix;
    drag = { id: ev.pointerId, start: point(ev), position: [x, y] };
    grip.setPointerCapture(ev.pointerId);
  });
  grip.addEventListener("pointermove", (ev) => {
    if (ev.pointerId !== drag?.id) return;
    ev.stopPropagation();
    const p = point(ev), r = svg.getBoundingClientRect();
    if (ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom) return;
    const [x, y] = drag.position, position = [x + p.x - drag.start.x, y + p.y - drag.start.y];
    CU.labelPositions.set(key, position);
    label.setAttribute("transform", `translate(${position.join(" ")})`);
  });
  grip.addEventListener("lostpointercapture", () => { drag = null; });
}

// the amps at the pads of the open net, beside each pad and clear of the others
function cuChips(net, layer, home, activeKind) {
  const at = new Map();
  const state = cuState(activeKind);
  for (const kind of state ? [activeKind] : ["dc", "ripple"]) {
    const e = net && cuEntry(net, kind); if (!e) continue;
    const amps = cuAmps(e);
    e.pads.forEach((p, i) => { const v = at.get(p.pad) || {}; v[state ? "dc" : kind] = amps[i]; at.set(p.pad, v); });
  }
  const fs = home[2] * 0.021, boxes = [], hit = (a, b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
  const items = [...at].map(([name, v]) => ({ name, v, pads: cuPads(net, name) })).filter((q) => q.pads.length);
  items.forEach((q) => { q.box = cuBox(q.pads); boxes.push(q.box); });
  return items.map(({ name, v, pads, box }) => {
    const main = v.dc !== undefined ? v.dc : v.ripple, col = !main ? "#6b7280" : main > 0 ? CU_IN : CU_OUT;
    const amt = (a) => (a === null ? "?A" : `${sig(Math.abs(a), 4)}A`), dir = (a) => (!a ? "" : a > 0 ? " in" : " out");
    const text = `${name} · ` + [v.dc !== undefined ? amt(v.dc) + dir(v.dc) : null, v.ripple !== undefined ? `${amt(v.ripple)} ripple${v.dc === undefined ? dir(v.ripple) : ""}` : null].filter(Boolean).join(", ");
    const grip = fs * 1.35, w = text.length * fs * 0.56 + fs + grip, h = fs * 1.5;
    const cx = (box[0] + box[2]) / 2, cy = (box[1] + box[3]) / 2, d = fs * 0.3;
    const spots = [[cx - w / 2, box[3] + d], [cx - w / 2, box[1] - d - h], [box[2] + d, cy - h / 2], [box[0] - d - w, cy - h / 2], [cx - w / 2, box[3] + 2 * d + h]]
      .map(([x, y]) => [Math.min(Math.max(x, home[0]), home[0] + home[2] - w), y]);
    const key = JSON.stringify([net, layer, name]);
    const [x, y] = CU.labelPositions.get(key) || spots.find(([x, y]) => !boxes.some((q) => hit([x, y, x + w, y + h], q))) || spots[0];
    boxes.push([x, y, x + w, y + h]);
    const here = pads.filter((p) => p.layers.includes(layer));
    return `<g class="cuchip" opacity="${here.length ? 1 : 0.55}">` + pads.map((p) => `<polygon points="${polyPts(p.pts)}" fill="${col}" stroke="#fff" stroke-width="1.5" vector-effect="non-scaling-stroke"/>`).join("") +
      `<g data-label="${esc(key)}" transform="translate(${x} ${y})">` +
      `<rect class="cuchip-bg" width="${w}" height="${h}" rx="${fs * 0.35}" fill="${col}"/>` +
      `<text x="${(w + grip) / 2}" y="${h * 0.7}" font-size="${fs}">${esc(text)}</text>` +
      `<text x="${grip / 2}" y="${h * 0.7}" font-size="${fs}" aria-hidden="true">⋮⋮</text>` +
      `<rect class="cuchip-grip" width="${grip}" height="${h}"><title>Drag to move ${esc(name)}'s current label</title></rect></g></g>`;
  }).join("");
}

// ------------------------------------------------------------------ the pictures
async function cuPic(query, key, layer) {
  key += "|" + (layer || "");
  if (CU.pics.has(key)) return CU.pics.get(key);
  const r = await fetch("/api/copper_view?" + new URLSearchParams({ ...query, ...(layer ? { layer } : {}) }));
  if (!r.ok) throw new Error((await r.json()).error || r.statusText);
  const buf = await r.arrayBuffer(), n = new DataView(buf).getUint32(0, true), p = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n)));
  const N = p.w * p.h, o = 4 + n;
  p.net = new Uint8Array(buf, o, N); p.J = new Uint16Array(buf.slice(o + N, o + 3 * N)); p.V = new Uint16Array(buf.slice(o + 3 * N, o + 5 * N));
  if (CU.pics.size > 12) CU.pics.delete(CU.pics.keys().next().value);
  CU.pics.set(key, p);
  return p;
}
// mode J: A/mm2 from 0 to max; V: mV below the highest pad of one net, the other copper grey
function cuImage(p, mode, net, max) {
  const cv = document.createElement("canvas"); cv.width = p.w; cv.height = p.h;
  const ctx = cv.getContext("2d"), im = ctx.createImageData(p.w, p.h), px = im.data, only = mode === "V" ? 1 + p.nets.findIndex((n) => n.name === net) : 0;
  const hi = max || (mode === "V" ? p.nets[only - 1].drop_mV : p.J_show) || 1, q = mode === "V" ? p.V : p.J, k = (255 * (mode === "V" ? p.V_step[only] : p.J_step)) / hi;
  for (let i = 0, o = 0; i < q.length; i++, o += 4) {
    if (!p.net[i]) continue;
    if (only && p.net[i] !== only) { px[o] = px[o + 1] = px[o + 2] = 128; px[o + 3] = 50; continue; }
    let c = Math.min(255, Math.round(q[i] * k)); if (only) c = 255 - c;
    px[o] = CU_LUT[3 * c]; px[o + 1] = CU_LUT[3 * c + 1]; px[o + 2] = CU_LUT[3 * c + 2]; px[o + 3] = 255;
  }
  ctx.putImageData(im, 0, 0);
  return { canvas: cv, hi, kind: only ? p.nets[only - 1].kind : null, weighted: p.nets.some((n) => cuState(n.kind)),
    over: mode === "J" && Math.max(...p.peak) > hi };
}
function cuLegend(sel, im, mode, net) {
  const [lo, bar, hi, unit] = $(sel).children, c = mode === "V" ? [...VIRIDIS].reverse() : VIRIDIS;
  lo.textContent = "0"; bar.style.background = `linear-gradient(90deg, ${c.join(",")})`;
  hi.textContent = sig(im.hi) + (im.over ? "+" : "");
  unit.textContent = mode === "V" ? `mV below the highest pad of ${net}${cuState(im.kind) ? ` · ${cuKindLabel(im.kind)}` : ""}` :
    im.weighted ? "A/mm² RMS" : "A/mm²";
}
function cuTip(tip, p, x, y, left, top, width) {
  const i = Math.floor((x - p.x0) / p.px), j = Math.floor((y - p.y0) / p.px), k = j * p.w + i, n = i >= 0 && j >= 0 && i < p.w && j < p.h ? p.net[k] : 0;
  tip.classList.toggle("hidden", !n);
  if (!n) return;
  const J = p.J[k] * p.J_step;
  const { name, kind } = p.nets[n - 1], state = cuState(kind);
  tip.textContent = `${name} · ${J < 10 ? fmt(J, 1) : fmt(J, 0)}A/mm²${state ? " RMS" : ""} · ${sig(p.V[k] * p.V_step[n])}mV below its highest pad${state ? ` · ${cuKindLabel(kind)}` : ""}`;
  tip.style.left = Math.min(left + 12, width - tip.offsetWidth - 4) + "px"; tip.style.top = top + 12 + "px";
}

// ------------------------------------------------------------------ Check copper
async function cuCheck() {
  CU.T = parseFloat($("#cuT").value); if (!isFinite(CU.T)) CU.T = 60;
  CU.error = null;
  if (!await startJob("current", { T: CU.T })) return;
  CU.job = true;
  cuJob({ running: true }); cuCards();
}
// called with every look at the background job (app.js pollJob)
function cuJob(r) {
  if (!CU.job) { if (!r.running && S.step === 2) cuRender(); return; }
  const log = $("#log6").textContent, done = (log.match(/^\S+: \d+ triangles/gm) || []).length, all = cuNets().filter(cuOn).length;
  if (r.running) {
    $("#cuState").innerHTML = `Solving the copper: ${done} of ${all} net${all > 1 ? "s" : ""} done… <button class="linkbtn">Stop</button>`;
    $("#cuState button").onclick = () => api("stop", {}).catch(() => {});
    return;
  }
  CU.job = false;
  const err = log.match(/^error: ([\s\S]*?)\n===/m);
  if (r.returncode !== 0) CU.error = err ? err[1] : /stopped by/.test(log) ? "Stopped." : "The check failed: see the log in the Solve step.";
  else { CU.mode = "J"; CU.wantHot = true; }
  cuFetch().then(async () => {
    if (CU.wantHot && CU.state && CU.state.check) {     // open on the layer with the highest density
      CU.wantHot = false;
      try { CU.layer = (await cuPic({ project: S.path }, "hot" + CU.state.check.key + CU.state.check.T_C)).layer; } catch (e) { /* the pads, then */ }
      if (S.step === 2) cuRender();
    }
  });
}

// ------------------------------------------------------------------ Results
const cuView = () => (S.qty === "J" || S.qty === "V") && !!(S.result && S.result.copper_view);
function cuResult(r, name) {
  const c = r.copper, box = $("#cuRes");
  S.cuCase = JSON.stringify([S.path, name, r.stamp]);
  if (S.cuCase !== CU.resCase) {
    Object.assign(CU, { resCase: S.cuCase, resLayer: null, resViewport: null, resImage: null, shown: null, via: null, allVias: false });
  }
  if (!r.copper_view) S.qty = "T";
  $("#qtySeg").classList.toggle("hidden", !r.copper_view); $("#tempHead").classList.toggle("hidden", !!r.copper_view);
  box.classList.toggle("hidden", !c);
  if (!c) return;
  $("#srcTable").insertAdjacentHTML("beforeend", `<tr><td>Copper (current)</td><td>${fmt(c.loss_W, 3)}</td><td>${fmt(c.T_max_C, 2)}</td><td>${fmt(c.T_max_C - r.T_ref_C, 2)}</td><td>–</td></tr>`);
  const nets = Object.entries(c.nets).sort((a, b) => b[1].loss_W - a[1].loss_W);
  $("#cuNets").innerHTML = `<tr><th>Net</th><th>Loss mW</th><th>Drop mV</th><th>R µΩ</th><th title="0.1 % of the net's copper is above this">Density A/mm²</th><th>T max °C</th></tr>` + nets.map(([n, t]) => {
    const [kind, s] = t.sets.dc ? ["dc", t.sets.dc] : Object.entries(t.sets).reduce((a, b) => b[1].drop_V > a[1].drop_V ? b : a);
    return `<tr class="pick" data-net="${esc(n)}" title="${cuState(kind) ? `Show voltage for ${cuKindLabel(kind)}, the state with greatest drop` : "Show its voltage"}"><td>${esc(n)}</td><td>${sig(t.loss_W * 1e3)}</td><td>${sig(s.drop_V * 1e3)}</td><td>${sig(s.resistance_ohm * 1e6)}</td><td>${sig(t.J_A_per_mm2)}</td><td>${fmt(t.T_max_C, 1)}</td></tr>`;
  }).join("");
  const vias = nets.flatMap(([n, t]) => t.vias.map((v) => ({ n, ...v }))).filter((v) => v.I_A > 0).sort((a, b) => b.I_A - a.I_A);
  const show = CU.allVias ? vias : vias.slice(0, 5);
  $("#cuVias").classList.toggle("hidden", !vias.length);
  $("#cuVias").innerHTML = `<h3>Vias</h3><div class="cuviatab"><table class="data"><tr><th>Via at mm</th><th>Net</th><th>Drill mm</th><th>Current A</th><th>Loss mW</th></tr>` + show.map((v, i) =>
    `<tr class="pick${CU.via && CU.via.x === v.x && CU.via.y === v.y ? " sel" : ""}" data-v="${i}" title="show it on the board"><td>x ${fmt(v.x, 1)}, y ${fmt(v.y, 1)}</td><td>${esc(v.n)}</td><td>${sig(v.drill)}</td><td>${fmt(v.I_A, 2)}</td><td>${sig(v.loss_W * 1e3, 2)}</td></tr>`).join("") + `</table></div>` +
    (vias.length > 5 ? `<p class="hint">${CU.allVias ? `All ${vias.length} vias.` : `The 5 busiest of ${vias.length} vias.`} <button class="linkbtn" id="cuAllVias">${CU.allVias ? "Show the 5 busiest" : "Show all"}</button></p>` : "");
  const again = () => { $("#srcTable").rows[$("#srcTable").rows.length - 1].remove(); cuResult(r, name); };
  if ($("#cuAllVias")) $("#cuAllVias").onclick = () => { CU.allVias = !CU.allVias; again(); };
  if (!r.copper_view) return;
  $$("#cuVias tr.pick").forEach((tr) => (tr.onclick = () => { CU.via = show[+tr.dataset.v]; again(); setQty(cuView() ? S.qty : "J"); }));
  $$("#cuNets tr.pick").forEach((tr) => (tr.onclick = () => { CU.resNet = tr.dataset.net; setQty("V"); }));
}
function setQty(q) { S.qty = q; loadView(); }
// app.js loadView: true when this view is ours
function cuLoadView() {
  const on = cuView(), wrap = $("#mapWrap");
  $$("#qtySeg button").forEach((b) => b.classList.toggle("on", b.dataset.q === (on ? S.qty : "T")));
  $("#viewSeg").classList.toggle("hidden", on);
  $("#cuCtl").classList.toggle("hidden", !on); $("#cuRange").classList.toggle("hidden", !on);
  wrap.classList.toggle("cu-map", on);
  if (!on) {
    wrap.classList.remove("cu-zoomed", "cu-panning");
    return false;
  }
  window.KT_ZOOM.decorate(wrap);
  $("#cuNetL").classList.toggle("hidden", S.qty !== "V");
  cuResZoomControls();
  ["#sliceCtl", "#r3dCtl", "#r3dWrap"].forEach((s) => $(s).classList.add("hidden")); wrap.classList.remove("hidden");
  $("#r3dPaletteControl").classList.add("hidden");
  $("#mapLegend").classList.remove("hidden");
  $$(".rangectl").forEach((e) => { if (e.id !== "cuRange") e.classList.add("hidden"); });
  const key = S.cuCase, layer = CU.resLayer;
  cuPic({ project: S.path, case: $("#caseSel").value }, "case" + key, layer).then((p) => {
    if (key !== S.cuCase || layer !== CU.resLayer || !cuView()) return;
    CU.resLayer = p.layer; CU.pics.set(`case${key}|${p.layer}`, p); CU.shown = p;
    CU.resNet = cuNetOptions($("#cuNet"), p.nets, CU.resNet);
    cuLayerSeg($("#cuResLayers"), CU.resLayer, (l) => { CU.resLayer = l; loadView(); });
    drawMap();
  }).catch((e) => { $("#cuMaxInfo").textContent = e.message; });
  return true;
}
const cuMaxKey = () => (S.qty === "V" ? "V " + CU.resNet : "J");
function cuDrawMap() {
  const p = CU.shown; if (!p) return;
  const cv = $("#map"), wrap = cv.parentElement, dpr = window.devicePixelRatio || 1, b = S.data.board, bb = b.bbox, css = getComputedStyle(document.documentElement);
  cv.width = wrap.clientWidth * dpr; cv.height = wrap.clientHeight * dpr;
  const ctx = cv.getContext("2d"), pad = 20 * dpr;
  const fit = Math.min((cv.width - 2 * pad) / (bb[2] - bb[0]), (cv.height - 2 * pad) / (bb[3] - bb[1]));
  if (!(fit > 0)) return;
  const { zoom, x, y } = CU.resViewport || { zoom: 1, x: (bb[0] + bb[2]) / 2, y: (bb[1] + bb[3]) / 2 };
  const s = fit * zoom, ox = cv.width / 2 - x * s, oy = cv.height / 2 - y * s;
  cuResZoomControls();
  S.mapXf = { s, ox, oy, dpr, zs: 1, polys: [] };
  const ring = (l) => { ctx.beginPath(); for (let i = 0; i < l.length; i += 2) ctx[i ? "lineTo" : "moveTo"](ox + l[i] * s, oy + l[i + 1] * s); ctx.closePath(); };
  if (b.outline[0]) { ring(b.outline[0]); ctx.fillStyle = css.getPropertyValue("--board"); ctx.fill(); }
  const key = cuMaxKey(), max = CU.max?.[key], cached = CU.resImage;
  if (cached?.p !== p || cached.key !== key || cached.max !== max) {
    CU.resImage = { p, key, max, im: cuImage(p, S.qty, CU.resNet, max) };
  }
  const { im } = CU.resImage;
  ctx.imageSmoothingEnabled = s * p.px < 1.5;
  ctx.drawImage(im.canvas, ox + p.x0 * s, oy + p.y0 * s, p.w * p.px * s, p.h * p.px * s);
  ctx.lineWidth = dpr; ctx.strokeStyle = css.getPropertyValue("--edge");
  for (const l of b.outline) { ring(l); ctx.stroke(); }
  if (CU.via) {
    const x = ox + CU.via.x * s, y = oy + CU.via.y * s, r = Math.max((CU.via.drill / 2) * s + 3 * dpr, 7 * dpr);
    for (const [c, w] of [["#fff", 5], ["#e11d48", 2.5]]) { ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.strokeStyle = c; ctx.lineWidth = w * dpr; ctx.stroke(); }
  }
  cuLegend("#mapLegend", im, S.qty, CU.resNet);
  if (document.activeElement !== $("#cuMax")) $("#cuMax").value = sig(im.hi);
  $("#cuMaxU").textContent = S.qty === "V" ? "mV" : "A/mm²"; $("#cuAuto").checked = !max;
  $("#cuMaxInfo").textContent = im.over ? `up to ${sig(Math.max(...p.peak))}A/mm² at corners and pad edges` : "";
}
const CU_MAX_ZOOM = 32;
function cuResZoomControls() {
  const zoom = CU.resViewport?.zoom ?? 1;
  $("#cuResFit").disabled = !CU.shown || zoom === 1;
  $("#mapWrap").classList.toggle("cu-zoomed", zoom > 1);
}
function cuResZoom(factor, ev) {
  const xf = S.mapXf, cv = $("#map");
  if (!cuView() || !CU.shown || !xf) return;
  const old = CU.resViewport?.zoom ?? 1;
  const zoom = Math.max(1, Math.min(CU_MAX_ZOOM, old * factor));
  if (zoom === old) return;
  if (zoom === 1) {
    CU.resViewport = null;
  } else {
    const rect = cv.getBoundingClientRect(), { s, dpr, ox, oy } = xf;
    const ax = ev ? (ev.clientX - rect.left) * dpr : cv.width / 2;
    const ay = ev ? (ev.clientY - rect.top) * dpr : cv.height / 2;
    // Keep the board point under the cursor fixed as the scale changes.
    CU.resViewport = {
      zoom,
      x: (ax - ox + (cv.width / 2 - ax) * old / zoom) / s,
      y: (ay - oy + (cv.height / 2 - ay) * old / zoom) / s,
    };
  }
  $("#mapTip").classList.add("hidden");
  drawMap();
}
function cuHover(ev) {
  if ($("#mapWrap").classList.contains("cu-panning")) return;
  const r = $("#map").getBoundingClientRect(), X = S.mapXf;
  if (CU.shown && X) cuTip($("#mapTip"), CU.shown, ((ev.clientX - r.left) * X.dpr - X.ox) / X.s, ((ev.clientY - r.top) * X.dpr - X.oy) / X.s, ev.clientX - r.left, ev.clientY - r.top, r.width);
}

// Ideal CCM buck with triangular inductor current and a steady load.
function cuBuckValues(vin, duty, load, frequency, inductance, capacitance) {
  const ripplePP = vin * duty * (1 - duty) / (inductance * frequency);
  const rippleRMS = ripplePP / Math.sqrt(12);
  return {
    ripplePP, rippleRMS, minCurrent: load - ripplePP / 2, stateRMS: Math.hypot(load, rippleRMS),
    voltagePP: capacitance ? ripplePP / (8 * frequency * capacitance) : null,
  };
}
function cuBuckRender() {
  const box = $("#cuBuck"), out = $("#cuBuckResult"), field = (name) => $(`[name="${name}"]`, box);
  const byDuty = field("mode").value === "duty";
  field("vout").hidden = byDuty;
  field("duty").hidden = !byDuty;
  const inputs = ["vin", byDuty ? "duty" : "vout", "load", "frequency", "inductance"].map(field);
  const [vin, output, load, frequency, inductance] = inputs.map((el) => el.valueAsNumber);
  const cap = field("capacitance"), duty = byDuty ? output / 100 : output / vin;
  if (inputs.some((el) => !el.value && !el.validity.badInput)) { out.innerHTML = ""; return; }
  if (!inputs.every((el) => Number.isFinite(el.valueAsNumber) && el.validity.valid) ||
      !(vin > 0 && duty > 0 && duty < 1 && load > 0 && frequency > 0 && inductance > 0) ||
      !cap.validity.valid || (cap.value && !(cap.valueAsNumber > 0))) {
    out.innerHTML = `<p class="warn">${byDuty ? "Enter a duty cycle between 0% and 100% (exclusive)." :
      "Output voltage must be above 0 V and below input voltage."} Use positive values for the input voltage, load, frequency, inductance and any capacitance.</p>`;
    return;
  }
  const values = cuBuckValues(vin, duty, load, frequency * 1e3, inductance * 1e-6, cap.valueAsNumber * 1e-6);
  if (!Object.values(values).every((v) => v === null || Number.isFinite(v))) {
    out.innerHTML = '<p class="warn">These values are outside the calculator’s numerical range.</p>';
    return;
  }
  if (values.minCurrent <= 0) {
    out.innerHTML = `<p class="warn">Inductor current reaches zero or reverses with these inputs. Use measured or simulated currents if the converter enters discontinuous conduction or skips pulses.</p>`;
    return;
  }
  const rows = [
    ["Inductor ripple, peak to peak", `${sig(values.ripplePP, 4)} A`],
    ["Ripple entry on the output capacitor path", `${sig(values.rippleRMS, 4)} A RMS`],
    ["DC entry on the load path", `${sig(load, 4)} A`],
    ["Switch node, high-side state", `${sig(duty * 100, 5)}% at ${sig(values.stateRMS, 4)} A`],
    ["Switch node, low-side state", `${sig((1 - duty) * 100, 5)}% at ${sig(values.stateRMS, 4)} A`],
  ];
  if (values.voltagePP !== null) rows.push(["Output voltage ripple from capacitance", `${siNum(values.voltagePP, "V")} peak to peak`]);
  out.innerHTML = `<table class="data"><tbody>${rows.map(([label, value]) => `<tr><th scope="row">${label}</th><td>${value}</td></tr>`).join("")}</tbody></table>
    <p class="hint">Use the state values for heating on the switch node. For each state, current enters from the conducting switch and leaves at the inductor. The voltage map uses the heating-equivalent current for that state.</p>`;
}

// ------------------------------------------------------------------ buttons
$("#cuBuck").addEventListener("input", cuBuckRender);
$$("#srcSeg button").forEach((b) => (b.onclick = () => cuSetTab(b.dataset.tab)));
$$("#cuMode button").forEach((b) => (b.onclick = () => { CU.mode = b.dataset.m; cuRender(); }));
$("#cuCheckNet").onchange = (e) => { CU.checkNet = e.target.value; cuBoard(); };
$("#cuMarkers").onchange = cuMarkers;
$("#cuFit").onclick = () => { $("#bv2")._vb = $("#bv2")._home.slice(); cuBoard(); };
$("#cuAdd").onchange = (e) => { const n = e.target.value; if (!n) return; CU.net = n; CU.kind = "dc"; cuAll().push({ net: n, kind: "dc", pads: [] }); cuChanged(); };
$("#cuT").onchange = (e) => { const v = parseFloat(e.target.value); if (isFinite(v)) CU.T = v; };
$("#cuCheck").onclick = cuCheck;
$$("#qtySeg button").forEach((b) => (b.onclick = () => setQty(b.dataset.q)));
$("#cuNet").onchange = (e) => { CU.resNet = e.target.value; drawMap(); };
$("#cuResFit").onclick = () => cuResZoom(0);
{
  const cv = $("#map"), wrap = $("#mapWrap");
  cv.addEventListener("wheel", (ev) => {
    if (!cuView() || !CU.shown || !ev.deltaY) return;
    if (!window.KT_ZOOM.allowed(ev)) { window.KT_ZOOM.nudge(wrap); return; }
    ev.preventDefault();
    cuResZoom(ev.deltaY < 0 ? 1.15 : 1 / 1.15, ev);
  }, { passive: false });
  let drag = null;
  cv.addEventListener("pointerdown", (ev) => {
    if (!cuView() || !CU.resViewport || ev.button !== 0 || drag) return;
    cv.setPointerCapture(ev.pointerId);
    drag = { id: ev.pointerId, x: ev.clientX, y: ev.clientY };
    wrap.classList.add("cu-panning");
    $("#mapTip").classList.add("hidden");
  });
  cv.addEventListener("pointermove", (ev) => {
    if (ev.pointerId !== drag?.id || !cuView() || !CU.resViewport) return;
    const { dpr, s } = S.mapXf;
    CU.resViewport.x -= (ev.clientX - drag.x) * dpr / s;
    CU.resViewport.y -= (ev.clientY - drag.y) * dpr / s;
    drag.x = ev.clientX;
    drag.y = ev.clientY;
    drawMap();
  });
  cv.addEventListener("lostpointercapture", () => {
    drag = null;
    wrap.classList.remove("cu-panning");
  });
}
$("#cuMax").onchange = (e) => { const v = parseFloat(e.target.value); CU.max = { ...CU.max, [cuMaxKey()]: v > 0 ? v : null }; drawMap(); };
$("#cuAuto").onchange = (e) => { CU.max = { ...CU.max, [cuMaxKey()]: e.target.checked ? null : parseFloat($("#cuMax").value) || null }; drawMap(); };
