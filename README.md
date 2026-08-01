# MatGraph

**Semiconductor materials, queried by property and device fit — with the reasoning path made visible, and graded by how much to trust it.**

MatGraph is a GraphRAG assistant over semiconductor materials data. Instead of a flat property lookup, materials, their properties, elements, crystal structures, applications, and the physical effects that limit them at nanoscale are all nodes in a knowledge graph — queried in plain language, with every answer showing the exact path it walked.

Sister project to [Aurora Compliance](../aurora-compliance): same GraphRAG architecture, a different domain and dataset.

---

## What it does

> "Which stable materials have a band gap between 1 and 2 eV?"
> "Why does leakage worsen as devices scale to 2 nm?"

Traverses the graph — materials linked to properties, applications, and the physical effects (tunneling, leakage, confinement) that explain *why* a material fits or fails — and answers with citations and physics-aware caveats (e.g. that DFT systematically underestimates band gaps).

**Two things this adds beyond a standard property lookup:**

**Provenance-graded edges.** Every edge carries where it came from. Measured DFT properties render solid and bright; relationships derived from the interpretation layer (which application a material suits, which effect limits it) render dimmer and dashed. The graph shows not just the reasoning path, but how much to trust each step of it.

**"Why it matters."** Click any node and a panel explains it through everyday technology — why USB memory works and eventually fails, how a wide-gap material shrinks a phone charger, why the same atoms make graphite or diamond. The expert graph and the plain-language explanation live in the same interface.

---

## How it works

```
Materials Project (public DFT data, CC-BY 4.0)
        │  mp-api client → band gap, formation energy, structure, stability
        ▼
   Knowledge graph (Neo4j)
        │  Material · Property · Element · CrystalStructure
        │  Application · PhysicalEffect — provenance-tagged edges
        ▼
  Physics interpretation layer
        │  rules linking materials to applications and limiting effects
        │  (this layer is domain judgment, not raw data)
        ▼
  Routing agent (Haiku) → hybrid retrieval (traversal + vector)
        ▼
  Answer synthesis (Sonnet) — cited, with a DFT-underestimation caveat
        ▼
  Reasoning path rendered with confidence-graded edges (D3.js)
```

**Stack:** Neo4j (property graph + native vector index + full-text), FastAPI, Claude (routing and synthesis), D3.js for the graph.

---

## Design decisions

**The interpretation layer is the point.** Materials Project gives numbers — band gap, formation energy, stability. *Why* a material suits a transistor channel or fails at 2 nm because of quantum tunneling is domain judgment, encoded here as an explicit graph layer (`Application`, `PhysicalEffect` nodes) rather than left implicit in a language model's output.

**Confidence is a first-class property of an edge, not an afterthought.** A measured fact and a derived rule can both be structurally valid in the graph while deserving different trust. Provenance grading makes that difference visible instead of flattening it.

**Same engine, new domain.** The retrieval router, hybrid search, and D3 visualization carry over from Aurora Compliance almost unchanged — only the schema and data source changed. Building a second app this way took a fraction of the time the first one did.

---

## What building it taught me

**Public databases answer "what," not "why."** Materials Project will tell you silicon's band gap is 1.12 eV. It won't tell you *why* that number matters for a given device — that required an explicit interpretation layer, built by hand, not extracted from data.

**DFT has a known, systematic bias.** Standard DFT functionals underestimate band gaps (GaN comes back near 1.7 eV in the data where the real value is closer to 3.4 eV). Any answer built on this data needs that caveat surfaced, not buried.

**Concept-level questions need their own retrieval path.** A question like "candidates for a transistor channel" names no material, so a text search over materials alone finds nothing. Applications and physical effects need to be searchable as entry points in their own right.

---

## Roadmap

- Own DFT calculations (Quantum ESPRESSO) for properties the public database doesn't have — density of states, van Hove singularities, thin-film confinement — tagged with `provenance: own_qe` alongside the Materials Project data.
- Additional node types for domains beyond electronics: `BioConstraint`, `DegradationMode`, `SynthesisRoute` — relevant for neuromorphic and biomedical materials, where a material can be electronically excellent and fail on a completely different axis.
- `COMPETES_WITH` edges for direct material trade-off comparisons ("GaN vs. SiC for power: GaN wins on frequency, SiC on temperature").

---

<img width="1135" height="432" alt="image (16)" src="https://github.com/user-attachments/assets/fa2347c8-a2e4-4891-aa67-8ab8b6220de3" />
<img width="420" height="528" alt="image (15)" src="https://github.com/user-attachments/assets/0b153a82-0f23-4a70-9a3b-8d537966c492" />
<img width="1240" height="1541" alt="image (14)" src="https://github.com/user-attachments/assets/f467a4ad-0908-4868-b10f-6bd183d1e962" />

## Notes

Research/informational tool, not engineering guidance. Data © [Materials Project](https://materialsproject.org) contributors, licensed CC-BY 4.0 — only a curated subset is used, presented with attribution.

*Built as a personal project to learn GraphRAG end-to-end, and to see how far the same architecture travels across domains.*
