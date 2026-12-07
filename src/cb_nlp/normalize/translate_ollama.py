"""A second Spanish-to-English translation, by a local model served by Ollama.

    uv run python -m cb_nlp.normalize.translate_ollama --dry-run
    uv run python -m cb_nlp.normalize.translate_ollama          # Ollama must be running

Default model: Tencent's Hy-MT2 7B (Apache-2.0), the Q4_K_M build from Hugging Face. The model
is never pulled here: ``ollama pull hf.co/tencent/Hy-MT2-7B-GGUF:Q4_K_M`` first.

The rows go to ``segments_translated.parquet`` next to the NLLB rows, under their own
``model_name`` and ``model_revision`` (the Ollama digest), with the same resume rules as
:mod:`cb_nlp.normalize.translate`. The prompt is the model card's terminology prompt: Banco de
México's English for each glossary term that occurs in the sentence, then the instruction.

The context is set to ``NUM_CTX`` tokens on every request. The model's own default is 256K,
which Ollama would try to allocate. Sampling follows the model card with a fixed seed.

Memory. The llama.cpp server behind Ollama keeps a copy of the state after every request in
host RAM (its prompt cache, 8 GB by default, and Ollama passes no flag to change it). No two
sentences share more than the instruction, so the cache is useless here: the first run grew the
server from 6 to 14 GB. The translator therefore unloads the model every ``UNLOAD_EVERY``
requests, which frees the cache; reloading takes a few seconds.
"""

from __future__ import annotations

import argparse
import json
import re
import urllib.request
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

from cb_nlp.normalize import translate

DEFAULT_MODEL = "hf.co/tencent/Hy-MT2-7B-GGUF:Q4_K_M"
HOST = "http://127.0.0.1:11434"  # not "localhost": on Windows each request waits 2 s on IPv6 first
NUM_CTX = 2048
# The model card's settings for the 7B model, plus a seed so that a rerun gives the same text.
OPTIONS = {"num_ctx": NUM_CTX, "temperature": 0.7, "top_p": 0.6, "top_k": 20,
           "repeat_penalty": 1.05, "seed": 20261206}  # fmt: skip
UNLOAD_EVERY = 64  # requests; the cache adds about 25 MB per request
MAX_SOURCE_TOKENS = 500  # by translate.estimate_tokens; prompt and output stay inside NUM_CTX

# (pattern in the Spanish sentence, Spanish term shown to the model, Banco de México's English)
# "postura" as the monetary policy stance: not when the next words say otherwise, and not in a
# sentence about fiscal policy that never says "monetaria".
_STANCE = (
    r"^(?!(?=.*pol[ií]tica fiscal)(?!.*monetari)).*\bposturas?\b"
    r"(?! (fiscal|proteccionista|de pol[ií]tica econ[oó]mica|que Estados Unidos"
    r"|de Estados Unidos en materia))"
)
TERMS: tuple[tuple[str, str, str], ...] = (
    (r"\bno subyacente", "inflación no subyacente", "non-core inflation"),
    (r"\bsubyacente", "inflación subyacente", "core inflation"),
    (r"\binflaci[oó]n general", "inflación general", "headline inflation"),
    (r"\bholgura", "holgura", "slack"),
    (r"\bbrecha del? producto", "brecha del producto", "output gap"),
    (r"\btraspaso", "traspaso", "pass-through"),
    (r"\brelajamiento", "relajamiento", "easing"),
    (r"\bapretamiento", "apretamiento", "tightening"),
    (r"\bbalance de riesgos", "balance de riesgos", "balance of risks"),
    (_STANCE, "postura monetaria", "monetary policy stance"),
    (r"\binterbancaria a un d[ií]a", "Tasa de Interés Interbancaria a un día",
     "overnight interbank interest rate"),
    (r"\bJunta de Gobierno", "Junta de Gobierno", "Governing Board"),
    (r"\bmercanc[ií]as", "mercancías", "merchandise"),
    (r"\bastringen", "condiciones financieras astringentes", "tight financial conditions"),
    (r"\baton[ií]a", "atonía", "sluggishness"),
    (r"\bchoques?\b", "choque", "shock"),
    (r"\bancla", "expectativas ancladas", "anchored expectations"),
    # items in a list of risks: "Al alza, que ..." is not "prices rise" or "as it rises"
    (r"^Al alza\b", "Al alza", "On the upside (an upside risk)"),
    (r"^A la baja\b", "A la baja", "On the downside (a downside risk)"),
    (r"\briesgos? al alza", "riesgos al alza", "upside risks"),
    (r"\briesgos? a la baja", "riesgos a la baja", "downside risks"),
)  # fmt: skip
_INSTRUCTION = (
    "Translate the following text into English. Note that you must ONLY output the translated "
    "result without any additional explanation:\n\n"
)


def prompt(spanish: str) -> str:
    lines = [
        f"{term} translates to {english}"
        for pattern, term, english in TERMS
        if re.search(pattern, spanish, flags=re.IGNORECASE)
    ]
    head = "Reference the following translations:\n" + "\n".join(lines) + "\n\n" if lines else ""
    return head + _INSTRUCTION + spanish


class OllamaTranslator:
    """One request per sentence to a model that is already in the local Ollama store."""

    def __init__(self, name: str = DEFAULT_MODEL, host: str = HOST, timeout: float = 600) -> None:
        self.name, self._host, self._timeout = name, host, timeout
        self.max_tokens = MAX_SOURCE_TOKENS
        try:
            models = self._get("/api/tags")["models"]
        except OSError as exc:
            raise SystemExit(f"{exc}\nOllama is not answering at {host}: start it first.") from exc
        digest = next((m["digest"] for m in models if m["name"] == name), None)
        if digest is None:
            raise SystemExit(f"{name} is not in the local Ollama store: ollama pull {name}")
        self.revision = digest
        self._requests = 0

    def unload(self) -> None:
        """Ask Ollama to drop the model from memory (it loads again on the next request)."""
        self._get("/api/generate", {"model": self.name, "keep_alive": 0})

    def _get(self, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self._host + path, data, {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=self._timeout) as response:
            return json.load(response)

    def count_tokens(self, text: str) -> int:
        return translate.estimate_tokens(text)

    def translate(self, texts: Sequence[str]) -> list[tuple[str, bool]]:
        out = []
        for text in texts:
            body = {
                "model": self.name,
                "messages": [{"role": "user", "content": prompt(text)}],
                "stream": False,
                "keep_alive": "30m",
                "options": {**OPTIONS, "num_predict": 2 * self.count_tokens(text) + 64},
            }
            reply = self._get("/api/chat", body)
            english = " ".join(reply["message"]["content"].split())
            out.append((english, reply.get("done_reason") == "stop" and bool(english)))
            self._requests += 1
            if self._requests % UNLOAD_EVERY == 0:
                self.unload()
        return out


def main(argv: list[str] | None = None, translator: translate.Translator | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="count only; no request is made")
    parser.add_argument("--all-documents", action="store_true", help="also non-canonical ones")
    parser.add_argument("--all-segments", action="store_true", help="also headings, tables, ...")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--limit", type=int, help="translate at most this many (smoke test)")
    parser.add_argument("--segments", type=Path, default=translate.SEGMENTS)
    parser.add_argument("--out", type=Path, default=translate.TRANSLATED)
    args = parser.parse_args(argv)

    segments = pd.read_parquet(args.segments)
    selected = translate.select(
        segments, labelable_only=not args.all_segments, canonical_only=not args.all_documents
    )
    if args.dry_run:
        print(f"{len(selected):,} segments selected; model {args.model} (no request made)")
        return 0
    if translator is None:
        translator = OllamaTranslator(args.model)
    if args.limit is not None:
        todo = translate.pending(selected, translate.read_translations(args.out), translator)
        selected = todo.head(args.limit)
    translate.translate_segments(selected, translator, args.out, batch_size=16, checkpoint=128)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
