"""Content-Security-Policy for the Mini App, added at deploy time.

The page's two inline scripts are allowed by their SHA-256 hash, so the policy always matches the page being published and
any other script (injected through a story title, say) is refused. Everything else comes from the site itself, except
Telegram's own Mini App script, which the page loads only when opened inside Telegram.
"""

import base64
import hashlib
import re
from pathlib import Path

_SCRIPT = re.compile(r"<script>(.*?)</script>", re.S)
_MARK = '<meta charset="utf-8">'


def policy(html: str) -> str:
    hashes = " ".join(
        "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'" for body in _SCRIPT.findall(html)
    )
    return "; ".join([
        "default-src 'none'",
        f"script-src {hashes} https://telegram.org",
        "style-src 'self' 'unsafe-inline'",
        "font-src 'self'",
        "img-src 'self' data:",
        "media-src 'self'",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
    ])


def harden(path: Path) -> str:
    """Insert the policy into the page (idempotent). Returns the policy."""
    html = re.sub(r'\n<meta http-equiv="Content-Security-Policy"[^>]*>', "", path.read_text())
    csp = policy(html)
    path.write_text(html.replace(_MARK, _MARK + f'\n<meta http-equiv="Content-Security-Policy" content="{csp}">', 1))
    return csp
