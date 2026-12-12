"""Evaluasi ablasi: dense saja (desain M3) vs hibrida (dense + BM25 + gerbang dua syarat).

Dua kelompok metrik dipisahkan agar tidak tercampur:
- PERINGKAT (query in-domain, retriever tanpa gerbang): recall@k dan MRR pada level dokumen.
- GERBANG (semua query, retriever dengan gerbang): penerimaan in-domain dan penolakan OOD.
  ``false_rejection_rate`` (in-domain yang ditolak) tidak dilaporkan pada M3 dan wajib dilaporkan,
  karena ambang yang menolak segalanya akan tampak sempurna pada metrik penolakan saja.

Peringatan metodologi: parameter gerbang dikalibrasi pada set yang sama dengan evaluasi bila Anda tidak
memisahkan set kalibrasi dan set uji (``--calibration-queries`` vs ``--queries``). Laporkan keterbatasan itu.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .evaluation import EvaluationQuery, load_queries, recall_at_k, reciprocal_rank_at_k


def _doc_ids(hits: Sequence[Any]) -> list[str]:
    seen: list[str] = []
    for hit in hits:
        if hit.document_id not in seen:
            seen.append(hit.document_id)
    return seen


def evaluate_pair(
    queries: Sequence[EvaluationQuery],
    systems: dict[str, tuple[Any, Any]],
    *,
    k: int = 5,
) -> dict[str, Any]:
    """``systems``: nama -> (retriever_tanpa_gerbang, retriever_dengan_gerbang)."""
    in_domain = [q for q in queries if not q.out_of_domain]
    ood = [q for q in queries if q.out_of_domain]
    report: dict[str, Any] = {"k": k, "n_in_domain": len(in_domain), "n_ood": len(ood), "systems": {}}
    for name, (ranker, gated) in systems.items():
        per_query = []
        recalls, rrs = [], []
        for q in in_domain:
            ranked = _doc_ids(ranker.search(q.query, k).hits)
            recalls.append(recall_at_k(ranked, q.expected_document_ids, k))
            rrs.append(reciprocal_rank_at_k(ranked, q.expected_document_ids, k))
            per_query.append({"query_id": q.query_id, "ood": False, "ranked_documents": ranked})
        accepted_in = rejected_ood = 0
        for q in in_domain:
            out = gated.search(q.query, k)
            accepted_in += out.accepted
            per_query.append({"query_id": q.query_id, "gate": "diterima" if out.accepted else "ditolak",
                              "top_similarity": out.top_similarity, "lexical_max": out.lexical_max, "reason": out.reason})
        for q in ood:
            out = gated.search(q.query, k)
            rejected_ood += not out.accepted
            per_query.append({"query_id": q.query_id, "ood": True, "gate": "diterima" if out.accepted else "ditolak",
                              "top_similarity": out.top_similarity, "lexical_max": out.lexical_max, "reason": out.reason})
        report["systems"][name] = {
            f"recall_at_{k}": sum(recalls) / len(recalls) if recalls else None,
            f"mrr_at_{k}": sum(rrs) / len(rrs) if rrs else None,
            "in_domain_acceptance": accepted_in / len(in_domain) if in_domain else None,
            "false_rejection_rate": 1 - accepted_in / len(in_domain) if in_domain else None,
            "ood_rejection_rate": rejected_ood / len(ood) if ood else None,
            "per_query": per_query,
        }
    return report


def to_markdown(report: dict[str, Any]) -> str:
    k = report["k"]
    lines = [f"Query in-domain: {report['n_in_domain']}; OOD: {report['n_ood']}.", "",
             f"| Sistem | Recall@{k} | MRR@{k} | In-domain diterima | False rejection | OOD ditolak |", "|---|---|---|---|---|---|"]
    fmt = lambda v: "-" if v is None else f"{v:.3f}"  # noqa: E731
    for name, m in report["systems"].items():
        lines.append(f"| {name} | {fmt(m[f'recall_at_{k}'])} | {fmt(m[f'mrr_at_{k}'])} | {fmt(m['in_domain_acceptance'])} | "
                     f"{fmt(m['false_rejection_rate'])} | {fmt(m['ood_rejection_rate'])} |")
    return "\n".join(lines)


def main() -> None:
    from ..agent.factory import build_retriever, make_query_encoder

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--storage", type=Path, required=True)
    p.add_argument("--chunks", type=Path, default=Path("data/processed/corpus_chunks.jsonl"))
    p.add_argument("--queries", type=Path, required=True)
    p.add_argument("--model", default="intfloat/multilingual-e5-large")
    p.add_argument("--collection", default="duktek-corpus")
    p.add_argument("--min-similarity", type=float, default=0.8171)
    p.add_argument("--k", type=int, default=5)
    p.add_argument("--device", default=None)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()

    encode = make_query_encoder(a.model, a.device)
    common = dict(chunks_path=a.chunks, model_name=a.model, collection_name=a.collection, encode=encode)
    systems = {
        "dense saja (M3)": (
            build_retriever(a.storage, min_similarity=-1.0, hybrid=False, **common),
            build_retriever(a.storage, min_similarity=a.min_similarity, hybrid=False, **common),
        ),
        "hibrida (M4)": (
            build_retriever(a.storage, min_similarity=-1.0, min_lexical=-1.0, **common),
            build_retriever(a.storage, min_similarity=a.min_similarity, **common),
        ),
    }
    report = evaluate_pair(load_queries(a.queries), systems, k=a.k)
    report["model"], report["min_similarity"] = a.model, a.min_similarity
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(to_markdown(report))


if __name__ == "__main__":
    main()
