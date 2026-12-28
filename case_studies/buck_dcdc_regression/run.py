#!/usr/bin/env python3
"""Run repeatable buck DC-DC solver comparisons and check saved references.

This is an opt-in integration benchmark, not a pytest test: full airflow runs
can take several minutes and need a usable voxel backend. Run from any folder:

    python case_studies/buck_dcdc_regression/run.py --cases quick,voxel-buoyancy
    python case_studies/buck_dcdc_regression/run.py --cases all

The runs and summaries are written under examples/buck_dcdc/thermal_sim/benchmarks
(ignored by Git). A saved summary can be used as a baseline with --compare.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "examples" / "buck_dcdc" / "buck_dcdc.thermal.json"
OUT = PROJECT.parent / "thermal_sim" / "benchmarks"
CASE_NAMES = (
    "still-mesh",
    "still-voxel",
    "quick",
    "mesh-airflow",
    "voxel-airflow",
    "voxel-buoyancy",
    "opencl-buoyancy",
)


def make_project(base: dict[str, Any], name: str, opencl_device: int | None) -> dict[str, Any]:
    """Return one reproducible variant of the checked-in buck project."""
    p = json.loads(json.dumps(base))
    p["output_dir"] = str(OUT.relative_to(PROJECT.parent) / name)
    p["case"] = "baseline"
    p.setdefault("solver", {}).setdefault("adapt", {})["enabled"] = False
    p["solver"]["adapt"]["passes"] = 0
    if isinstance(p.get("adapt"), dict):
        p["adapt"]["enabled"] = False

    if name == "still-mesh":
        p["method"] = "mesh"
        p["airflow"] = {"enabled": False}
    elif name == "still-voxel":
        p["method"] = "voxel"
        p["airflow"] = {"enabled": False}
    elif name == "quick":
        p["method"] = "mesh"
        p["airflow"] = {
            "enabled": True,
            "method": "quick",
            "speed_m_s": 2.0,
            "cfm": None,
            "inlet": "-x",
        }
    else:
        p["method"] = "mesh" if name == "mesh-airflow" else "voxel"
        p["airflow"] = {
            "enabled": True,
            "method": "simulation",
            "buoyancy": name == "voxel-buoyancy" or name == "opencl-buoyancy",
            "speed_m_s": 2.0,
            "cfm": None,
            "inlet": "-x",
            "turbulence": "lvel",
        }
        if name == "opencl-buoyancy":
            configure_opencl(p, opencl_device)
    return p


def configure_opencl(project: dict[str, Any], device: int | None) -> None:
    """Use OpenCL for voxel variants so the suite works without optional CuPy."""
    voxel = project.setdefault("voxel", {})
    voxel["backend"] = "opencl"
    if device is None:
        voxel.pop("opencl_device", None)  # auto prefers a GPU, then a CPU
    else:
        voxel["opencl_device"] = device


def run_case(name: str, project: dict[str, Any]) -> dict[str, Any]:
    config = PROJECT.parent / f".buck_dcdc_benchmark_{name}.thermal.json"
    result_path = OUT / name / "baseline" / "results.json"
    log_path = OUT / name / "run.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.unlink(missing_ok=True)
    config.write_text(json.dumps(project, indent=2) + "\n", encoding="utf-8")
    cli = shutil.which("kitherm")
    cmd = ([cli] if cli else [sys.executable, "-m", "kitherm"])
    if name == "mesh-airflow":
        # Mesh airflow is the coupled board/air loop, a separate CLI command.
        cmd += ["airflow", str(config), "--case", "baseline", "--loop", "-q"]
    else:
        cmd += ["run", str(config), "--case", "baseline", "--no-browser", "-q"]
    started = time.monotonic()
    print(f"\n=== {name} ===", flush=True)
    try:
        with log_path.open("w", encoding="utf-8") as log:
            proc = subprocess.Popen(
                cmd,
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                print(line, end="", flush=True)
                log.write(line)
            code = proc.wait()
    finally:
        config.unlink(missing_ok=True)
    elapsed = time.monotonic() - started
    if code:
        raise RuntimeError(f"{name} failed with exit code {code}; see {log_path}")
    if not result_path.is_file():
        raise RuntimeError(f"{name} exited successfully but did not write {result_path}")
    raw = json.loads(result_path.read_text(encoding="utf-8"))
    airflow = raw.get("airflow") or {}
    return {
        "name": name,
        "elapsed_s": round(elapsed, 1),
        "method": project["method"],
        "airflow_method": airflow.get("method", "off"),
        "airflow": airflow,
        "energy_error_pct": raw.get("energy_error_pct"),
        "power_in_W": raw.get("power_in_W"),
        "heat_out_W": raw.get("heat_out_W"),
        "T_max_C": raw.get("T_max_C"),
        "sources": {
            row["ref"]: {
                "T_max_C": row.get("T_max_C"),
                "T_mean_C": row.get("T_mean_C"),
                "power_W": row.get("power_W"),
            }
            for row in raw.get("sources", [])
        },
        "result_path": str(result_path.relative_to(ROOT)),
        "case_path": str((result_path.parent / "case.json").relative_to(ROOT)),
        "log_path": str(log_path.relative_to(ROOT)),
    }


def compare(current: list[dict[str, Any]], reference_path: Path, tolerance: float) -> list[str]:
    old = json.loads(reference_path.read_text(encoding="utf-8"))
    old_cases = {case["name"]: case for case in old.get("cases", [])}
    failures = []
    for case in current:
        previous = old_cases.get(case["name"])
        if previous is None:
            failures.append(f"{case['name']}: no matching case in reference")
            continue
        for ref, row in case["sources"].items():
            prior = previous.get("sources", {}).get(ref)
            if prior is None or row.get("T_max_C") is None or prior.get("T_max_C") is None:
                failures.append(f"{case['name']} {ref}: missing source temperature in current/reference")
                continue
            delta = row["T_max_C"] - prior["T_max_C"]
            print(f"{case['name']:20s} {ref:>3s}: {delta:+.2f} °C from reference")
            if abs(delta) > tolerance:
                failures.append(f"{case['name']} {ref}: {delta:+.2f} °C exceeds ±{tolerance:.2f} °C")
    return failures


def write_markdown(path: Path, cases: list[dict[str, Any]], failures: list[str], reference: str | None) -> None:
    lines = [
        "# Buck DC-DC solver regression",
        "",
        f"Project: `{PROJECT.relative_to(ROOT)}`  ",
        f"Reference: `{reference}`" if reference else "Reference: none (use `--compare` to check a saved summary).",
        "",
        "| Case | Method | Airflow | Time | Energy error | Q2 Tmax | Q1 Tmax | L4 Tmax | U1 Tmax |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for case in cases:
        src = case["sources"]
        err = case.get("energy_error_pct")
        temperatures = [
            "n/a" if src.get(ref, {}).get("T_max_C") is None
            else f"{src[ref]['T_max_C']:.2f} °C"
            for ref in ("Q2", "Q1", "L4", "U1")
        ]
        lines.append(
            f"| {case['name']} | {case['method']} | {case['airflow_method']} | {case['elapsed_s']:.1f} s | "
            f"{err if err is not None else 'n/a'} % | "
            + " | ".join(temperatures)
            + " |"
        )
    lines.extend(["", "Each result JSON and KiTherm run log is kept under `examples/buck_dcdc/thermal_sim/benchmarks/`.", ""])
    if failures:
        lines.extend(["## Check failures", ""] + [f"- {failure}" for failure in failures] + [""])
    elif reference:
        lines.extend(["All checked source temperatures are within the requested tolerance.", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    # Solver output can contain Unicode that the Windows console code page lacks.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default="all", help=f"comma-separated names or all; available: {', '.join(CASE_NAMES)}")
    parser.add_argument("--opencl-device", type=int, help="explicit OpenCL device index for opencl-buoyancy")
    parser.add_argument("--compare", type=Path, help="summary.json from an earlier run to compare Tmax values against")
    parser.add_argument("--tolerance", type=float, default=2.0, help="maximum allowed absolute Tmax change in °C (default: 2)")
    args = parser.parse_args()
    names = list(CASE_NAMES) if args.cases.strip().lower() == "all" else [x.strip() for x in args.cases.split(",") if x.strip()]
    unknown = sorted(set(names) - set(CASE_NAMES))
    if unknown:
        parser.error(f"unknown case(s): {', '.join(unknown)}")
    if args.tolerance < 0:
        parser.error("--tolerance must be nonnegative")
    base = json.loads(PROJECT.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    cases = []
    try:
        for name in names:
            cases.append(run_case(name, make_project(base, name, args.opencl_device)))
    except (OSError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    failures = compare(cases, args.compare, args.tolerance) if args.compare else []
    for case in cases:
        energy_error = case.get("energy_error_pct")
        if energy_error is None or abs(energy_error) > 1.0:
            failures.append(f"{case['name']}: energy error {energy_error!r}% exceeds ±1.0%")
    summary = {
        "project": str(PROJECT.relative_to(ROOT)),
        "cases": cases,
        "comparison": {"reference": str(args.compare) if args.compare else None, "tolerance_C": args.tolerance,
                       "failures": failures},
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    write_markdown(OUT / "summary.md", cases, failures, str(args.compare) if args.compare else None)
    print(f"\nSummary: {OUT / 'summary.md'}")
    return 2 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
