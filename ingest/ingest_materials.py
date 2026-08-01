"""
MatGraph — ingest semiconductor materials from Materials Project into Neo4j.

Small seed first (a curated list of semiconductors), designed to expand later
by widening the band-gap range or element filters.

Stages:
  fetch   — query Materials Project, cache locally
  load    — MERGE materials + properties + structures into Neo4j
  physics — add the interpretation layer (applications, physical effects)

Run:
  python ingest_materials.py --stage all
  python ingest_materials.py --stage fetch     # only pull + cache
  python ingest_materials.py --stage load      # only push cached data

Env (.env in project root):
  MP_API_KEY, NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD
"""

import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from neo4j import GraphDatabase

load_dotenv()

CACHE = Path("cache")
CACHE.mkdir(exist_ok=True)

# --- Small curated seed: classic + emerging semiconductors ---
# Expand later by adding formulas or switching to a band-gap range query.
SEED_FORMULAS = [
    "Si", "Ge", "GaAs", "GaN", "SiC", "InP", "InAs", "GaP",
    "ZnO", "ZnS", "CdTe", "InSb", "AlN", "Ga2O3", "SnO2", "TiO2",
]

# Properties we lift into their own nodes (for structured querying)
PROPERTY_UNITS = {
    "band_gap": "eV",
    "formation_energy_per_atom": "eV/atom",
    "energy_above_hull": "eV/atom",
    "density": "g/cm^3",
}


# ----------------------------------------------------------------- fetch
def fetch_materials() -> list[dict]:
    cached = CACHE / "materials.json"
    if cached.exists():
        print("  using cached materials.json")
        return json.loads(cached.read_text(encoding="utf-8"))

    from mp_api.client import MPRester

    fields = [
        "material_id", "formula_pretty", "elements", "symmetry",
        "band_gap", "formation_energy_per_atom", "energy_above_hull",
        "is_stable", "is_metal", "density",
    ]
    out = []
    with MPRester(os.environ["MP_API_KEY"]) as mpr:
        for formula in SEED_FORMULAS:
            docs = mpr.materials.summary.search(formula=formula, fields=fields)
            if not docs:
                print(f"  ! {formula}: no results")
                continue
            # take the most stable polymorph (lowest energy above hull)
            best = min(docs, key=lambda d: (d.energy_above_hull if d.energy_above_hull is not None else 1e9))
            rec = {
                "mp_id": str(best.material_id),
                "formula": best.formula_pretty,
                "elements": [str(e) for e in best.elements],
                "crystal_system": str(best.symmetry.crystal_system) if best.symmetry else "unknown",
                "space_group": best.symmetry.symbol if best.symmetry else "unknown",
                "band_gap": best.band_gap,
                "formation_energy_per_atom": best.formation_energy_per_atom,
                "energy_above_hull": best.energy_above_hull,
                "is_stable": bool(best.is_stable),
                "is_metal": bool(best.is_metal),
                "density": best.density,
            }
            rec["description"] = (
                f"{rec['formula']} — {rec['crystal_system']} {rec['space_group']}, "
                f"band gap {rec['band_gap']:.2f} eV, "
                f"{'stable' if rec['is_stable'] else 'metastable'}, "
                f"{'metallic' if rec['is_metal'] else 'semiconducting/insulating'}."
            )
            out.append(rec)
            print(f"  fetched {rec['formula']} ({rec['mp_id']}): gap {rec['band_gap']:.2f} eV")

    cached.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


# ----------------------------------------------------------------- load
LOAD_MATERIAL = """
MERGE (m:Material {mp_id: $mp_id})
SET m.formula = $formula, m.description = $description,
    m.band_gap = $band_gap, m.formation_energy = $formation_energy_per_atom,
    m.energy_above_hull = $energy_above_hull, m.is_stable = $is_stable,
    m.is_metal = $is_metal, m.density = $density,
    m.crystal_system = $crystal_system, m.space_group = $space_group
WITH m
UNWIND $elements AS sym
  MERGE (e:Element {symbol: sym})
  MERGE (m)-[:CONTAINS]->(e)
WITH m
MERGE (c:CrystalStructure {name: $crystal_system})
MERGE (m)-[:HAS_STRUCTURE]->(c)
"""

LOAD_PROPERTY = """
MATCH (m:Material {mp_id: $mp_id})
MERGE (p:Property {name: $name}) SET p.unit = $unit
MERGE (m)-[r:HAS_PROPERTY]->(p)
SET r.value = $value, r.unit = $unit
"""


def load_neo4j(materials: list[dict]) -> None:
    driver = GraphDatabase.driver(
        os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
        auth=(os.environ.get("NEO4J_USER", "neo4j"), os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session() as s:
        for m in materials:
            s.run(LOAD_MATERIAL, **m)
            for prop, unit in PROPERTY_UNITS.items():
                if m.get(prop) is not None:
                    s.run(LOAD_PROPERTY, mp_id=m["mp_id"], name=prop, value=m[prop], unit=unit)
            print(f"  loaded {m['formula']}")
    driver.close()


# ----------------------------------------------------------------- physics layer
# The interpretation layer: this is YOUR domain knowledge, not MP data.
APPLICATIONS = {
    "transistor_channel": ["band_gap"],       # needs moderate gap, good mobility
    "high_k_dielectric": ["band_gap"],        # needs wide gap
    "power_electronics": ["band_gap"],        # wide-gap materials (GaN, SiC)
    "optoelectronics": ["band_gap"],          # direct-gap materials
}

EFFECTS = {
    "quantum_tunneling": "At sub-few-nm dimensions, carriers tunnel through thin barriers, causing leakage.",
    "leakage_current": "Off-state current that grows as devices scale down; worsened by tunneling.",
    "quantum_confinement": "Below the exciton Bohr radius, band gap widens with decreasing size.",
}

PHYSICS_QUERY = """
// Applications
UNWIND $applications AS app
  MERGE (a:Application {name: app})
// Effects
WITH 1 AS _
UNWIND $effects AS eff
  MERGE (x:PhysicalEffect {name: eff.name}) SET x.note = eff.note

// Rule: wide-gap (>3 eV) stable materials are candidates for power electronics + high-k
WITH 1 AS _
MATCH (m:Material), (a:Application {name:'power_electronics'})
  WHERE m.band_gap > 3.0 AND m.is_stable
MERGE (m)-[:CANDIDATE_FOR]->(a)
WITH 1 AS _
MATCH (m:Material), (a:Application {name:'high_k_dielectric'})
  WHERE m.band_gap > 3.0
MERGE (m)-[:CANDIDATE_FOR]->(a)

// Rule: moderate-gap (0.5-2.5 eV) materials are candidates for transistor channels
WITH 1 AS _
MATCH (m:Material), (a:Application {name:'transistor_channel'})
  WHERE m.band_gap >= 0.5 AND m.band_gap <= 2.5
MERGE (m)-[:CANDIDATE_FOR]->(a)

// Rule: narrow-gap (<0.5 eV) non-metals are leakage/tunneling risks at scale
WITH 1 AS _
MATCH (m:Material), (x:PhysicalEffect {name:'quantum_tunneling'})
  WHERE m.band_gap < 0.5 AND NOT m.is_metal
MERGE (bg:Property {name:'band_gap'})
MERGE (bg)-[:LIMITED_BY]->(x)

// Rule: wide-gap materials mitigate leakage (used as barriers/dielectrics)
WITH 1 AS _
MATCH (m:Material), (x:PhysicalEffect {name:'leakage_current'})
  WHERE m.band_gap > 3.0
MERGE (x)-[:MITIGATED_BY]->(m)
"""


def load_physics() -> None:
    driver = GraphDatabase.driver(
        os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
        auth=(os.environ.get("NEO4J_USER", "neo4j"), os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session() as s:
        s.run(
            PHYSICS_QUERY,
            applications=list(APPLICATIONS.keys()),
            effects=[{"name": k, "note": v} for k, v in EFFECTS.items()],
        )
    driver.close()
    print("  physics interpretation layer added")


# ----------------------------------------------------------------- main
if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all", choices=["all", "fetch", "load", "physics"])
    stage = ap.parse_args().stage

    materials = fetch_materials()
    if stage in ("all", "load"):
        load_neo4j(materials)
    if stage in ("all", "physics"):
        load_physics()
    print("Done \u2726")
