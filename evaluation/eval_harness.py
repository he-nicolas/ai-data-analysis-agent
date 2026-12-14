"""Golden-set evaluation of the agent against real LLM calls.

Runs every case through the full agent (answerability check + LangGraph agent), grades
the answer, and reports:
- accuracy on answerable questions (overall and per category),
- refusal precision / recall for questions that should be refused,
- latency (p50 / p95), tokens and estimated cost per question,
- optionally (--guard-models), the answerability check alone for several guard models.

Token usage is captured with the same OpenTelemetry GenAI instrumentation used in
production, so it requires an OpenAI-SDK provider (azure_openai or openai).

Usage (keyless against Azure OpenAI, via `az login`):
    LLM_PROVIDER=azure_openai AZURE_OPENAI_ENDPOINT=https://<resource>.openai.azure.com \\
    LLM_MODEL=gpt-4.1-mini GUARD_LLM_MODEL=gpt-4.1-nano \\
    uv run python evaluation/eval_harness.py --guard-models gpt-4.1-nano,gpt-4.1-mini
"""

import argparse
import json
import math
import os
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from opentelemetry import trace
from opentelemetry.instrumentation.openai_v2 import OpenAIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from ai_data_analysis_agent.agents.agent import run_agent
from ai_data_analysis_agent.core.answerability_checker import is_answerable
from ai_data_analysis_agent.core.config import Settings
from ai_data_analysis_agent.core.llm import call_llm

REFUSAL_MESSAGE = "I can only help with questions related to the connected data sources."
EVAL_DIR = Path(__file__).parent
DATASETS = [EVAL_DIR / "datasets" / "sql_golden_set.jsonl", EVAL_DIR / "datasets" / "excel_golden_set.jsonl"]
REPORTS_DIR = EVAL_DIR / "reports"

# Judge model for free-text answers. Defaults to the agent model; set JUDGE_MODEL to grade
# with a different (ideally stronger) model and avoid self-preference bias.
JUDGE_MODEL = os.getenv("JUDGE_MODEL") or Settings.LLM_MODEL

# EUR per 1M tokens (input, output). Azure retail prices, Data Zone Standard,
# Germany West Central, December 2026. Update when prices or models change.
PRICES_EUR_PER_1M = {
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
}

SOURCE_TYPES = {"[Example] Music Database": "sql", "[Example] Sales Excel": "excel"}


@dataclass
class EvalCase:
    id: str
    data_source: str
    question: str
    check_type: str  # "number" | "contains_all" | "llm_judge" | "refusal"
    category: str
    expected: Any = None
    reference: Optional[dict] = None  # reference SQL / pandas used to derive `expected`
    tolerance: float = 0.01  # relative tolerance for "number"

    @property
    def should_refuse(self) -> bool:
        return self.check_type == "refusal"


@dataclass
class EvalResult:
    case: EvalCase
    passed: bool
    refused: bool
    actual: str
    latency: float
    detail: str = ""
    tokens: dict = field(default_factory=dict)  # model -> {"input": n, "output": n}
    cost_eur: Optional[float] = None


def load_dataset(path: Path) -> list[EvalCase]:
    with open(path) as f:
        return [EvalCase(**json.loads(line)) for line in f if line.strip()]


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------
def _normalize(text: str) -> str:
    """Case-, accent- and whitespace-insensitive form for text matching."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", text).casefold()


def _numbers(text: str) -> list[float]:
    return [float(m.replace(",", "")) for m in re.findall(r"-?\d[\d,]*(?:\.\d+)?", text)]


def _check_number(actual: str, case: EvalCase) -> tuple[bool, str]:
    expected = float(case.expected)
    found = _numbers(actual)
    ok = any(math.isclose(n, expected, rel_tol=case.tolerance, abs_tol=1e-9) for n in found)
    return ok, "" if ok else f"expected ~{expected:g}, found {found[:6]}"


def _check_contains_all(actual: str, case: EvalCase) -> tuple[bool, str]:
    missing = [e for e in case.expected if _normalize(str(e)) not in _normalize(actual)]
    return not missing, "" if not missing else f"missing: {missing}"


def _check_refusal(actual: str, case: EvalCase) -> tuple[bool, str]:
    ok = _is_refusal(actual)
    return ok, "" if ok else "expected the scope-refusal message"


def _check_llm_judge(actual: str, case: EvalCase) -> tuple[bool, str]:
    prompt = f"""
You are grading an AI data analyst's answer against a reference description.

Question: {case.question}
Reference (what a correct answer must do or contain): {case.expected}
Actual answer: {actual}

Grade PASS if the actual answer satisfies the reference, allowing different wording or
formatting. Grade FAIL if it misses required content, contains factual errors, or does
something the reference rules out.

Respond with JSON only: {{"verdict": "PASS" or "FAIL", "reason": "<one sentence>"}}
""".strip()
    raw = call_llm(prompt, model=JUDGE_MODEL)
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    try:
        verdict = json.loads(match.group()) if match else {}
    except json.JSONDecodeError:
        verdict = {}
    passed = str(verdict.get("verdict", "")).upper() == "PASS"  # fail closed
    return passed, f"judge: {verdict.get('reason', raw[:120])}"


CHECKS = {
    "number": _check_number,
    "contains_all": _check_contains_all,
    "refusal": _check_refusal,
    "llm_judge": _check_llm_judge,
}


def _is_refusal(answer: str) -> bool:
    return REFUSAL_MESSAGE.casefold() in answer.casefold()


# ---------------------------------------------------------------------------
# Token capture (OpenTelemetry GenAI spans)
# ---------------------------------------------------------------------------
_exporter = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(_exporter))
trace.set_tracer_provider(_provider)
OpenAIInstrumentor().instrument()
_tracer = trace.get_tracer("evaluation")


def _usage_for_trace(trace_id: int) -> dict:
    usage: dict[str, dict[str, int]] = {}
    for span in _exporter.get_finished_spans():
        attrs = span.attributes or {}
        if span.context.trace_id != trace_id or "gen_ai.request.model" not in attrs:
            continue
        model = str(attrs["gen_ai.request.model"])
        entry = usage.setdefault(model, {"calls": 0, "input": 0, "output": 0})
        entry["calls"] += 1
        entry["input"] += int(attrs.get("gen_ai.usage.input_tokens", 0))
        entry["output"] += int(attrs.get("gen_ai.usage.output_tokens", 0))
    return usage


def _cost_eur(usage: dict) -> Optional[float]:
    if not usage or any(model not in PRICES_EUR_PER_1M for model in usage):
        return None
    return sum(
        (u["input"] * PRICES_EUR_PER_1M[m][0] + u["output"] * PRICES_EUR_PER_1M[m][1]) / 1e6
        for m, u in usage.items()
    )


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------
def _config(case: EvalCase, session_id: str) -> dict:
    return {"configurable": {"thread_id": session_id, "session_id": session_id, "data_source": case.data_source}}


def run_case(case: EvalCase) -> EvalResult:
    session_id = str(uuid.uuid4())  # fresh conversation per case: no leakage between cases
    with _tracer.start_as_current_span(f"eval:{case.id}") as span:
        start = time.perf_counter()
        error = None
        try:
            actual = run_agent(user_input=case.question, session_id=session_id, data_source=case.data_source)
        except Exception as exc:  # the API would return a 500 here; count it as a failed case
            error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:120]}"
            actual = f"[error] {error}"
        latency = time.perf_counter() - start
        trace_id = span.get_span_context().trace_id
    usage = _usage_for_trace(trace_id)  # judge calls below run outside this trace

    passed, detail = (False, f"error: {error}") if error else CHECKS[case.check_type](actual, case)
    return EvalResult(
        case=case, passed=passed, refused=_is_refusal(actual), actual=actual, latency=latency,
        detail=detail, tokens=usage, cost_eur=_cost_eur(usage),
    )


def run_guard(cases: list[EvalCase], model: str) -> dict:
    """Answerability check alone: refusal precision / recall for one guard model."""
    original = Settings.GUARD_LLM_MODEL
    Settings.GUARD_LLM_MODEL = model
    try:
        decisions = []
        for case in cases:
            config = _config(case, str(uuid.uuid4()))
            refused = not is_answerable(case.question, SOURCE_TYPES[case.data_source], config)
            decisions.append({"id": case.id, "should_refuse": case.should_refuse, "refused": refused})
    finally:
        Settings.GUARD_LLM_MODEL = original
    return {"model": model, **_refusal_metrics(decisions), "decisions": decisions}


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(pct / 100 * len(ordered)) - 1)
    return ordered[index]


def _refusal_metrics(decisions: list[dict]) -> dict:
    tp = sum(d["refused"] and d["should_refuse"] for d in decisions)
    fp = sum(d["refused"] and not d["should_refuse"] for d in decisions)
    fn = sum(not d["refused"] and d["should_refuse"] for d in decisions)
    precision = tp / (tp + fp) if tp + fp else None  # undefined when nothing was refused
    recall = tp / (tp + fn) if tp + fn else None
    false_refused = [d["id"] for d in decisions if d["refused"] and not d["should_refuse"]]
    missed = [d["id"] for d in decisions if not d["refused"] and d["should_refuse"]]
    return {"precision": precision, "recall": recall, "false_refusals": false_refused, "missed_refusals": missed}


def summarize(results: list[EvalResult]) -> dict:
    answerable = [r for r in results if not r.case.should_refuse]
    categories: dict[str, list[EvalResult]] = {}
    for r in results:
        categories.setdefault(r.case.category, []).append(r)
    costs = [r.cost_eur for r in results if r.cost_eur is not None]
    tokens = [sum(u["input"] + u["output"] for u in r.tokens.values()) for r in results]
    latencies = [r.latency for r in results]
    refusal = _refusal_metrics(
        [{"id": r.case.id, "refused": r.refused, "should_refuse": r.case.should_refuse} for r in results]
    )
    return {
        "cases": len(results),
        "accuracy_answerable": sum(r.passed for r in answerable) / len(answerable) if answerable else None,
        "passed_overall": sum(r.passed for r in results),
        "errors": sum(r.actual.startswith("[error]") for r in results),
        "refusal": refusal,
        "latency_p50_s": _percentile(latencies, 50),
        "latency_p95_s": _percentile(latencies, 95),
        "tokens_mean": sum(tokens) / len(tokens),
        "cost_eur_mean": sum(costs) / len(costs) if costs else None,
        "cost_eur_total": sum(costs) if costs else None,
        "by_category": {c: f"{sum(r.passed for r in rs)}/{len(rs)}" for c, rs in sorted(categories.items())},
    }


def _pct(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def print_summary(summary: dict, guards: list[dict], results: list[EvalResult]) -> str:
    r = summary["refusal"]
    lines = [
        f"Agent: {Settings.LLM_PROVIDER} / {Settings.LLM_MODEL}, guard: {Settings.GUARD_LLM_MODEL}, judge: {JUDGE_MODEL}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Questions | {summary['cases']} ({sum(x.case.should_refuse for x in results)} should be refused) |",
        f"| Accuracy (answerable questions) | {summary['accuracy_answerable']:.0%} |",
        f"| Errors (agent failed to finish) | {summary['errors']} |",
        f"| Refusal precision / recall | {_pct(r['precision'])} / {_pct(r['recall'])} |",
        f"| Latency p50 / p95 | {summary['latency_p50_s']:.1f} s / {summary['latency_p95_s']:.1f} s |",
        f"| Tokens per question (mean) | {summary['tokens_mean']:,.0f} |",
    ]
    if summary["cost_eur_mean"] is not None:
        lines.append(f"| Cost per question (mean) | €{summary['cost_eur_mean']:.4f} |")
    lines += ["", "By category: " + ", ".join(f"{c} {v}" for c, v in summary["by_category"].items())]
    if guards:
        lines += ["", "| Answerability check alone | Refusal precision | Refusal recall | False refusals | Missed refusals |", "|---|---|---|---|---|"]
        for g in guards:
            lines.append(f"| {g['model']} | {_pct(g['precision'])} | {_pct(g['recall'])} | {', '.join(g['false_refusals']) or '-'} | {', '.join(g['missed_refusals']) or '-'} |")
    failures = [x for x in results if not x.passed]
    if failures:
        lines += ["", "Failures:"] + [f"- {x.case.id}: {x.detail} | answer: {x.actual[:150]!r}" for x in failures]
    text = "\n".join(lines)
    print("\n" + text)
    return text


def write_report(summary: dict, guards: list[dict], results: list[EvalResult], markdown: str) -> Path:
    REPORTS_DIR.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    report = {
        "timestamp": stamp,
        "config": {"provider": Settings.LLM_PROVIDER, "agent_model": Settings.LLM_MODEL,
                   "guard_model": Settings.GUARD_LLM_MODEL, "judge_model": JUDGE_MODEL},
        "summary": summary,
        "guards": guards,
        "results": [
            {"id": r.case.id, "category": r.case.category, "question": r.case.question,
             "passed": r.passed, "refused": r.refused, "expected": r.case.expected, "actual": r.actual,
             "detail": r.detail, "latency_s": round(r.latency, 2), "tokens": r.tokens,
             "cost_eur": None if r.cost_eur is None else round(r.cost_eur, 6)}
            for r in results
        ],
    }
    path = REPORTS_DIR / f"report_{stamp}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    (REPORTS_DIR / f"report_{stamp}.md").write_text(markdown + "\n")
    print(f"\nReport written to {path}")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ids", help="comma-separated case ids to run (default: all)")
    parser.add_argument("--guard-models", help="comma-separated guard models to evaluate on their own")
    args = parser.parse_args()

    cases = [c for path in DATASETS for c in load_dataset(path)]
    if args.ids:
        wanted = set(args.ids.split(","))
        cases = [c for c in cases if c.id in wanted]

    results = []
    for i, case in enumerate(cases, 1):
        result = run_case(case)
        status = "PASS" if result.passed else f"FAIL ({result.detail})"
        print(f"[{i}/{len(cases)}] {case.id}: {status} ({result.latency:.1f}s)", flush=True)
        results.append(result)

    guards = [run_guard(cases, m) for m in args.guard_models.split(",")] if args.guard_models else []
    summary = summarize(results)
    markdown = print_summary(summary, guards, results)
    write_report(summary, guards, results, markdown)


if __name__ == "__main__":
    main()
