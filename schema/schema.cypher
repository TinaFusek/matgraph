// ============================================================
// MatGraph — Semiconductor Materials Knowledge Graph
// Data: Materials Project (CC-BY 4.0)
// ============================================================

// --- Constraints ---
CREATE CONSTRAINT material_id IF NOT EXISTS
FOR (m:Material) REQUIRE m.mp_id IS UNIQUE;

CREATE CONSTRAINT element_symbol IF NOT EXISTS
FOR (e:Element) REQUIRE e.symbol IS UNIQUE;

CREATE CONSTRAINT property_name IF NOT EXISTS
FOR (p:Property) REQUIRE p.name IS UNIQUE;

CREATE CONSTRAINT structure_id IF NOT EXISTS
FOR (c:CrystalStructure) REQUIRE c.name IS UNIQUE;

CREATE CONSTRAINT application_name IF NOT EXISTS
FOR (a:Application) REQUIRE a.name IS UNIQUE;

CREATE CONSTRAINT effect_name IF NOT EXISTS
FOR (x:PhysicalEffect) REQUIRE x.name IS UNIQUE;

// --- Vector index (for semantic search over material descriptions) ---
CREATE VECTOR INDEX material_desc IF NOT EXISTS
FOR (m:Material) ON (m.embedding)
OPTIONS { indexConfig: {
  `vector.dimensions`: 1536,
  `vector.similarity_function`: 'cosine'
}};

// --- Full-text index (keyword search) ---
CREATE FULLTEXT INDEX material_text IF NOT EXISTS
FOR (m:Material) ON EACH [m.formula, m.description];

// ============================================================
// Node types
// ------------------------------------------------------------
// (:Material {mp_id, formula, description, band_gap, formation_energy,
//             energy_above_hull, is_stable, is_metal, symmetry, density, embedding})
// (:Element {symbol, name, group})
// (:Property {name, unit})          band_gap | formation_energy | effective_mass | ...
// (:CrystalStructure {name})        crystal system / space group family
// (:Application {name})             transistor_channel | high_k_dielectric | ...
// (:PhysicalEffect {name, note})    quantum_tunneling | leakage | quantum_confinement
//
// Relationships
// ------------------------------------------------------------
// (Material)-[:CONTAINS]->(Element)
// (Material)-[:HAS_STRUCTURE]->(CrystalStructure)
// (Material)-[:HAS_PROPERTY {value, unit}]->(Property)
// (Material)-[:CANDIDATE_FOR]->(Application)
// (Application)-[:REQUIRES]->(Property)
// (Property)-[:LIMITED_BY]->(PhysicalEffect)
// (PhysicalEffect)-[:MITIGATED_BY]->(Material)
//
// The Application / PhysicalEffect layer is the *interpretation* layer:
// Materials Project gives the numbers; the physics of why a material fits
// (or fails) at nanoscale is modelled here.
// ============================================================
