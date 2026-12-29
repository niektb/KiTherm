"use strict";

function studySettings() {
  S.proj.solver ||= {};
  return S.proj.solver.study ||= { type: "general" };
}
function transientSettings() {
  const st = studySettings();
  st.transient ||= {};
  for (const [key, value] of Object.entries({ duration_s: 300, time_step_s: 1, initial_C: S.proj.ambient_C ?? 25,
    schedule: [{ time_s: 0, factor: 1 }], interpolation: "step", source_schedules: {}, materials: {}, bodies: {} }))
    if (st.transient[key] === undefined) st.transient[key] = value;
  return st.transient;
}
function setTimeMode(mode) {
  const st = studySettings();
  if (mode === "transient") {
    if (st.type !== "transient") st.steady_type = st.type;
    st.type = "transient";
  } else if (st.type === "transient") {
    st.type = ["general", "coupling", "network", "sweep"].includes(st.steady_type) ? st.steady_type : "general";
  }
  changed(); renderTimeConditions();
}
function renderTimeConditions() {
  const on = studySettings().type === "transient";
  $$("#timeMode button").forEach(b => {
    b.classList.toggle("on", (b.dataset.mode === "transient") === on);
    b.disabled = false;
    b.title = "";
    b.onclick = () => setTimeMode(b.dataset.mode);
  });
  $("#transientConditions").classList.toggle("hidden", !on);
  $("#timeModeHint").textContent = on ? "Run temperature over time using the power schedule below. Mesh airflow cases use fixed reference cooling coefficients and air temperatures. Voxel airflow cases evolve air and board temperatures with reference velocity and turbulence held fixed; flow and buoyancy stay fixed."
    : "Solve for the settled temperature. Choose the analysis mode in Solve.";
  if (on) renderTransientRows();
}
function renderTransientRows() {
  const o = transientSettings();
  for (const [id, key] of [["trDuration", "duration_s"], ["trStep", "time_step_s"], ["trInitial", "initial_C"]]) {
    $("#" + id).value = o[key];
    $("#" + id).onchange = e => { o[key] = Number(e.target.value); changed(); };
  }
  renderPowerSchedule();
}
function renderPowerSchedule() {
  const o = transientSettings(), select = $("#trScheduleSource");
  const refs = (S.proj.sources || []).map(s => s.ref), ref = refs.includes(select.value) ? select.value : "";
  select.innerHTML = `<option value="">Shared schedule</option>` + refs.map(r => `<option value="${esc(r)}">${esc(r)}${o.source_schedules[r] ? " · Independent" : " · Shared"}</option>`).join("");
  select.value = ref;
  select.onchange = () => renderPowerSchedule();
  $("#trScheduleOverrideRow").classList.toggle("hidden", !ref);
  $("#trScheduleOverride").checked = !!o.source_schedules[ref];
  $("#trScheduleOverride").onchange = e => {
    if (e.target.checked) o.source_schedules[ref] = { interpolation: o.interpolation,
      schedule: o.schedule.map(e => ({...e})) };
    else delete o.source_schedules[ref];
    changed(); renderPowerSchedule();
  };
  const schedule = o.source_schedules[ref] || o, inherited = !!ref && !o.source_schedules[ref];
  $("#trScheduleHint").textContent = inherited ? `${ref} follows the shared schedule. Enable an independent schedule to edit it.`
    : ref ? `Only ${ref} follows this schedule. After the last point, power is held constant.`
      : "Applies to sources without an independent schedule. After the last point, power is held constant.";
  $("#trSchedule").disabled = inherited;
  $("#trSchedule").setCustomValidity("");
  // Show legacy schedule-wide ramps explicitly so removing the selector does
  // not hide their behaviour. Edited schedules use per-event transitions.
  $("#trSchedule").value = schedule.schedule.map(e => {
    const interpolation = e.interpolation || schedule.interpolation || "step";
    return `${e.time_s}, ${e.factor}${e.interpolation || interpolation === "linear" ? ", " + interpolation : ""}`;
  }).join("\n");
  $("#trSchedule").onchange = e => {
    const rows = e.target.value.split(/\n/).filter(s => s.trim()).map(s => s.trim().split(/[,;\s]+/));
    if (!rows.length || rows.length > 1000 || rows.some(r => ![2, 3].includes(r.length) ||
        r.slice(0, 2).some(v => !Number.isFinite(Number(v))) || (r.length === 3 && !["step", "linear"].includes(r[2])))) {
      e.target.setCustomValidity("Each line needs two numbers: seconds, power multiplier; optionally step or linear. Use 1 to 1000 points."); e.target.reportValidity(); return;
    }
    const events = rows.map(([time_s, factor, interpolation]) => ({time_s: Number(time_s), factor: Number(factor), ...(interpolation ? {interpolation} : {})}));
    if (events[0].time_s !== 0 || events.some((v, i) => v.factor < 0 || v.time_s < 0 || v.time_s > o.duration_s || (i && v.time_s <= events[i - 1].time_s))) {
      e.target.setCustomValidity("Start at 0, use increasing times within the duration, and nonnegative power multipliers."); e.target.reportValidity(); return;
    }
    e.target.setCustomValidity(""); schedule.schedule = events; schedule.interpolation = "step"; changed();
  };
}

// Stable assignment keys refer to the project, so values survive remeshing.
function capacityAssignments() {
  const m = S.proj.materials, rows = [];
  const add = (key, label, kind, target, kfield = "k") => rows.push({ key, label, kind, target, kfield });
  add("copper", "Copper and via plating", "copper", m, "copper_k");
  for (const layer of S.data.board.stackup.filter(l => l.type === "dielectric"))
    add("dielectric:" + layer.name, layer.name, "dielectric", m.dielectric_k, layer.name);
  add("via_fill", "Via fill", "via_fill", m, "via_fill_k");
  add("pth_fill", "Plated-hole fill", "pth_fill", m, "pth_fill_k");
  for (const s of S.proj.sources) {
    if (s.body_model && s.body_model.enabled !== false) {
      for (const r of s.body_model.solids || []) if (r.role !== "ignore")
        add(`solid:${s.ref}:${r.id}`, `${s.ref} · ${r.name}`, "source", r);
    } else add(`source:${s.ref}`, `${s.ref} · Body`, "source", s.body);
    add(`attach:${s.ref}`, `${s.ref} · Attach`, "attach", s.attach);
  }
  return rows;
}
function capacityPreset(row) {
  const library = S.data.material_heat_capacity, defaults = S.data.capacity_defaults;
  if (row.target.material in library) return row.target.material;
  if (["via_fill", "pth_fill"].includes(row.kind) && row.target[row.kfield] <= 0) return "Air (still)";
  const matches = Object.keys(library).filter(n => Math.abs(S.data.materials[n] - row.target[row.kfield]) < 1e-9);
  return matches.includes(defaults[row.kind]) || matches.length !== 1 ? defaults[row.kind] : matches[0];
}
function renderMaterialCapacity() {
  const rows = capacityAssignments(), m = S.proj.materials, values = m.heat_capacity ||= {};
  const library = S.data.material_heat_capacity, o = transientSettings();
  $("#capacityMaterials").innerHTML = rows.map((r, i) => {
    const stored = values[r.key], name = stored?.material ?? capacityPreset(r);
    const pair = stored ? [stored.density, stored.specific_heat] : o.materials[r.kind] || library[name];
    return `<div class="capacity-material"><h4>${esc(r.label)}</h4><div class="vform">` +
      fr("Material", `<select data-cap-preset="${i}" aria-label="${esc(r.label)} material"><option value="">Custom</option>` +
        matOptionsHtml(n => `<option value="${esc(n)}" ${n === name ? "selected" : ""}>${esc(n)}</option>`) + `</select>`) +
      ["density", "specific_heat"].map((key, j) => fr(j ? "Specific heat" : "Density",
        `<input type="number" min="0.000001" step="any" data-cap="${i}" data-field="${key}" value="${esc(pair[j])}" aria-label="${esc(r.label)} ${j ? "specific heat" : "density"}"> ${j ? "J/(kg·K)" : "kg/m³"}`)).join("") + `</div></div>`;
  }).join("");
  const current = r => values[r.key] ||= {
    material: capacityPreset(r), density: (o.materials[r.kind] || library[capacityPreset(r)])[0],
    specific_heat: (o.materials[r.kind] || library[capacityPreset(r)])[1],
  };
  $$("[data-cap]").forEach(el => { el.onchange = () => {
    if (!el.reportValidity()) return;
    current(rows[+el.dataset.cap])[el.dataset.field] = Number(el.value); changed();
  }; });
  $$("[data-cap-preset]").forEach(el => { el.onchange = () => {
    const r = rows[+el.dataset.capPreset], value = current(r);
    value.material = el.value;
    if (el.value) {
      [value.density, value.specific_heat] = library[el.value];
      r.target[r.kfield] = S.data.materials[el.value];
      // Named part solids already use this field in Part models.
      if (r.kfield === "k") r.target.material = el.value;
    }
    changed(); renderStep3();
  }; });
  $("#trBodies").value = Object.entries(o.bodies).map(([k, v]) => `${k}, ${v[0]}, ${v[1]}`).join("\n");
  $("#trBodies").onchange = e => {
    const bodies = {};
    for (const line of e.target.value.split(/\n/).filter(s => s.trim())) {
      const [name, rho, cp, extra] = line.trim().split(/[,;\s]+/);
      if (!name || ![rho, cp].every(v => Number.isFinite(Number(v)) && Number(v) > 0) || extra !== undefined) {
        e.target.setCustomValidity("Each line needs volume name, positive density, positive specific heat"); e.target.reportValidity(); return;
      }
      bodies[name] = [Number(rho), Number(cp)];
    }
    e.target.setCustomValidity(""); o.bodies = bodies; changed();
  };
}
