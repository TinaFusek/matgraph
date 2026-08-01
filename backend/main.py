"""
MatGraph — FastAPI backend.

GraphRAG over semiconductor materials, same router pattern as Aurora Compliance:
  * TRAVERSAL — structured Cypher (property ranges, applications, effects)
  * VECTOR    — semantic search over material descriptions
  * HYBRID    — both

Endpoints:
  POST /ask               {question}          → answer + cited materials + subgraph
  GET  /graph/material/{mp_id}                → neighbourhood subgraph
  GET  /health
"""

import json as _json
import os
from contextlib import asynccontextmanager

import anthropic
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from neo4j import GraphDatabase
from pydantic import BaseModel

load_dotenv()

driver = None
llm = anthropic.Anthropic()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global driver
    driver = GraphDatabase.driver(
        os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
        auth=(os.environ.get("NEO4J_USER", "neo4j"), os.environ["NEO4J_PASSWORD"]),
    )
    yield
    driver.close()


app = FastAPI(title="MatGraph", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class Ask(BaseModel):
    question: str
    lang: str = "en"


# ----------------------------------------------------------------- routing
ROUTER_PROMPT = """Classify this semiconductor-materials question into one retrieval strategy,
and if not in English, translate it to English for retrieval.
Reply ONLY valid JSON: {{"strategy": "TRAVERSAL|VECTOR|HYBRID", "query_en": "..."}}

TRAVERSAL — property ranges, applications, physical effects, or relationships
            ("materials with band gap 1-2 eV", "what mitigates leakage", "candidates for high-k").
VECTOR    — open/descriptive questions about a material.
HYBRID    — mixes both.

Question: {q}"""


def route(question: str) -> tuple[str, str]:
    msg = llm.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=200,
        messages=[{"role": "user", "content": ROUTER_PROMPT.format(q=question)}],
    )
    raw = msg.content[0].text.strip().removeprefix("```json").removesuffix("```").strip()
    try:
        j = _json.loads(raw)
        strategy = j.get("strategy", "HYBRID").upper()
        query_en = j.get("query_en") or question
    except _json.JSONDecodeError:
        strategy, query_en = "HYBRID", question
    if strategy not in ("TRAVERSAL", "VECTOR", "HYBRID"):
        strategy = "HYBRID"
    return strategy, query_en


# ----------------------------------------------------------------- retrieval
TRAVERSAL_QUERY = """
CALL db.index.fulltext.queryNodes('material_text', $q) YIELD node AS m, score
WITH m, score ORDER BY score DESC LIMIT 6
OPTIONAL MATCH (m)-[:CANDIDATE_FOR]->(a:Application)
OPTIONAL MATCH (m)-[:HAS_STRUCTURE]->(c:CrystalStructure)
OPTIONAL MATCH (m)-[:CONTAINS]->(e:Element)
RETURN m.mp_id AS mp_id, m.formula AS formula, m.band_gap AS band_gap,
       m.is_stable AS is_stable, m.is_metal AS is_metal,
       m.crystal_system AS crystal_system, m.energy_above_hull AS e_hull,
       collect(DISTINCT a.name) AS applications,
       collect(DISTINCT e.symbol) AS elements
"""

# For questions about physical effects or applications (not material names),
# fulltext over material text finds nothing — so we also match effects/applications directly.
EFFECT_QUERY = """
MATCH (x:PhysicalEffect)
WHERE toLower(x.name) CONTAINS toLower($term) OR toLower(x.note) CONTAINS toLower($term)
OPTIONAL MATCH (x)-[:MITIGATED_BY]->(m:Material)
OPTIONAL MATCH (p:Property)-[:LIMITED_BY]->(x)
RETURN x.name AS effect, x.note AS note,
       collect(DISTINCT m.formula) AS mitigators,
       collect(DISTINCT p.name) AS limited_properties
"""

APPLICATION_QUERY = """
MATCH (a:Application)
WHERE toLower(a.name) CONTAINS toLower($term)
OPTIONAL MATCH (m:Material)-[:CANDIDATE_FOR]->(a)
RETURN a.name AS application, collect(DISTINCT m.formula) AS candidates
"""

VECTOR_QUERY = """
CALL db.index.vector.queryNodes('material_desc', 6, $embedding)
YIELD node AS m, score
RETURN m.mp_id AS mp_id, m.formula AS formula, m.description AS description, score
"""


def embed(text: str) -> list[float]:
    from openai import OpenAI

    return OpenAI().embeddings.create(model="text-embedding-3-small", input=[text]).data[0].embedding


def _edge_confidence(rel_type: str) -> str:
    """Confidence tier per edge, mirroring how the knowledge was obtained.
    hard  = measured/computed fact from Materials Project (DFT)
    rule  = derived by our interpretation layer (band-gap rules)
    soft  = semantic / weaker association
    """
    HARD = {"HAS_PROPERTY", "CONTAINS", "HAS_STRUCTURE"}
    RULE = {"CANDIDATE_FOR", "LIMITED_BY", "MITIGATED_BY"}
    if rel_type in HARD:
        return "hard"
    if rel_type in RULE:
        return "rule"
    return "soft"


def get_subgraph(mp_ids: list[str], max_nodes: int = 20) -> dict:
    q = """
    MATCH (m:Material) WHERE m.mp_id IN $ids
    OPTIONAL MATCH p1 = (m)-[:HAS_PROPERTY|CANDIDATE_FOR|HAS_STRUCTURE|CONTAINS]->(x)
    OPTIONAL MATCH p2 = (m)<-[:MITIGATED_BY]-(:PhysicalEffect)
    WITH m, (collect(p1)[..10] + collect(p2)[..3]) AS paths
    RETURN m, paths
    """
    nodes, links, seen = [], [], set()

    def add(node):
        nid = node.element_id
        if nid not in seen:
            seen.add(nid)
            label = list(node.labels)[0]
            props = dict(node)
            name = props.get("formula") or props.get("name") or props.get("symbol") \
                or props.get("mp_id") or "?"
            nodes.append({"id": nid, "label": label, "name": str(name)[:40]})
        return nid

    with driver.session() as s:
        for rec in s.run(q, ids=mp_ids):
            add(rec["m"])
            for path in rec["paths"]:
                if len(seen) >= max_nodes:
                    break
                for rel in path.relationships:
                    a, b = add(rel.start_node), add(rel.end_node)
                    links.append({
                        "source": a, "target": b, "type": rel.type,
                        "confidence": _edge_confidence(rel.type),
                    })
    return {"nodes": nodes, "links": links}


# ----------------------------------------------------------------- answer
ANSWER_PROMPT = """You are MatGraph, an assistant over a knowledge graph of semiconductor materials
(data from the Materials Project). Answer using ONLY the graph context below. Cite material formulas
inline like [GaN]. Keep formatting light: short paragraphs and simple "- " bullets; no headings, no tables.
{lang_line}Note relevant caveats briefly (e.g. DFT tends to underestimate band gaps) when they matter.
This is a research/informational tool.

QUESTION: {question}

GRAPH CONTEXT:
{context}"""


@app.post("/ask")
def ask(body: Ask):
    strategy, query_en = route(body.question)
    context_parts, mp_ids = [], []

    with driver.session() as s:
        if strategy in ("TRAVERSAL", "HYBRID"):
            for rec in s.run(TRAVERSAL_QUERY, q=query_en):
                mp_ids.append(rec["mp_id"])
                context_parts.append(
                    f"{rec['formula']} (mp_id {rec['mp_id']}): band gap {rec['band_gap']} eV, "
                    f"{'stable' if rec['is_stable'] else 'metastable'}, "
                    f"{'metallic' if rec['is_metal'] else 'non-metal'}, "
                    f"{rec['crystal_system']}, elements {rec['elements']}, "
                    f"applications {rec['applications']}, energy_above_hull {rec['e_hull']}"
                )

            # Concept-level entry points: applications and physical effects.
            # These catch questions like "transistor channel candidates" or
            # "why leakage at 2 nm", which name no material and so miss the fulltext.
            ql = query_en.lower()
            APP_TERMS = {
                "transistor": "transistor_channel", "channel": "transistor_channel",
                "power": "power_electronics", "high-k": "high_k_dielectric",
                "high k": "high_k_dielectric", "dielectric": "high_k_dielectric",
                "optoelectronic": "optoelectronics",
            }
            EFFECT_TERMS = {
                "leak": "leakage", "tunnel": "tunneling", "2 nm": "tunneling",
                "confine": "confinement", "scal": "leakage",
            }
            for kw, term in APP_TERMS.items():
                if kw in ql:
                    for rec in s.run(APPLICATION_QUERY, term=term):
                        if rec["candidates"]:
                            context_parts.append(
                                f"Application '{rec['application']}' — candidate materials: {rec['candidates']}"
                            )
                            for f in rec["candidates"]:
                                r2 = s.run("MATCH (m:Material {formula:$f}) RETURN m.mp_id AS id", f=f).single()
                                if r2 and r2["id"] not in mp_ids:
                                    mp_ids.append(r2["id"])
                    break
            for kw, term in EFFECT_TERMS.items():
                if kw in ql:
                    for rec in s.run(EFFECT_QUERY, term=term):
                        context_parts.append(
                            f"Physical effect '{rec['effect']}': {rec['note']} "
                            f"Limited properties: {rec['limited_properties']}. "
                            f"Mitigated by materials: {rec['mitigators']}"
                        )
                        for f in rec["mitigators"]:
                            r2 = s.run("MATCH (m:Material {formula:$f}) RETURN m.mp_id AS id", f=f).single()
                            if r2 and r2["id"] not in mp_ids:
                                mp_ids.append(r2["id"])
                    break

        if strategy in ("VECTOR", "HYBRID"):
            emb = embed(query_en)
            for rec in s.run(VECTOR_QUERY, embedding=emb):
                if rec["mp_id"] not in mp_ids:
                    mp_ids.append(rec["mp_id"])
                context_parts.append(f"{rec['formula']}: {rec['description']}")

    msg = llm.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1200,
        messages=[{
            "role": "user",
            "content": ANSWER_PROMPT.format(
                lang_line="ANSWER IN SLOVAK. Keep material formulas and units as-is.\n" if body.lang == "sk" else "",
                question=body.question,
                context="\n\n".join(context_parts) or "(no matches)",
            ),
        }],
    )

    return {
        "strategy": strategy,
        "answer": msg.content[0].text,
        "subgraph": get_subgraph(mp_ids[:4]),
    }


@app.get("/graph/material/{mp_id}")
def material_graph(mp_id: str):
    return get_subgraph([mp_id])


@app.get("/health")
def health():
    with driver.session() as s:
        count = s.run("MATCH (m:Material) RETURN count(m) AS c").single()["c"]
    return {"status": "ok", "materials": count}


# ---- serve frontend from same server ----
from pathlib import Path

from fastapi.staticfiles import StaticFiles

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")


if __name__ == "__main__":
    import threading
    import webbrowser

    import uvicorn

    threading.Timer(1.2, lambda: webbrowser.open("http://127.0.0.1:8000")).start()
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
