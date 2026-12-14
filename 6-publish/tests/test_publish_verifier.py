"""Testes determinísticos para o Verify Gate da etapa 6-publish."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PUBLISH_DIR = Path(__file__).resolve().parents[1]
if str(PUBLISH_DIR) not in sys.path:
    sys.path.insert(0, str(PUBLISH_DIR))

from main import main as publish_main  # noqa: E402
from publish_verifier import (  # noqa: E402
    ConcordiaRecord,
    HttpResponse,
    PodRecord,
    ReconciliationData,
    verify_publish,
)

VALID_LP_YAML = """\
---
title: Te Encontro no Céu
isbn: 978-65-80303-03-8
preco_venda: 49.90
seller-urls:
  amazon-book: https://amzn.to/4sRbQgS
  umlivro-book: https://loja.umlivro.com.br/te-encontro-no-ceu-7466635/p
  ecclesiae-book: https://livraria.editoracompanhiadejesus.com.br/te-encontro
---
"""

VALID_LP_CEDET_YAML = """\
---
isbn: "9786580303038"
hero-section:
  title: Te Encontro no Céu
seller-urls:
  amazon-book: https://amzn.to/4sRbQgS
  umlivro-book: https://loja.umlivro.com.br/te-encontro-no-ceu-7466635/p
  cedet-book: https://livraria.editoracompanhiadejesus.com.br/te-encontro
---
"""


def _ok_http(url: str) -> HttpResponse:
    return HttpResponse(
        url=url,
        final_url=url,
        status_code=200,
        body="<html><body><h1>Te Encontro no Céu</h1><button>Comprar</button></body></html>",
    )


def _ok_reconciliation(isbn: str) -> ReconciliationData:
    return ReconciliationData(
        concordia=ConcordiaRecord(isbn="9786580303038", status="ativo", preco_venda=49.90),
        pod=PodRecord(isbn="9786580303038", preco_venda=49.90, preco_minimo_pod=35.00),
    )


class TestPublishVerifier(unittest.TestCase):
    def _setup_book(self, root: Path, slug: str, lp_content: str) -> Path:
        book_dir = root / "inputs" / slug
        book_dir.mkdir(parents=True, exist_ok=True)
        (book_dir / "landing_page.yaml").write_text(lp_content, encoding="utf-8")
        return book_dir

    def test_verify_passes_and_emits_receipt_exit_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_book(root, "livro_teste", VALID_LP_YAML)
            exit_code, receipt, receipt_path = verify_publish(
                "livro_teste",
                strict=True,
                repo_root=root,
                http_provider=_ok_http,
                reconciliation_provider=_ok_reconciliation,
            )
            self.assertEqual(exit_code, 0)
            self.assertEqual(receipt["status"], "pass")
            self.assertEqual(receipt["exitCode"], 0)
            self.assertEqual(receipt["editorial"]["stage"], "6-publish")
            self.assertEqual(receipt["editorial"]["bookSlug"], "livro_teste")
            self.assertTrue(all(g["status"] == "pass" for g in receipt["gates"]))
            self.assertTrue(receipt_path.is_file())
            self.assertEqual(receipt_path, root / "outputs" / "livro_teste" / "receipts" / "6_publish.json")
            persisted = json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertEqual(persisted["status"], "pass")

    def test_verify_accepts_cedet_book_and_hero_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_book(root, "livro_cedet", VALID_LP_CEDET_YAML)
            exit_code, receipt, _ = verify_publish(
                "livro_cedet",
                strict=True,
                repo_root=root,
                http_provider=_ok_http,
                reconciliation_provider=_ok_reconciliation,
            )
            self.assertEqual(exit_code, 0)
            self.assertEqual(receipt["status"], "pass")

    def test_verify_fails_exit_2_on_http_404(self) -> None:
        def http_with_404(url: str) -> HttpResponse:
            if "umlivro" in url:
                return HttpResponse(url=url, final_url=url, status_code=404, body="Not Found")
            return _ok_http(url)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_book(root, "livro_404", VALID_LP_YAML)
            exit_code, receipt, _ = verify_publish(
                "livro_404",
                strict=True,
                repo_root=root,
                http_provider=http_with_404,
                reconciliation_provider=_ok_reconciliation,
            )
            self.assertEqual(exit_code, 2)
            self.assertEqual(receipt["status"], "fail")
            gate2 = next(g for g in receipt["gates"] if g["name"] == "channel-http-200")
            self.assertEqual(gate2["status"], "fail")
            self.assertIn("HTTP 404", gate2["detail"])

    def test_verify_fails_exit_2_on_soft_404(self) -> None:
        def http_soft_404(url: str) -> HttpResponse:
            if "editoracompanhiadejesus" in url:
                return HttpResponse(
                    url=url,
                    final_url=url,
                    status_code=200,
                    body="<html><body><h1>Página não encontrada</h1></body></html>",
                )
            return _ok_http(url)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_book(root, "livro_soft404", VALID_LP_YAML)
            exit_code, receipt, _ = verify_publish(
                "livro_soft404",
                strict=True,
                repo_root=root,
                http_provider=http_soft_404,
                reconciliation_provider=_ok_reconciliation,
            )
            self.assertEqual(exit_code, 2)
            gate2 = next(g for g in receipt["gates"] if g["name"] == "channel-http-200")
            self.assertEqual(gate2["status"], "fail")
            self.assertIn("soft-404", gate2["detail"])

    def test_verify_fails_exit_2_on_broken_yaml(self) -> None:
        broken_yaml = "---\ntitle: [unclosed\n---\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_book(root, "livro_yaml_quebrado", broken_yaml)
            exit_code, receipt, _ = verify_publish(
                "livro_yaml_quebrado",
                strict=True,
                repo_root=root,
                http_provider=_ok_http,
                reconciliation_provider=_ok_reconciliation,
            )
            self.assertEqual(exit_code, 2)
            gate1 = next(g for g in receipt["gates"] if g["name"] == "lp-yaml-schema")
            self.assertEqual(gate1["status"], "fail")
            self.assertIn("YAML inválido", gate1["detail"])

    def test_verify_fails_exit_2_on_concordia_price_divergence(self) -> None:
        def divergent_reconciliation(isbn: str) -> ReconciliationData:
            return ReconciliationData(
                concordia=ConcordiaRecord(isbn="9786580303038", status="ativo", preco_venda=59.90),
                pod=PodRecord(isbn="9786580303038", preco_venda=49.90, preco_minimo_pod=35.00),
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_book(root, "livro_preco", VALID_LP_YAML)
            exit_code, receipt, _ = verify_publish(
                "livro_preco",
                strict=True,
                repo_root=root,
                http_provider=_ok_http,
                reconciliation_provider=divergent_reconciliation,
            )
            self.assertEqual(exit_code, 2)
            gate3 = next(g for g in receipt["gates"] if g["name"] == "concordia-reconciliation")
            self.assertEqual(gate3["status"], "fail")
            self.assertIn("divergência", gate3["detail"])

    def test_cli_verify_strict_returns_exit_2_when_lp_missing(self) -> None:
        import shutil
        from publish_verifier import REPO_ROOT

        with tempfile.TemporaryDirectory() as tmp:
            book_dir = Path(tmp) / "livro_inexistente"
            book_dir.mkdir(parents=True, exist_ok=True)
            try:
                code = publish_main(["verify", "--book-dir", str(book_dir), "--strict"])
                self.assertEqual(code, 2)
            finally:
                shutil.rmtree(REPO_ROOT / "outputs" / "livro_inexistente", ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
