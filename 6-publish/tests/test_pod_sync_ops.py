import sys
import unittest
from pathlib import Path

PUBLISH_DIR = Path(__file__).resolve().parents[1]
if str(PUBLISH_DIR) not in sys.path:
    sys.path.insert(0, str(PUBLISH_DIR))

from pod_sync_ops import (  # noqa: E402
    is_bw_using_plana,
    plan_bw_paper_sync,
    plan_price_sync,
    plan_synopsis_sync,
    validate_catalog_rules,
)


class TestPodSyncOps(unittest.TestCase):
    def test_is_bw_using_plana_only_flags_100_pct_bw(self) -> None:
        self.assertTrue(is_bw_using_plana({"paginas_pb": 120, "paginas_cor": 0, "papel_miolo": "Plana Pólen"}))
        self.assertFalse(is_bw_using_plana({"paginas_pb": 100, "paginas_cor": 20, "papel_miolo": "Plana Pólen"}))
        self.assertFalse(is_bw_using_plana({"paginas_pb": 120, "paginas_cor": 0, "papel_miolo": "Pólen"}))

    def test_plan_price_sync_targets_max_of_concordia_and_pod_min(self) -> None:
        rows = [
            {
                "idRepositorio": 1,
                "isbn": "9786580303045",
                "nome": "Livro A",
                "preco_concordia": 50.0,
                "preco_pod": 39.9,
                "preco_minimo_oficial_pod": 43.9,
                "flags": ["BELOW_POD_MIN"],
            },
            {
                "idRepositorio": 2,
                "isbn": "9786580303052",
                "nome": "Livro B",
                "preco_concordia": 60.0,
                "preco_pod": 60.0,
                "preco_minimo_oficial_pod": 50.0,
                "flags": ["OK"],
            },
        ]
        changes = plan_price_sync(rows)
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["after"], 50.0)

    def test_plan_bw_paper_and_synopsis_sync(self) -> None:
        rows = [
            {
                "idRepositorio": 10,
                "uuid": "u-10",
                "isbn": "9786599037894",
                "nome": "Mateus",
                "paginas_pb": 144,
                "paginas_cor": 0,
                "papel_miolo": "Plana Polen",
                "flags": ["OK"],
            }
        ]
        paper_changes = plan_bw_paper_sync(rows)
        self.assertEqual(len(paper_changes), 1)
        self.assertEqual(paper_changes[0]["after"], "Pólen")

        syn_changes = plan_synopsis_sync(rows, {"u-10": "Nova sinopse"}, {10: ""})
        self.assertEqual(len(syn_changes), 1)
        self.assertEqual(syn_changes[0]["full_after"], "Nova sinopse")

        summary = validate_catalog_rules({"summary": {"matched_count": 1}, "matched": rows})
        self.assertEqual(summary["counts"]["bw_using_plana"], 1)


if __name__ == "__main__":
    unittest.main()
