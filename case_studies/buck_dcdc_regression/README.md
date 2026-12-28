# Buck DC-DC solver regression runs

This is a manual integration benchmark for the detailed buck board project. It
repeats the solver comparisons used in the buck DCDC study: mesh and voxel in
still air, the quick convection method, mesh and voxel full airflow without
buoyancy, voxel airflow with buoyancy, and the same buoyancy case on OpenCL.

Run the whole matrix from the repository root:

```powershell
python case_studies/buck_dcdc_regression/run.py --cases all
```

Run only selected cases when iterating:

```powershell
python case_studies/buck_dcdc_regression/run.py --cases quick,voxel-buoyancy
python case_studies/buck_dcdc_regression/run.py --cases opencl-buoyancy --opencl-device 1
```

The full airflow cases need a usable voxel backend. OpenCL is selected
explicitly for `opencl-buoyancy`; pass a device index if automatic selection is
not the intended device. Mesh cases use KiTherm's normal SPARTA backend.

Each case starts from `examples/buck_dcdc/buck_dcdc.thermal.json` and changes
only its solver method and airflow settings. Runs are isolated under
`examples/buck_dcdc/thermal_sim/benchmarks/<case>/`; generated data, logs, a
JSON summary, and a Markdown table are ignored by Git. The script does not add
multi-minute GPU runs to the normal `pytest` suite.

To capture a reference, run the matrix and keep
`examples/buck_dcdc/thermal_sim/benchmarks/summary.json`. After code changes,
compare a new run with that saved file (copy it elsewhere first because each
run rewrites the current summary):

```powershell
Copy-Item examples/buck_dcdc/thermal_sim/benchmarks/summary.json .\buck-reference.json
python case_studies/buck_dcdc_regression/run.py --cases all --compare .\buck-reference.json --tolerance 2
```

The comparison checks each source's maximum temperature and exits with status
2 if any difference exceeds the tolerance. Each run also records the energy
balance and leaves KiTherm's raw result JSON and `case.json` available for
inspection.
