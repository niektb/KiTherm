"""Material heat-capacity presets and assignments shared by all studies.

Density is kg/m³; specific heat is J/(kg K). These room-temperature values
are editable estimates, especially for composites and effective packages.
Conductivity presets remain in project.MATERIALS for API compatibility.
"""
import math

from .project import MATERIALS

HEAT_CAPACITY = {
    "Silicon": (2330., 700.), "Silicon carbide (SiC)": (3210., 750.),
    "Gallium nitride (GaN)": (6150., 490.),
    "Copper": (8960., 385.), "Aluminium": (2700., 900.),
    "Tin (lead finish)": (7310., 230.),
    "Copper alloy leadframe (C194)": (8890., 385.),
    "Copper alloy leadframe (C7025)": (8820., 385.),
    "High-conductivity Cu leadframe (C151 / C18150)": (8900., 385.),
    "Alloy 42 leadframe (Fe-Ni)": (8150., 500.),
    "Gold bond wire": (19300., 129.), "Aluminium bond wire": (2700., 900.),
    "FR4": (1850., 1200.), "Polyimide": (1420., 1100.),
    "Aluminium nitride (AlN)": (3260., 740.), "Alumina (Al2O3)": (3900., 880.),
    "Silver epoxy": (3000., 800.), "Die-attach epoxy (standard)": (1200., 1200.),
    "Die-attach film (DAF)": (1200., 1200.),
    "Flip-chip bumps + underfill (effective)": (2000., 1000.),
    "Silver sinter": (8000., 235.), "SAC305 solder": (7400., 230.),
    "SnPb solder": (8400., 170.), "Solder mask": (1200., 1000.),
    "Thermal grease": (2500., 1000.), "Gap pad": (2500., 1000.),
    "Phase-change pad": (2000., 1000.), "Graphite sheet": (1800., 710.),
    "Kapton film": (1420., 1100.), "Air gap": (1.2, 1005.),
    "Thermal interface pad": (2500., 1000.),
    "Mold compound (package)": (2000., 1000.), "Mold compound, high-thermal": (2200., 1000.),
    "IC package body (effective)": (2000., 1000.),
    "Ceramic capacitor body": (5000., 500.), "Ferrite (inductor body)": (4800., 750.),
    "Moulded inductor body (effective)": (5000., 700.), "Air (still)": (1.2, 1005.),
}
DEFAULTS = {"copper": "Copper", "dielectric": "FR4", "source": "IC package body (effective)",
            "attach": "SAC305 solder", "via_fill": "Air (still)", "pth_fill": "SAC305 solder"}


def preset(target, conductivity, kind):
    """Use named materials first; infer old conductivity-only assignments.

    Never guess between materials sharing a conductivity: use the kind's
    documented default in that case (unless it is itself a match).
    """
    named = target.get("material")
    if named in HEAT_CAPACITY:
        return named
    if kind in ("via_fill", "pth_fill") and conductivity is not None and float(conductivity) <= 0:
        return "Air (still)"
    default = DEFAULTS[kind]
    matches = [n for n, k in MATERIALS.items() if conductivity is not None and abs(k - float(conductivity)) < 1e-9]
    return default if default in matches or len(matches) != 1 else matches[0]


def capacity(project, key, kind, target=None, conductivity=None, legacy=None):
    values = (project.get("materials") or {}).get("heat_capacity") or {}
    value = values.get(key)
    if value is not None:
        pair = (value.get("density"), value.get("specific_heat"))
    elif legacy and kind in legacy:
        pair = legacy[kind]
    else:
        pair = HEAT_CAPACITY[preset(target or {}, conductivity, kind)]
    try:
        rho, cp = map(float, pair)
        if not (math.isfinite(rho) and math.isfinite(cp) and rho > 0 and cp > 0):
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f"Material {key}: density and specific heat must be finite and positive") from None
    return rho * cp


def validate(project):
    errors = []
    values = (project.get("materials") or {}).get("heat_capacity") or {}
    if not isinstance(values, dict):
        return ["Material heat capacity must be a mapping"]
    for key, value in values.items():
        if not isinstance(value, dict):
            errors.append(f"Material {key}: heat capacity must contain density and specific heat")
            continue
        try:
            capacity(project, key, "source")
        except ValueError as e:
            errors.append(str(e))
    return errors
