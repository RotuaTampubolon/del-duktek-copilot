from del_duktek_copilot.knowledge_base.evaluation import EvaluationQuery
from del_duktek_copilot.knowledge_base.hybrid_eval import evaluate_pair, to_markdown
from del_duktek_copilot.knowledge_base.hybrid_search import Chunk, SearchOutcome


def hit(doc):
    return Chunk(f"{doc}-p001-c0001", doc, doc, 1, "t", 0.9)


class Stub:
    """Retriever palsu: peta query -> (daftar dokumen, diterima)."""

    def __init__(self, table):
        self.table = table

    def search(self, query, k=5):
        docs, accepted = self.table[query]
        return SearchOutcome([hit(d) for d in docs] if accepted else [], accepted, 0.9, 1.0, "stub")


QUERIES = [
    EvaluationQuery("q1", "pc", frozenset({"pc"})),
    EvaluationQuery("q2", "net", frozenset({"net"})),
    EvaluationQuery("o1", "rendang", frozenset(), out_of_domain=True),
]


def test_metrics_separate_ranking_from_gate_and_report_false_rejection():
    dense_rank = Stub({"pc": (["net", "bak"], True), "net": (["net"], True), "rendang": ([], True)})
    dense_gate = Stub({"pc": ([], False), "net": (["net"], True), "rendang": (["bak"], True)})   # menolak in-domain, meloloskan OOD
    hyb_rank = Stub({"pc": (["pc", "net"], True), "net": (["net"], True), "rendang": ([], True)})
    hyb_gate = Stub({"pc": (["pc"], True), "net": (["net"], True), "rendang": ([], False)})
    r = evaluate_pair(QUERIES, {"dense": (dense_rank, dense_gate), "hibrida": (hyb_rank, hyb_gate)}, k=5)
    d, h = r["systems"]["dense"], r["systems"]["hibrida"]
    assert d["recall_at_5"] == 0.5 and h["recall_at_5"] == 1.0
    assert d["mrr_at_5"] == 0.5 and h["mrr_at_5"] == 1.0
    assert d["false_rejection_rate"] == 0.5 and h["false_rejection_rate"] == 0.0
    assert d["ood_rejection_rate"] == 0.0 and h["ood_rejection_rate"] == 1.0
    md = to_markdown(r)
    assert "| dense | 0.500" in md and "| hibrida | 1.000" in md
