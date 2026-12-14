"""Guarda word-level contra alterações silenciosas entre texto original e revisado."""

from __future__ import annotations

import difflib
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from rules.markdown_utils import strip_yaml_frontmatter
from rules.style_sheet import get_protected_terms

DEFAULT_MAX_LEXICAL_DRIFT = 0.15


@dataclass(slots=True)
class DiffGuardIssue:
    code: str  # PROTECTED_TERM_DRIFT | QUOTE_MUTATED | LEXICAL_DRIFT_EXCEEDED
    severity: str
    message: str
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class DiffGuardReport:
    passed: bool
    lexical_drift_ratio: float
    max_drift_ratio: float
    allow_structural_rewrite: bool
    original_word_count: int
    revised_word_count: int
    issues: List[DiffGuardIssue] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def tokenize_words(text: str, *, lowercase: bool = True) -> List[str]:
    """Tokenizador word-level preservando palavras hifenizadas/apostrofadas."""
    clean = strip_yaml_frontmatter(text)
    if lowercase:
        clean = clean.lower()
    return re.findall(r"\w+(?:[-']\w+)*", clean, flags=re.UNICODE)


def _count_term_occurrences(text: str, term: str) -> int:
    """Conta ocorrências exatas de um termo protegido no texto."""
    if not term:
        return 0
    if re.search(r"^[\w\s'-]+$", term, flags=re.UNICODE) and re.search(r"[A-Za-zÀ-ÿ0-9]", term):
        pattern = r"(?<!\w)" + re.escape(term) + r"(?!\w)"
        return len(re.findall(pattern, text, flags=re.UNICODE))
    return text.count(term)


def _extract_blockquote_blocks(text: str) -> List[str]:
    """Extrai blocos de citação literal Markdown (linhas iniciadas por '>')."""
    clean = strip_yaml_frontmatter(text)
    blocks: List[str] = []
    current: List[str] = []
    for line in clean.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(">"):
            content = stripped[1:].strip()
            current.append(content)
        else:
            if current:
                joined = " ".join(part for part in current if part).strip()
                if joined:
                    blocks.append(joined)
                current = []
    if current:
        joined = " ".join(part for part in current if part).strip()
        if joined:
            blocks.append(joined)
    return blocks


def evaluate_text_diff_guard(
    original_text: str,
    revised_text: str,
    *,
    style_sheet: Optional[Dict[str, Any]] = None,
    max_drift_ratio: float = DEFAULT_MAX_LEXICAL_DRIFT,
    allow_structural_rewrite: bool = False,
) -> DiffGuardReport:
    """Compara original vs revisado (word-level) e bloqueia desvios críticos."""
    issues: List[DiffGuardIssue] = []

    orig_tokens = tokenize_words(original_text, lowercase=True)
    rev_tokens = tokenize_words(revised_text, lowercase=True)
    similarity = (
        1.0
        if not orig_tokens and not rev_tokens
        else difflib.SequenceMatcher(None, orig_tokens, rev_tokens).ratio()
    )
    drift_ratio = round(max(0.0, 1.0 - similarity), 4)

    if drift_ratio > max_drift_ratio and not allow_structural_rewrite:
        issues.append(
            DiffGuardIssue(
                code="LEXICAL_DRIFT_EXCEEDED",
                severity="error",
                message=(
                    f"Drift lexical de {drift_ratio:.1%} excede o limite de "
                    f"{max_drift_ratio:.0%} (use --allow-structural-rewrite para autorizar)."
                ),
                details={
                    "lexical_drift_ratio": drift_ratio,
                    "max_drift_ratio": max_drift_ratio,
                },
            )
        )

    orig_body = strip_yaml_frontmatter(original_text)
    rev_body = strip_yaml_frontmatter(revised_text)
    protected = get_protected_terms(style_sheet or {})

    for category in ("nomes_proprios_protegidos", "glossario_protegido"):
        for term in protected.get(category, []):
            orig_count = _count_term_occurrences(orig_body, term)
            if orig_count == 0:
                continue
            rev_count = _count_term_occurrences(rev_body, term)
            if rev_count < orig_count:
                issues.append(
                    DiffGuardIssue(
                        code="PROTECTED_TERM_DRIFT",
                        severity="error",
                        message=(
                            f"Alteração silenciosa em termo protegido ({category}): "
                            f"'{term}' caiu de {orig_count} para {rev_count} ocorrência(s)."
                        ),
                        details={
                            "category": category,
                            "term": term,
                            "original_count": orig_count,
                            "revised_count": rev_count,
                        },
                    )
                )

    orig_quotes = _extract_blockquote_blocks(original_text)
    rev_quotes = _extract_blockquote_blocks(revised_text)
    rev_quote_pool = list(rev_quotes)
    for idx, quote in enumerate(orig_quotes, start=1):
        if quote in rev_quote_pool:
            rev_quote_pool.remove(quote)
        else:
            issues.append(
                DiffGuardIssue(
                    code="QUOTE_MUTATED",
                    severity="error",
                    message=f"Bloco de citação literal #{idx} foi alterado ou removido: '{quote[:80]}'.",
                    details={"quote_index": idx, "original_quote": quote},
                )
            )

    return DiffGuardReport(
        passed=not issues,
        lexical_drift_ratio=drift_ratio,
        max_drift_ratio=max_drift_ratio,
        allow_structural_rewrite=allow_structural_rewrite,
        original_word_count=len(orig_tokens),
        revised_word_count=len(rev_tokens),
        issues=issues,
    )
