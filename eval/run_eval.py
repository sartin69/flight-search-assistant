"""Score requirement extraction against hand-labelled queries.

    python -m eval.run_eval                      # offline rule parser
    python -m eval.run_eval --provider gemini --set fresh   # LLM + rule overrides (what the bot runs)
    python -m eval.run_eval --provider gemini --set fresh --no-overrides   # LLM alone, from cache

Writes eval/results/<provider>.json and refreshes eval/RESULTS.md.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import date
from pathlib import Path

from app.env import load_dotenv
from app.extraction import Extractor, combine
from app.models import FlightQuery

load_dotenv()

HERE = Path(__file__).parent
TODAY = date(2026, 12, 6)
FIELDS = ["origin", "destination", "depart_date", "max_price", "currency",
          "time_of_day", "max_stops", "airline", "cabin", "checked_bags", "flex_days", "alt_dates", "via",
          "exclude_airlines"]


def normalise(query) -> dict:
    data = json.loads(query.model_dump_json())
    if data.get("max_price") is not None:
        data["max_price"] = float(data["max_price"])
    return {f: data.get(f) for f in FIELDS}


def score(provider: str, query_set: str = "queries", delay: float = 0.0, overrides: bool = True) -> dict:
    extractor = Extractor(provider)
    if provider not in ("rules", "none") and extractor.llm is None:
        raise SystemExit(f"LLM provider {provider!r} is not configured (missing key?)")
    cases = [json.loads(l) for l in (HERE / f"{query_set}.jsonl").read_text(encoding="utf-8").splitlines() if l]
    per_field = {f: 0 for f in FIELDS}
    present = {f: [0, 0] for f in FIELDS}   # [correct, labelled non-null]
    exact, rows, started = 0, [], time.time()
    from app.extraction.llm import PROMPT_VERSION
    cache_path = (HERE / "results" /
                  f".cache-{provider}-{getattr(extractor.llm, 'model', 'rules')}-p{PROMPT_VERSION}.json")
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    for case in cases:
        if delay and extractor.llm and case["message"] not in cache:
            time.sleep(delay)  # stay under free-tier requests-per-minute limits
        if extractor.llm and case["message"] in cache:
            query, used = FlightQuery(**cache[case["message"]]), "llm"
        elif extractor.llm:
            try:
                query, used = _llm_with_retries(extractor, case["message"])
            except QuotaExhausted as exc:
                cache_path.parent.mkdir(exist_ok=True)
                cache_path.write_text(json.dumps(cache, indent=1), encoding="utf-8")
                raise SystemExit(f"Daily quota used up after {len(cache)} cached answers; rerun later to "
                                 f"resume. Provider said: {exc}")
            if query is not None:
                cache[case["message"]] = json.loads(query.model_dump_json())
                cache_path.parent.mkdir(exist_ok=True)
                cache_path.write_text(json.dumps(cache, indent=1), encoding="utf-8")
        else:
            query, _ = extractor.extract(case["message"], TODAY)
            used = "rules"
        if query is not None and used == "llm" and overrides:
            # What the bot actually uses: the LLM answer with rule overrides on unambiguous wording.
            query = combine(query, case["message"], TODAY)   # exactly what the bot does
        if query is None:  # LLM never answered: report separately, don't score rules output as LLM
            rows.append({"id": case["id"], "message": case["message"], "wrong": {}, "used": "error"})
            continue
        got = normalise(query)
        # Labels written before a field existed leave it out: that means "not mentioned" (null).
        exp = {f: case["expected"].get(f) for f in FIELDS}
        if exp["max_price"] is not None:
            exp["max_price"] = float(exp["max_price"])
        wrong = [f for f in FIELDS if got[f] != exp[f]]
        for f in FIELDS:
            per_field[f] += f not in wrong
            if exp[f] is not None:
                present[f][1] += 1
                present[f][0] += f not in wrong
        exact += not wrong
        rows.append({"id": case["id"], "message": case["message"], "wrong": {
            f: {"expected": exp[f], "got": got[f]} for f in wrong}, "used": used})
    n = len(cases) - sum(r["used"] == "error" for r in rows)
    return {
        "provider": provider if overrides or not extractor.llm else f"{provider}-raw", "set": query_set, "model": getattr(extractor.llm, "model", None), "reference_date": str(TODAY),
        "n": n, "exact_match": exact / n,
        "field_accuracy": {f: per_field[f] / n for f in FIELDS},
        "overall_field_accuracy": sum(per_field.values()) / (n * len(FIELDS)),
        "recall_on_stated_fields": {f: (c / t if t else None) for f, (c, t) in present.items()},
        "seconds": round(time.time() - started, 1),
        "llm_errors_excluded": sum(r["used"] == "error" for r in rows) if extractor.llm else None,
        "failures": [r for r in rows if r["wrong"]],
        "errors": [r["id"] for r in rows if r["used"] == "error"],
    }


class QuotaExhausted(RuntimeError):
    pass


def _llm_with_retries(extractor, message: str, attempts: int = 4):
    """Call the LLM directly (no silent fallback to rules) with backoff on
    timeouts / 429 / 5xx, so the score measures the LLM alone. Stops the run
    when the provider says the daily quota is used up."""
    for attempt in range(attempts):
        try:
            return extractor.llm.extract(message, TODAY), "llm"
        except Exception as exc:  # noqa: BLE001
            resp = getattr(exc, "response", None)
            if resp is not None and resp.status_code == 429 and any(
                    w in resp.text.lower() for w in ("per day", "perday", "daily", "quota")):
                raise QuotaExhausted(resp.text[:300]) from exc
            wait = 10 * (attempt + 1)
            print(f"  LLM error ({type(exc).__name__}: {str(exc)[:80]}), retrying in {wait}s")
            time.sleep(wait)
    return None, "error"


def write_report() -> None:
    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((HERE / "results").glob("*.json")) if not p.name.startswith(".")]
    order = {"queries": 0, "heldout": 1, "fresh": 2}
    results.sort(key=lambda r: (order.get(r["set"], 9), r["provider"]))
    lines = ["# Extraction accuracy", "",
             f"Main set: 40 hand-labelled messages, reference date {results[0]['reference_date']} "
             "(Sunday). A field counts as correct only if it matches the label exactly, including "
             "null when the message does not mention it. Regenerate with `python -m eval.run_eval`.", "",
             "The *heldout* set (12 messy messages: typos, Hinglish, negations, vague dates) "
             "was written after the parser. The *fresh* set (12 messages: flexible and multiple dates, "
             "Hinglish, typos) was written before the flexible-date code, so it is the closest to an "
             "unseen test, though the code was written knowing it.", "",
             "| Field | " + " | ".join(f"{r['provider']}{' (' + r['model'] + ')' if r['model'] else ''} / {r['set']}"
                                      for r in results) + " |",
             "|---|" + "---:|" * len(results)]
    for f in FIELDS:
        lines.append(f"| {f} | " + " | ".join(f"{r['field_accuracy'][f]:.0%}" if f in r["field_accuracy"] else "n/a"
                                              for r in results) + " |")
    lines.append("| **all fields** | " + " | ".join(f"**{r['overall_field_accuracy']:.1%}**" for r in results) + " |")
    lines.append("| **exact match (whole query)** | " + " | ".join(f"**{r['exact_match']:.0%}**" for r in results) + " |")
    lines.append("| messages scored | " + " | ".join(
        f"{r['n']}" + (f" ({r['llm_errors_excluded']} API errors excluded)" if r.get("llm_errors_excluded") else "")
        for r in results) + " |")
    for r in results:
        lines += ["", f"## Misses: {r['provider']} / {r['set']}", ""]
        if not r["failures"]:
            lines.append("None.")
        for fail in r["failures"]:
            detail = "; ".join(f"{f}: expected `{v['expected']}`, got `{v['got']}`" for f, v in fail["wrong"].items())
            lines.append(f"- #{fail['id']} “{fail['message']}”: {detail}")
    (HERE / "RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="rules", help="rules | groq | gemini | openai | claude")
    ap.add_argument("--set", default="queries",
                    help="queries (40 main) | heldout (12 messy) | fresh (12, flexible dates etc.) | "
                         "newfeatures (15: date ranges, month typos, layover cities)")
    ap.add_argument("--delay", type=float, default=None,
                    help="seconds between LLM calls (default 7 for LLMs, to fit 10 requests/minute)")
    ap.add_argument("--no-overrides", action="store_true",
                    help="score the LLM alone, without rule overrides (reuses the cache, no new calls)")
    args = ap.parse_args()
    delay = args.delay if args.delay is not None else (0 if args.provider in ("rules", "none") else 7)
    result = score(args.provider, args.set, delay, overrides=not args.no_overrides)
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / f"{result['provider']}-{args.set}.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    write_report()
    print(f"{result['provider']}: exact match {result['exact_match']:.0%}, "
          f"field accuracy {result['overall_field_accuracy']:.1%} on {result['n']} queries")
    for fail in result["failures"]:
        print(f"  #{fail['id']}: {fail['wrong']}")
