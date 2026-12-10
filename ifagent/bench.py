"""Benchmark: several models on the same games, same move budget, same seeds. Compare the results."""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.table import Table

from .backends import open_game
from .config import load_presets, resolve_model
from .headless import HeadlessPrinter
from .providers import make_provider
from .session import Session, SessionConfig


async def run_one(model: str, game: str, run: int, *, moves: int, seed: int, saves: str, backend: str,
                  interpreter: str | None, budget: float | None, goal: str, out_dir: Path,
                  console: Console, verbose: bool, overrides: dict) -> dict:
    cfg = resolve_model(model, load_presets(), **overrides)
    provider = make_provider(cfg)
    game_seed = seed + run
    with open_game(game, backend, interpreter, seed=game_seed) as g:
        session = Session(g, provider, SessionConfig(
            goal=goal, mode="auto", max_moves=moves, max_cost=budget, save_mode=saves,
            log_dir=str(out_dir / "runs")), Path(game).stem)
        session.subscribe(HeadlessPrinter(console, show_thinking=verbose, quiet=not verbose))
        try:
            fin = await session.run()
        finally:
            await provider.aclose()
    return {**fin.summary, "run": run, "game_seed": game_seed, "game_path": game}


async def bench(models: list[str], games: list[str], *, runs: int = 1, moves: int = 200, seed: int = 0,
                saves: str = "earned", backend: str = "auto", interpreter: str | None = None,
                budget: float | None = None, goal: str = "", out: str = "bench", verbose: bool = False,
                overrides: dict | None = None) -> Path:
    console = Console(highlight=False)
    out_dir = Path(out) / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.jsonl"
    (out_dir / "bench.json").write_text(json.dumps({
        "models": models, "games": games, "runs": runs, "moves": moves, "seed": seed, "saves": saves,
        "budget": budget, "goal": goal}, indent=2))
    total = len(models) * len(games) * runs
    n = 0
    for game in games:
        for run in range(runs):
            for model in models:          # models interleaved, so a slow model doesn't hold up comparisons
                n += 1
                console.rule(f"[{n}/{total}] {model} · {Path(game).name} · run {run + 1}")
                try:
                    res = await run_one(model, game, run, moves=moves, seed=seed, saves=saves, backend=backend,
                                        interpreter=interpreter, budget=budget, goal=goal, out_dir=out_dir,
                                        console=console, verbose=verbose, overrides=overrides or {})
                except Exception as e:  # keep benchmarking the rest
                    res = {"model": model, "game": Path(game).stem, "run": run, "finish": f"crashed: {e}",
                           "score": None, "error": repr(e)}
                    console.print(f"[red]{model} crashed: {e}[/]")
                with results_path.open("a") as f:
                    f.write(json.dumps(res, default=str) + "\n")
                console.print(f"  score {res.get('score')} · rooms {res.get('rooms')} · {res.get('finish')}")
    report(out_dir, console)
    return out_dir


def _mean(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return statistics.mean(xs) if xs else None


def report(path: str | Path, console: Console | None = None) -> None:
    """Print a leaderboard from one or more bench directories (or results.jsonl files)."""
    console = console or Console(highlight=False)
    paths = [Path(p) for p in ([path] if not isinstance(path, list) else path)]
    rows = []
    for p in paths:
        f = p / "results.jsonl" if p.is_dir() else p
        if not f.exists():
            console.print(f"[red]No results at {f}[/]")
            continue
        rows += [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r.get("game", "?"), r.get("model", "?"))].append(r)

    table = Table(title="ifagent benchmark", show_lines=False)
    for col, just in [("game", "left"), ("model", "left"), ("runs", "right"), ("score avg", "right"),
                      ("best", "right"), ("rooms", "right"), ("won", "right"), ("deaths", "right"),
                      ("bad cmds", "right"), ("format fails", "right"), ("protocol", "left"),
                      ("tok/s", "right"), ("cost $", "right"), ("time s", "right")]:
        table.add_column(col, justify=just)

    def fmt(v, nd=1):
        return "-" if v is None else (f"{v:.{nd}f}" if isinstance(v, float) else str(v))

    ordered = sorted(groups.items(), key=lambda kv: (kv[0][0], -(_mean([r.get("best_score") for r in kv[1]]) or -1)))
    for (game, model), rs in ordered:
        max_score = next((r.get("max_score") for r in rs if r.get("max_score")), None)
        best = max((r.get("best_score") or 0 for r in rs), default=0)
        table.add_row(
            game, model, str(len(rs)),
            fmt(_mean([r.get("best_score") for r in rs])) + (f"/{max_score}" if max_score else ""),
            str(best), fmt(_mean([r.get("rooms") for r in rs])),
            f"{sum(1 for r in rs if r.get('won'))}/{len(rs)}", fmt(_mean([r.get("deaths") for r in rs])),
            fmt(_mean([(r.get("invalid_commands") or 0) / max(1, r.get("agent_moves") or 1) * 100 for r in rs]), 0) + "%",
            fmt(_mean([r.get("protocol_failures") for r in rs])),
            ",".join(sorted({str(r.get("protocol")) for r in rs})),
            fmt(_mean([r.get("tokens_per_second") for r in rs])),
            fmt(sum(r.get("cost_usd") or 0 for r in rs), 3),
            fmt(_mean([r.get("wall_seconds") for r in rs]), 0),
        )
    console.print(table)
    console.print("[dim]score avg = average of the best score reached in each run; bad cmds = share of moves the "
                  "game didn't understand; format fails = replies the app couldn't read as a move.[/]")
