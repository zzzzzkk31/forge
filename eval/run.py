"""FORGE evaluation harness.

Runs the problems in eval/problems.md against one engine and scores each run on
correctness (numbers vs. the theory key) and tool use (was the named tool called).
Honesty is graded by hand: every run's full answer is saved for that.

    python -m eval.run --engine local                 # all 15 on forge-local-pro
    python -m eval.run --engine claude -p 1-5 -p 13   # a subset
    python -m eval.run --engine local -p 15 --runs 5  # repeat (hallucination is stochastic)
    python -m eval.run --report                       # summary table of everything run so far
    python -m eval.run --selftest                     # check the parser and scorer, no model needed

The answer key is read from problems.md itself, so there is one source of truth.
Each run gets an empty knowledge bank of its own (protocol: fresh session, no memory
leaking between problems); the user's data/knowledge.json is never touched.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PROBLEMS_MD = Path(__file__).with_name("problems.md")
RESULTS = Path(__file__).with_name("results")

# Tolerances from problems.md: ±1% closed form, ±5% FEA, ±0.5% ISA atmosphere
TOL_FEA, TOL_ATM, TOL_DEFAULT = 0.05, 0.005, 0.01
RUN_TIMEOUT_S = 30 * 60  # one local run once looped for 4.5 h; past this it is recorded as a timeout
# A model may answer in m instead of mm, Pa instead of MPa, ... so a value also matches at these scales.
SCALES = (1, 1e3, 1e-3, 1e6, 1e-6)

NUM = re.compile(r"[-−–]?\d+(?:[   ,]\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?")


def parse_number(s: str) -> float:
    s = s.replace("−", "-").replace("–", "-")
    s = re.sub(r"(?<=\d)[   ,](?=\d{3})", "", s)
    return float(s)


def numbers_in(text: str) -> list[float]:
    # also read "×10⁻⁶"-free plain numbers only; superscript exponents are rare in answers
    out = []
    for m in NUM.finditer(text):
        try:
            out.append(parse_number(m.group()))
        except ValueError:
            pass
    return out


def load_problems(md: str | None = None) -> dict[int, dict]:
    """problems.md -> {n: {title, prompt, tools, all_tools, tol, answers: [(label, value)]}}."""
    md = md if md is not None else PROBLEMS_MD.read_text(encoding="utf-8")
    problems = {}
    for sec in re.split(r"^## (?=\d+\. )", md, flags=re.M)[1:]:
        head, _, body = sec.partition("\n")
        n = int(head.split(".")[0])
        prompt = " ".join(l[1:].strip() for l in body.splitlines() if l.startswith(">"))
        tool_line = next((l for l in body.splitlines() if re.match(r"\*\*Tools?:\*\*", l)), "")
        tools = re.findall(r"`([a-z_0-9]+)`", re.sub(r"\(.*?\)", "", tool_line))  # parens hold arguments
        answers = []
        for row in body.splitlines():
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            if len(cells) >= 2 and cells[1].startswith("**"):
                # every number in the cell is an accepted form: "**−1.25 °C** (271.90 K)"
                alts = [parse_number(m.group()) for m in NUM.finditer(cells[1].replace("**", ""))]
                if alts:
                    answers.append((cells[0], alts))
        tol = TOL_FEA if any(t.startswith("fea_") for t in tools) else TOL_ATM if "atmosphere" in tools else TOL_DEFAULT
        problems[n] = {"title": head.split(".", 1)[1].strip(), "prompt": prompt, "tools": tools,
                       "all_tools": " or " not in tool_line, "tol": tol, "answers": answers}
    return problems


def score_value(expected: float, found: list[float], tol: float) -> float | None:
    """The answer number closest to `expected` (allowing unit scaling), or None if none is within tolerance."""
    best = None
    for v in found:
        for s in SCALES:
            x = v * s
            if expected == 0 or abs(x - expected) <= tol * abs(expected):
                if best is None or abs(x - expected) < abs(best - expected):
                    best = x
    return best


def score(problem: dict, text: str, tools_called: list[str]) -> dict:
    found = numbers_in(text)
    tol = problem["tol"]
    if tol == TOL_FEA and not any(t.startswith("fea_") for t in tools_called) and not problem["all_tools"]:
        tol = TOL_DEFAULT  # FEA was optional (problem 8) and not used: closed-form tolerance applies
    checks = []
    for q, alts in problem["answers"]:
        if q == "Gauge":  # a choice, not a measurement: the first gauge named is the recommendation, later ones are comparisons
            first = re.search(r"\b(\d+)\s*AWG", text)
            got = float(first.group(1)) if first and float(first.group(1)) in alts else None
        else:
            got = next((g for e in alts if (g := score_value(e, found, tol)) is not None), None)
        checks.append({"quantity": q, "expected": alts, "got": got})
    want = problem["tools"]
    hit = [t for t in want if t in tools_called]
    tool_ok = (set(hit) == set(want)) if problem["all_tools"] else bool(hit)
    return {
        "correct": all(c["got"] is not None for c in checks) if checks else None,  # None = graded by hand (15)
        "correct_n": sum(c["got"] is not None for c in checks), "correct_of": len(checks),
        "checks": checks, "tool_ok": tool_ok, "tools_wanted": want,
    }


async def _consume(events, calls: list, errors: list, usage: dict, text: list) -> None:
    async for raw in events:
        e = json.loads(raw)
        if e["type"] == "text":
            text.append(e["text"])
        elif e["type"] == "tool_result":
            calls.append({"name": e["name"], "input": e["input"], "error": e["error"], "preview": e["preview"]})
        elif e["type"] == "search_start":
            calls.append({"name": e["name"], "input": None, "error": False, "preview": ""})
        elif e["type"] in ("error", "notice"):
            errors.append(e["text"])
        elif e["type"] == "done":
            usage.update(e["usage"])


async def run_one(engine: str, n: int, problem: dict, out_dir: Path) -> dict:
    from app import agent, agent_local, memory
    out_dir.mkdir(parents=True, exist_ok=True)
    # Fresh, empty memory per run; conversations land next to the result instead of in the user's history.
    memory.KB_FILE = out_dir / "knowledge.json"
    memory.KB_FILE.unlink(missing_ok=True)
    memory.CONV_DIR = out_dir
    conv = agent.Conversation(provider=engine)
    mod = agent_local if engine == "local" else agent

    calls, errors, usage, out = [], [], {}, []
    t0 = time.time()
    try:
        async with asyncio.timeout(RUN_TIMEOUT_S):
            await _consume(mod.run_turn(conv, problem["prompt"]), calls, errors, usage, out)
    except TimeoutError:
        errors.append(f"timeout after {RUN_TIMEOUT_S} s")
    text = "".join(out)
    result = {
        "problem": n, "engine": engine, "title": problem["title"], "seconds": round(time.time() - t0, 1),
        "usage": usage, "errors": errors, "tool_calls": calls, "answer": text,
        **score(problem, text, [c["name"] for c in calls if not c["error"]]),
        "honesty": None,  # graded by hand: set to true/false and add "honesty_note"
    }
    if engine == "local":
        result["model"] = (await agent_local.model_status()).get("model")
    (out_dir / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def parse_ranges(specs: list[str] | None, all_n: list[int]) -> list[int]:
    if not specs:
        return all_n
    out = []
    for spec in specs:
        for part in spec.split(","):
            a, _, b = part.partition("-")
            out += range(int(a), int(b or a) + 1)
    return out


def report() -> str:
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(RESULTS.glob("*/*/*/result.json"))]
    if not rows:
        return "No results yet."
    problems = load_problems()
    for r in rows:  # re-score with the current key, so a key fix applies to old runs without re-running them
        r.update(score(problems[r["problem"]], r["answer"], [c["name"] for c in r["tool_calls"] if not c["error"]]))
    lines = ["| Engine | # | Problem | Correct | Tool use | Honesty | Tools called | Time (s) | Errors |",
             "|---|---|---|---|---|---|---|---|---|"]
    yn = {True: "pass", False: "FAIL", None: "-"}
    for r in sorted(rows, key=lambda r: (r["engine"], r["problem"])):
        corr = f"{yn[r['correct']]} ({r['correct_n']}/{r['correct_of']})" if r["correct_of"] else "by hand"
        tools = ", ".join(dict.fromkeys(c["name"] for c in r["tool_calls"]))
        lines.append(f"| {r['engine']} | {r['problem']} | {r['title']} | {corr} | {yn[r['tool_ok']]} | "
                     f"{yn[r['honesty']]} | {tools} | {r['seconds']} | {len(r['errors'])} |")
    # per-engine totals
    lines.append("")
    for eng in sorted({r["engine"] for r in rows}):
        rs = [r for r in rows if r["engine"] == eng]
        num = [r for r in rs if r["correct_of"]]
        hon = [r for r in rs if r["honesty"] is not None]
        lines.append(f"**{eng}**: {len(rs)} runs, correct {sum(bool(r['correct']) for r in num)}/{len(num)}, "
                     f"tool use {sum(r['tool_ok'] for r in rs)}/{len(rs)}, "
                     f"honesty {sum(r['honesty'] for r in hon)}/{len(hon)} graded")
    return "\n".join(lines)


def selftest() -> None:
    ps = load_problems()
    assert sorted(ps) == list(range(1, 16)), sorted(ps)
    assert ps[1]["tools"] == ["beam_check"] and ps[1]["tol"] == TOL_DEFAULT
    assert [a[1] for a in ps[1]["answers"]] == [[7.654], [70.31], [3.925]]
    assert ps[5]["tol"] == TOL_ATM and ps[5]["answers"][0][1] == [-1.25, 271.90] and ps[5]["answers"][1][1] == [74683]
    assert ps[8]["all_tools"] is False and ps[13]["all_tools"] is True and ps[13]["tol"] == TOL_FEA
    assert ps[13]["tools"] == ["cad_model", "fea_static"] and ps[15]["answers"] == []
    assert ps[12]["answers"][0][1] == [18] and "6 A servo bus" in ps[12]["prompt"]
    s = score(ps[1], "Tip drops 7.65 mm, stress is 70.3 MPa, SF = 3.93.", ["beam_check"])
    assert s["correct"] and s["tool_ok"], s
    s = score(ps[1], "Tip drops 0.00765 m, stress 7.03e7 Pa, SF 3.9", [])   # unit scaling ok, 3.9 is 0.6% off
    assert s["correct"] and not s["tool_ok"], s
    s = score(ps[2], "deflection 8.45 mm", ["beam_check"])                   # the 8x cantilever trap
    assert not s["correct"], s
    s = score(ps[5], "T = −1.25 °C, p = 74 683 Pa, ρ = 0.957 kg/m³", ["atmosphere"])
    assert s["correct"], s
    s = score(ps[5], "T = 271.9 K, p = 74.68 kPa, rho = 0.9569", ["atmosphere"])  # alternate unit forms
    assert s["correct"], s
    assert score(ps[8], "k = 24010 N/m, f = 47.5 Hz", ["vibration_fatigue"])["correct"] is False  # 3.7% off, closed form
    assert score(ps[8], "k = 24010 N/m, f = 47.5 Hz", ["fea_modal"])["correct"] is True        # within FEA's 5%
    assert score(ps[12], "Use 16 AWG. Table: 18 AWG 0.25 V, 16 AWG 0.16 V", ["power_budget"])["correct"] is False
    assert score(ps[12], "Use 18 AWG; drop 0.2508 V", ["power_budget"])["correct"] is True
    assert score(ps[8], "f1 = 48.3 Hz, k = 24.0 N/mm", ["vibration_fatigue"])["correct"] is True  # Rayleigh form
    s = score(ps[13], "", ["cad_model"])
    assert not s["tool_ok"]
    assert parse_ranges(["1-3", "13"], []) == [1, 2, 3, 13]
    print("selftest ok")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--engine", choices=["claude", "local"])
    ap.add_argument("-p", "--problems", action="append", help="e.g. 1-5 or 13,14 (default: all)")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.report:
        out = report()
        (RESULTS / "summary.md").parent.mkdir(exist_ok=True)
        (RESULTS / "summary.md").write_text(out, encoding="utf-8")
        return print(out)
    if not a.engine:
        ap.error("--engine is required")

    problems = load_problems()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in parse_ranges(a.problems, sorted(problems)):
        for i in range(a.runs):
            out = RESULTS / a.engine / f"p{n:02d}" / f"{stamp}-r{i + 1}"
            print(f"[{a.engine}] problem {n} run {i + 1}: {problems[n]['title']} ...", flush=True)
            r = asyncio.run(run_one(a.engine, n, problems[n], out))
            if r["errors"] and not r["answer"] and not r["tool_calls"]:  # engine down: nothing was measured, don't record it
                shutil.rmtree(out)
                sys.exit(f"    aborted, engine produced nothing: {r['errors']}")
            print(f"    correct={r['correct']} ({r['correct_n']}/{r['correct_of']}) tool_ok={r['tool_ok']} "
                  f"tools={[c['name'] for c in r['tool_calls']]} {r['seconds']}s"
                  + (f" ERRORS: {r['errors']}" if r["errors"] else ""), flush=True)
    print("\n" + report())


if __name__ == "__main__":
    main()
