"""One token counter for every tool: OpenAI's o200k_base BPE, via tiktoken.

Why o200k_base:
  * Section 7 of the Vetaal design doc already uses o200k_base as the "true" token
    count when it checks the ceil(bytes / 3.5) estimate, so results line up with it.
  * It is a real tokenizer, not an estimate. Vetaal's own ceil(bytes / 3.5) cannot
    be the yardstick, because that would grade Vetaal with its own estimate.
  * It is the same for every tool, so "tokens returned" compares tools on one scale
    no matter what each tool reports about itself.
  * Caveat: agents running Claude or Gemini models use other tokenizers. Absolute
    numbers will differ by model; the comparison between tools is what matters.

tiktoken normally downloads the o200k_base rank file on first use. This harness
ships a copy (vendor/o200k_base.tiktoken, taken from the tiktoken-rs 0.12.1 crate)
and checks its SHA-256 against the hash tiktoken itself expects, so it works offline.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

O200K_URL = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"
O200K_SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
VENDORED = Path(__file__).with_name("vendor") / "o200k_base.tiktoken"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _prime_tiktoken_cache() -> None:
    """Place the vendored rank file where tiktoken looks for its cached download."""
    cache_dir = os.environ.get("TIKTOKEN_CACHE_DIR")
    if not cache_dir:
        cache_dir = str(Path.home() / ".cache" / "vetaal-eval" / "tiktoken")
        os.environ["TIKTOKEN_CACHE_DIR"] = cache_dir
    target = Path(cache_dir) / hashlib.sha1(O200K_URL.encode()).hexdigest()
    if target.exists() and _sha256(target) == O200K_SHA256:
        return
    if not VENDORED.exists():
        return  # tiktoken will try to download it
    if _sha256(VENDORED) != O200K_SHA256:
        raise RuntimeError(f"{VENDORED} does not match the expected o200k_base SHA-256")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    shutil.copyfile(VENDORED, tmp)
    os.replace(tmp, target)


class TokenCounter:
    """Counts tokens with o200k_base. Special-token text is counted as plain text."""

    def __init__(self) -> None:
        _prime_tiktoken_cache()
        import tiktoken  # imported late so the cache is primed first

        self._enc = tiktoken.get_encoding("o200k_base")
        self.name = f"o200k_base (tiktoken {tiktoken.__version__})"

    def count(self, text: str) -> int:
        if not text:
            return 0
        return len(self._enc.encode_ordinary(text))
