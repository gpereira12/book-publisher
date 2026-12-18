"""Cliente Playwright headless para o Portal PoD (portal.umlivro.com.br)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple

POD_LOGIN_URL = "https://portal.umlivro.com.br/login"
POD_HOME_URL = "https://portal.umlivro.com.br/"
DEFAULT_ENV_PATH = Path(__file__).resolve().parent / ".env.local"


def parse_env_file(env_path: Path) -> Dict[str, str]:
    """Lê pares KEY=VALUE de um arquivo .env sem modificar `os.environ`."""
    values: Dict[str, str] = {}
    if env_path.is_file():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def load_pod_credentials(
    env_path: Path | str | None = None,
    *,
    allow_env_fallback: bool | None = None,
) -> Tuple[str, str]:
    """Lê UMLIVRO_PORTAL_USER e UMLIVRO_PORTAL_PASSWORD de `env_path` (sem clobber em `os.environ`).

    Quando um `env_path` explícito (diferente de `.env.local` padrão) é informado,
    não faz fallback silencioso para `os.environ` a menos que `allow_env_fallback=True`.
    """
    resolved_path = DEFAULT_ENV_PATH if env_path is None else Path(env_path).expanduser()
    is_default = resolved_path.resolve() == DEFAULT_ENV_PATH.resolve()
    use_env_fallback = (is_default if allow_env_fallback is None else allow_env_fallback)

    values = parse_env_file(resolved_path)
    user = values.get("UMLIVRO_PORTAL_USER", "")
    pwd = values.get("UMLIVRO_PORTAL_PASSWORD", "")
    if use_env_fallback:
        user = user or os.environ.get("UMLIVRO_PORTAL_USER", "")
        pwd = pwd or os.environ.get("UMLIVRO_PORTAL_PASSWORD", "")

    user = user.strip()
    pwd = pwd.strip()
    if not user or not pwd:
        raise ValueError(
            f"Preencha UMLIVRO_PORTAL_USER e UMLIVRO_PORTAL_PASSWORD em {resolved_path}"
        )
    return user, pwd


def login_pod_session(page: Any, username: str, password: str) -> bool:
    """Autentica no Portal UmLivro (Spring Security + CSRF) na sessão atual."""
    page.goto(POD_LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
    page.locator('input[name="username"]').fill(username)
    page.locator('input[name="password"]').fill(password)

    submit = page.locator('button[type="submit"], input[type="submit"]').first
    if submit.count() > 0:
        submit.click()
    else:
        page.locator('input[name="password"]').press("Enter")

    page.wait_for_load_state("networkidle", timeout=30000)
    page.wait_for_timeout(2000)
    body_text = (page.inner_text("body") or "").upper()
    return "/login" not in page.url and "FAÇA SEU LOGIN" not in body_text


def inspect_pod_portal(
    env_path: Path | str | None,
    output_path: Path,
    browsers_dir: Path | None = None,
) -> int:
    """Faz login headless no Portal PoD e mapeia rotas/menus/APIs iniciais."""
    if browsers_dir and browsers_dir.is_dir() and "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)

    from playwright.sync_api import sync_playwright

    username, password = load_pod_credentials(env_path)
    xhr_urls: List[Dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.on(
            "response",
            lambda r: xhr_urls.append({"status": r.status, "url": r.url})
            if ("api" in r.url or "json" in (r.headers.get("content-type") or ""))
            else None,
        )
        ok = login_pod_session(page, username, password)
        if not ok:
            browser.close()
            print("❌ Falha no login do Portal PoD — verifique usuário/senha em .env.local.")
            return 1

        links = page.eval_on_selector_all(
            "a[href]",
            'els => els.map(e => ({text: (e.innerText || "").trim(), href: e.getAttribute("href")}))',
        )
        payload = {
            "authenticated": True,
            "url": page.url,
            "title": page.title(),
            "links": links,
            "xhr": xhr_urls,
        }
        output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        browser.close()

    print(f"✅ Portal PoD autenticado! Mapa salvo em {output_path} ({len(links)} links, {len(xhr_urls)} XHRs)")
    return 0
