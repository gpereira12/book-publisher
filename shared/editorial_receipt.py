"""Emissor de verification-receipt.json (Schema 1.0.0) para o pipeline editorial."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

SCHEMA_VERSION = "1.0.0"
PROJECT_ID = "livros"
MODE = "editorial"
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_ZERO_SHA = "0" * 40


@dataclass(frozen=True, slots=True)
class GateResult:
    name: str
    status: Literal["pass", "fail"]
    detail: str
    duration_ms: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "durationMs": max(0, int(self.duration_ms)),
        }


def get_git_state(target_dir: Path) -> tuple[str, bool]:
    """Retorna (gitHeadSha 40-char, gitDirty) para o repositório em target_dir."""
    sha = _ZERO_SHA
    dirty = False
    try:
        head_proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(target_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        candidate = head_proc.stdout.strip().lower()
        if head_proc.returncode == 0 and _SHA40_RE.match(candidate):
            sha = candidate

        status_proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(target_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        if status_proc.returncode == 0:
            dirty = bool(status_proc.stdout.strip())
    except OSError:
        pass
    return sha, dirty


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_editorial_receipt(
    *,
    target_dir: Path,
    strict: bool,
    status: Literal["pass", "fail"],
    exit_code: int,
    duration_ms: int,
    gates: list[GateResult],
    book_slug: str | None = None,
    stage: str = "doctor",
    generated_at: str | None = None,
) -> dict[str, object]:
    """Constrói o payload de verification-receipt.json conforme Schema 1.0.0."""
    resolved_target = target_dir.resolve()
    git_head_sha, git_dirty = get_git_state(resolved_target)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "projectId": PROJECT_ID,
        "targetDir": str(resolved_target),
        "mode": MODE,
        "overlayDir": None,
        "gitHeadSha": git_head_sha,
        "gitDirty": git_dirty,
        "strict": strict,
        "status": status,
        "exitCode": exit_code,
        "generatedAt": generated_at or utc_now_iso(),
        "durationMs": max(0, int(duration_ms)),
        "gates": [gate.to_dict() for gate in gates],
        "editorial": {
            "bookSlug": book_slug,
            "stage": stage,
        },
    }


def write_editorial_receipt(receipt: dict[str, object], output_path: Path) -> Path:
    """Persiste o receipt JSON em output_path, criando diretórios pai se necessário."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return output_path
