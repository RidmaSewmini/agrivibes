"""Evaluation-only adapter to run V4's extension_golden.jsonl against the original 4431420 baseline.

Invoke with the baseline worktree's Python 3.12 venv and working directory set to `agrivibes-baseline/backend`
so all `agrivibe.*`, `evals.*`, and `tests.fakes` imports resolve strictly from commit 4431420:

    Set-Location ..\\agrivibes-baseline\\backend
    $env:PYTHONUTF8 = "1"
    uv run --no-sync python ..\\..\\agrivibes\\backend\\evals\\run_matched_baseline.py --set full --runs 3 --run-name baseline-matched-extension-v1 --concurrency 2 --out baseline-matched-extension-v1.json
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

# Resolve paths relative to this adapter file in the V4 repository.
V4_BACKEND = Path(__file__).resolve().parent.parent
V4_ROOT = V4_BACKEND.parent
V4_GOLDEN = V4_BACKEND / "evals" / "extension_golden.jsonl"
V4_RESULTS = V4_BACKEND / "evals" / "results"
EXTENSION_DATASET = "agrivibe-golden"


def load_extension_items(item_cls, subset: str, golden_path: Path) -> list:
    """Loads extension_golden.jsonl into baseline `Item` objects (stripping V4-only `extension` field)."""
    items = []
    for line in golden_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        raw.pop("extension", None)
        items.append(item_cls(**raw))
    if subset == "full":
        return items
    wanted = {s.strip() for s in subset.split(",")}
    return [i for i in items if i.id in wanted or any(t in wanted for t in i.tags)]


async def run_adapter(args) -> None:
    # Load root .env from V4 repo without modifying baseline or printing secrets.
    load_dotenv(V4_ROOT / ".env", override=True)

    # Import strictly from CWD (agrivibes-baseline/backend) so only 4431420 code runs.
    import agrivibe
    from agrivibe.core.tracing import create_langfuse
    from agrivibe.dependencies import get_settings
    from evals import run_evals
    from evals.harness import Item, build_service, pinecone_available
    from evals.judge import Judge

    print(f"Baseline agrivibe module: {Path(agrivibe.__file__).resolve()}")
    if str(V4_BACKEND) in str(Path(agrivibe.__file__).resolve()):
        raise RuntimeError("Refusing to run: imported V4 agrivibe instead of baseline 4431420!")

    # Keep extension dataset separate from original `agrivibe-golden` in Langfuse.
    run_evals.DATASET = EXTENSION_DATASET

    settings = get_settings()
    items = load_extension_items(Item, args.set, Path(args.golden))
    if not items:
        raise ValueError(f"No items matched subset={args.set!r}")

    use_pinecone = pinecone_available(settings) and not args.no_pinecone
    if not use_pinecone:
        items = [i for i in items if "knowledge" not in i.tags]

    langfuse = None if args.no_langfuse else create_langfuse(settings)
    service = await build_service(settings, use_pinecone)
    judge = Judge(settings.judge_model, settings.openai_api_key.get_secret_value())
    runner = run_evals.Runner(service, judge, settings, langfuse)

    if langfuse is not None:
        run_evals.upload_golden(langfuse, items)

    label = args.run_name or time.strftime("%H%M%S")
    print(
        f"{len(items)} items × {args.runs} runs · model {settings.chat_model} · judge {settings.judge_model} · "
        f"knowledge {'Pinecone' if use_pinecone else 'off'} · Langfuse {'on' if langfuse else 'off'}"
    )
    started, runs = time.monotonic(), []
    for n in range(1, args.runs + 1):
        run_name = f"{label}-{n}" if args.runs > 1 else label
        fn = run_evals.run_langfuse if langfuse is not None else run_evals.run_local
        runs.append(await fn(runner, items, run_name, args.concurrency))
        print(f"run {n}/{args.runs} done ({time.monotonic() - started:.0f} s)")

    summary = run_evals.summarise(runs, items, args.set)
    summary["baseline_commit"] = "4431420"
    summary["model"] = settings.chat_model
    summary["judge_model"] = settings.judge_model
    run_evals.print_table(summary)

    V4_RESULTS.mkdir(parents=True, exist_ok=True)
    out = V4_RESULTS / args.out
    out.write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nWrote {out}")
    if langfuse is not None:
        langfuse.flush()
        print(f"Langfuse: Datasets → {EXTENSION_DATASET} → Runs ({label}*)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--golden", default=str(V4_GOLDEN))
    parser.add_argument("--set", default="full", help="full, tag, or comma-separated item IDs")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--run-name", default="baseline-matched-extension-v1")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--no-langfuse", action="store_true")
    parser.add_argument("--no-pinecone", action="store_true")
    parser.add_argument("--out", default="baseline-matched-extension-v1.json")
    asyncio.run(run_adapter(parser.parse_args()))


if __name__ == "__main__":
    # Ensure CWD (agrivibes-baseline/backend) is first on sys.path even when script lives in V4.
    sys.path.insert(0, str(Path.cwd()))
    main()
