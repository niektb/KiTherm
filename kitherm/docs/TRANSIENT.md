# Transient temperatures

To simulate warm-up, cooling or power pulses:

1. Select the **mesh** or **voxel** method in the Board step.
2. In **4 Materials & geometry**, review each material's density and specific heat.
3. In **Boundary conditions › Time dependence**, select **Transient** and enter
   the duration, time step, starting temperature and power schedule.
4. Open **Solve**, leave **General solve** selected and click **Run**.
   General solve follows the time dependence set in Boundary conditions.
   Other analysis modes are disabled while
   transient is selected. KiTherm builds the mesh or voxel grid, solves the
   steady-state reference, and runs the transient study on that discretisation.

**Results** uses a dedicated transient view in place of the steady-state results
and analysis menu when the selected case has transient results (or transient
mode is selected). The time controls appear at the top.
The shared time slider updates temperature statistics, source temperatures,
power, stored energy, the top/bottom map and interactive **3D view** to the same
saved step. **Play** animates those steps. The **Temperature** panel uses
**Top**, **Bottom** and **3D** tabs, beside the **Heat sources** table. They use
a fixed colour scale over the study, and the 3D camera stays in place between steps.
Playback reuses the 3D geometry and transfers only temperatures after the first
frame. Upcoming frames are preloaded into a bounded cache; hidden views are
loaded when you select their tab.
Expand **Temperature and power over time** below for the separate graphs
and CSV export, which retain every history row. The views show the entire simulated board; a cropped
simulation must be rerun with **Materials & geometry › Region to simulate ›
Whole board** to include the rest.

## Power and initial conditions

Each schedule line gives `time in seconds, power multiplier`. For example:

```text
0, 1
10, 0
40, 0.5
```

With **Shared schedule** selected, all sources without an independent schedule dissipate their configured power for the first
10 seconds, turn off until 40 seconds, then run at half power. A value
persists until the next event; the first event must start at zero. Multipliers
must be finite and nonnegative. They affect volume heat sources; boundary
heat fluxes stay constant. Each event splits a time step exactly, even when
it does not fall on the regular time grid. A history row at an event gives
the temperature reached under the preceding power and the power that
starts at that instant. An event at the final time does not add heat.

Select a heat source in **Power schedule › Heat source** and enable **Use an
independent schedule** to control it separately. Its schedule replaces the
shared one; the multipliers are not multiplied together. Disable the override
to return that source to the shared schedule. A source containing several
powered solids retains their configured proportions.

Set an event's optional third column to `linear` to ramp power to the next
point, or `step` to hold power until that point. Without a third column, the
transition is a step. For a ten-second warm-up from off to full configured
power, enter `0, 0, linear` and `10, 1`. After the last point, power stays
constant. Existing schedules with a shared linear setting display it explicitly
on their events. A schedule can combine ramps and pulses. Every source's breakpoint
splits the integration timeline. Each interval uses its exact average power
with backward Euler conduction, conserving the prescribed input energy;
reduce the time step to check temperature accuracy.

The **Temperature over time** plot shows each heat source's maximum temperature.
The **Power over time** plot shows the total and individual source powers,
including ramps and instantaneous changes. CSV exports include each source's
power as well as its temperature.

The initial temperature is uniform throughout the mesh or voxel cells. Fixed-temperature
boundaries take their prescribed temperature at time zero. All other
boundary temperatures, heat fluxes and material conductivities remain those
of the saved reference case.

## Heat capacity

Thermal inertia needs density and specific heat as well as conductivity.
The material library includes density and specific heat for every conductivity
preset. These room-temperature values are editable starting estimates:

| Kind | Density kg/m³ | Specific heat J/(kg·K) |
|---|---:|---:|
| Copper | 8960 | 385 |
| Laminate | 1850 | 1200 |
| Package | 2000 | 1000 |
| Attachment | 7400 | 230 |
| Via fill | 1.2 | 1005 |

Use values for the actual materials when available. **4 Materials & geometry**
provides a material selector, density and specific heat for copper, every
dielectric layer, via fill, plated-hole fill, each source body or named part
solid, and each attachment. Selecting a library material sets conductivity,
density and specific heat together. Individual fields can then be edited.
Named part solids use their own material: a silicon die and copper tab have
different heat capacities. Older conductivity-only assignments infer a preset
when unambiguous and otherwise use the kind default above.

**Override individual volumes** is for mesh cases only. It is also in Materials & geometry, accepts one line
per model volume: `volume_name, density, specific_heat`. Names come from the
output's `model.json`, under `volumes`. Overrides take precedence over material
assignments.
Unknown volume names are rejected.

Vias mix the heat capacities of copper plating and fill in the same cylinder
used by the conduction model. Homogenised via blocks also include laminate
between the holes. An unfilled hole uses air; plated-hole fill defaults to solder when its
configured conductivity matches solder. Attachment is a generic solder estimate; replace it for TIMs,
adhesives and other attachments. All values are constant with temperature.

## Command line and project file

First build and solve the reference, then run the study:

```bash
python -m kitherm run board.thermal.json --case baseline
python -m kitherm transient board.thermal.json --case baseline
```

The standalone command reads transient settings from `solver.study.transient`.
It reuses the saved mesh or voxel grid, powers and boundary conditions of that case.
Rebuild and solve the reference after changing those physical settings.
`run` itself retains its build / solve / report behavior; the browser adds
the transient command automatically when this study is selected.

Example `solver.study` value (merge into the existing solver settings):

```json
{
  "type": "transient",
  "transient": {
    "duration_s": 120,
    "time_step_s": 1,
    "initial_C": 25,
    "schedule": [
      {"time_s": 0, "factor": 1},
      {"time_s": 10, "factor": 0}
    ],
    "interpolation": "step",
    "source_schedules": {
      "Q1": {
        "interpolation": "linear",
        "schedule": [
          {"time_s": 0, "factor": 0},
          {"time_s": 20, "factor": 1, "interpolation": "step"},
          {"time_s": 60, "factor": 0}
        ]
      }
    },
    "bodies": {}
  }
}
```

Material assignments are stored separately under `materials.heat_capacity`,
for example (merge into the existing materials settings):

```json
{
  "heat_capacity": {
    "dielectric:FR4": {"material": "FR4", "density": 1850, "specific_heat": 1200},
    "solid:Q1:die": {"material": "Silicon", "density": 2330, "specific_heat": 700}
  }
}
```

Assignment keys include the exact dielectric layer name or source reference
and solid ID. The UI creates these keys automatically. Older
`solver.study.transient.materials` kind overrides remain supported.

Results are saved in `<output>/<case>/analysis/transient.json` with up to
201 nodal or voxel maps in a companion `transient_<id>.npy`. Scalar histories retain
every accepted step (up to 10,000, including event splits). Maps include
the initial and final times; the slider labels their actual times.
CSV exports every history row, including per-source maximum temperatures
and stored energy in joules relative to the uniform starting temperature.
The mean temperature is weighted by heat capacity.

A completed run replaces the previous history and maps. A failed numerical
solve preserves the previous result. Re-solving the reference marks stored
histories stale and disables their map playback until the study is rerun.

## Numerical method and scope

Both methods use backward Euler: `(C/dt + K) T_new = C/dt T_old + f`.
The mesh method uses lumped nodal heat capacity and the shared linear solver:
SPARTA on the selected backend when available, or SciPy sparse direct as a
fallback. The low-memory setting uses conjugate gradients. SPARTA GPU solves
retain the residual checks, equilibration retry and CPU fallback used for
steady conduction. Unchanged matrices reuse the numeric factor; changed
values reuse symbolic analysis when the sparsity pattern matches.

The voxel method uses cell-centred heat capacity and its selected native
backend (CUDA, OpenCL or Metal). It adds storage to the existing finite-volume
operator and reuses the multigrid hierarchy when the operator and time step
are unchanged. Copper coverage, laminate, via plating and fill, attachment
and named part solids contribute according to their material shares. Empty
cells store no heat. Saved cell and boundary-face temperatures drive the same
slider, statistics, surface map and 3D viewer as mesh cases.

Radiation is implicit. Natural convection updates from the preceding step's
surface temperature, including solder-mask resistance. Mesh cases also
support mixed quick forced-air convection and saved-h cooling maps, keeping
their cooling coefficients fixed.

Simulated airflow cases support thermal transients on both mesh and voxel
methods. General Solve first solves the steady airflow reference. Mesh cases
then advance solid temperatures using the reference cooling coefficients and
surrounding air temperatures, including the tile-wise solder-mask resistance.
A separate air heat calculation advances air temperatures at each step, with
heat capacity, conduction and downstream advection, driven by the current board
surface temperatures (including the mask outer surface). These air temperatures
are saved for playback and use a colour range across the entire history.
This mesh air reconstruction is one-way: it does not feed changing air
temperatures back into the board cooling coefficients. Rerun General Solve
to replace older histories that contain only the reference air field.
Voxel cases advance air and solid temperatures together, including air heat
capacity, conduction and advection, using the native GPU multigrid solver.
Velocity and turbulent conductivity remain at their reference values. Buoyant
cases also keep the reference buoyancy-driven flow: physical-time momentum,
buoyancy feedback and changing turbulence are not modelled. Choose a reference
airflow appropriate to the power schedule. Older voxel references must be
solved again to save face velocities. Mesh air steps use SPARTA on the selected
CPU/GPU backend, with an unsymmetric advection matrix and a reused factorisation
for unchanged time steps; SciPy is the fallback when SPARTA is unavailable.

Power schedules support independent source waveforms and a linear ramp per event.

Implicit stepping remains stable for large time steps, but large steps
smear short thermal events. Reduce the step and refine the mesh until the
history of interest settles. Tests cover an analytic RC response and time
refinement, insulated energy conservation, pulse energy, fixed boundaries,
implicit radiation balance, natural-convection updates and convergence to
the steady reference on a board. Agreement with a measured package Zth(t)
curve or an independent Elmer transient case has not yet been established.

Run the feature tests with NumPy, SciPy, Gmsh and pytest installed:

```bash
python -m pytest tests/test_transient.py tests/test_voxel_transient.py tests/test_transient_air.py tests/test_transient_ui.py tests/test_server_api.py -q
```

The transient temperature viewer offers the same palettes as steady results
(Inferno, Viridis, Plasma, Turbo and Cool to Hot), automatic or manual colour
limits, a colour legend, temperature hover, 3D thickness scaling, camera
presets, opacity, expansion and the original/current render toggle. Automatic
limits cover the whole saved history so colours remain comparable during
playback. Palette and manual limits stay selected as time changes.

Cross-section works for both mesh and voxel histories. Select the board
centre or a heat source, choose along x or y, then set the offset in board
millimetres and the vertical exaggeration (blank means automatic). Moving
the time slider updates the section from that saved frame, including
interior temperatures. Top and Bottom retain board and footprint outlines.
In 3D, simulated airflow cases also show an Air section. Choose along the
flow, across it, or a horizontal slice; select a source or a height above
the board. Temperature, speed, velocity arrows and an independent colour
scale work alongside the board controls. The time slider and playback
update voxel air temperatures with the board. Mesh cases show the fixed
reference air, as labeled in the viewer. Older voxel histories need General
Solve to run again to save air temperatures. The steady viewer's h map
remains unavailable in transient mode.
The air's own automatic colour scale spans the entire thermal history,
including all air cells, so its colours remain comparable during playback
and when changing sections. Histories that already saved air temperatures
also support this scale without another solve.

The result-card interaction tests also use Node when it is on PATH. They
check CSV content, held-power plotting, stale histories, frame request
ordering, synchronized 3D frames, camera preservation, setup controls, material
assignments, section controls, palette/range changes and pause/replay behavior. They do not replace a visual browser
check.
