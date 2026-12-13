"""Command line: ifagent play | bench | report | models."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from .backends import BACKENDS, open_game
from .config import load_presets, resolve_model
from .saves import SAVE_MODES
from .session import MODES, Session, SessionConfig


def _model_overrides(a: argparse.Namespace) -> dict:
    return {
        "protocol": a.protocol, "memory": a.memory, "effort": a.effort, "context": a.context,
        "think": a.think, "temperature": a.temperature, "seed": a.model_seed,
    }


def _add_model_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("model settings (override models.toml)")
    g.add_argument("--protocol", choices=["auto", "tools", "json", "text"], help="how the model sends moves")
    g.add_argument("--memory", choices=["window", "full"], help="send recent turns only, or the whole game")
    g.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], help="Claude effort level")
    g.add_argument("--context", type=int, help="model context window in tokens (Ollama: num_ctx)")
    g.add_argument("--think", action=argparse.BooleanOptionalAction, default=None, help="Ollama thinking mode")
    g.add_argument("--temperature", type=float)
    g.add_argument("--model-seed", type=int, help="sampling seed for local models")


def _add_game_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--backend", choices=BACKENDS, default="auto", help="interpreter backend")
    p.add_argument("--interpreter", help="command line for dumb/remglk backends, e.g. 'dfrotz -m -p {story}'")
    p.add_argument("--saves", choices=SAVE_MODES, default="earned", help="save rules (default: earned)")
    p.add_argument("--goal", default="", help="what the agent should try to do")
    p.add_argument("--endings", choices=["single", "all"], default="single",
                   help="stop at the first win (default), or keep restarting to find the others")
    p.add_argument("--budget", type=float, help="stop when model spend reaches this many US dollars")
    p.add_argument("--server-retries", type=int, default=4,
                   help="attempts per move when the server is out of resources (memory guard, 429, 503)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ifagent", description="Watch an AI play interactive fiction.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("play", help="play one game (terminal UI by default)")
    p.add_argument("story", help="story file: .z3/.z5/.z8 (Zork, Adventure, Inform 6), .ulx/.gblorb (Inform 7)")
    p.add_argument("-m", "--model", help="model preset or SERVER:MODEL (default from models.toml: sonnet)")
    p.add_argument("--mode", choices=MODES, default="auto", help="start in this mode")
    p.add_argument("--headless", action="store_true", help="print to stdout instead of the terminal UI")
    p.add_argument("--max-moves", type=int, default=400,
                   help="moves before the run pauses for another budget (:more); --headless stops there")
    p.add_argument("--delay", type=float, default=0.0, help="seconds between moves in auto mode")
    p.add_argument("--cooldown", type=float, default=0.0,
                   help="minimum seconds between agent actions, in every mode (0 = off)")
    p.add_argument("--seed", type=int, default=0, help="game random seed")
    p.add_argument("--valid-actions", action="store_true", help="show Jericho's valid-action list (slower)")
    p.add_argument("--log-dir", default="runs", help="where transcripts go")
    p.add_argument("--no-log", action="store_true")
    p.add_argument("--quiet-thinking", action="store_true", help="headless: don't print thinking")
    _add_game_args(p)
    _add_model_args(p)

    b = sub.add_parser("bench", help="run several models on the same games and compare")
    b.add_argument("--models", required=True, help="comma-separated: sonnet,ollama:qwen3:14b,lmstudio:...")
    b.add_argument("--games", required=True, help="comma-separated story files")
    b.add_argument("--runs", type=int, default=1, help="runs per model per game (different game seeds)")
    b.add_argument("--moves", type=int, default=200, help="move budget per run")
    b.add_argument("--seed", type=int, default=0)
    b.add_argument("--out", default="bench")
    b.add_argument("-v", "--verbose", action="store_true", help="print the games as they run")
    _add_game_args(b)
    _add_model_args(b)

    r = sub.add_parser("report", help="print the leaderboard for bench result directories")
    r.add_argument("paths", nargs="+")

    m = sub.add_parser("models", help="list model presets; --check asks local servers what they have")
    m.add_argument("--check", action="store_true")

    e = sub.add_parser("engines", help="list IF engines and interpreters this machine can run")
    e.add_argument("story", nargs="?", help="also report what this story file is")

    a = ap.parse_args(argv)
    try:
        if a.cmd == "play":
            return asyncio.run(_play(a)) if a.headless else _play_tui(a)
        if a.cmd == "bench":
            from .bench import bench
            asyncio.run(bench([s.strip() for s in a.models.split(",") if s.strip()],
                              [s.strip() for s in a.games.split(",") if s.strip()],
                              runs=a.runs, moves=a.moves, seed=a.seed, saves=a.saves, backend=a.backend,
                              interpreter=a.interpreter, budget=a.budget, goal=a.goal, out=a.out,
                              verbose=a.verbose, overrides=_model_overrides(a)))
            return 0
        if a.cmd == "report":
            from .bench import report
            report([Path(p) for p in a.paths])
            return 0
        if a.cmd == "models":
            return asyncio.run(_models(a.check))
        if a.cmd == "engines":
            return _engines(a.story)
    except (ValueError, FileNotFoundError, RuntimeError) as e:
        print(f"ifagent: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


def _build(a: argparse.Namespace):
    from .providers import make_provider
    cfg = resolve_model(a.model, load_presets(), **_model_overrides(a))
    backend = open_game(a.story, a.backend, a.interpreter, seed=a.seed)
    provider = make_provider(cfg)
    hunt = getattr(a, "endings", "single") == "all"
    scfg = SessionConfig(goal=a.goal, mode=a.mode, max_moves=a.max_moves, max_cost=a.budget, save_mode=a.saves,
                         # A person watching can buy another budget; --headless and bench cannot, and
                         # their runs must stay comparable, so they stop at the limit as before.
                         extend_moves=not getattr(a, "headless", False),
                         delay=a.delay, cooldown=a.cooldown, valid_actions=a.valid_actions,
                         server_retries=a.server_retries,
                         stop_when_won=not hunt, collect_endings=hunt,
                         log_dir=None if a.no_log else a.log_dir)
    return Session(backend, provider, scfg, Path(a.story).stem)


async def _play(a: argparse.Namespace) -> int:
    from .headless import HeadlessPrinter
    session = _build(a)
    session.subscribe(HeadlessPrinter(show_thinking=not a.quiet_thinking))
    try:
        fin = await session.run()
    finally:
        await session.provider.aclose()
        session.backend.close()
    return 0 if not fin.reason.startswith("error") else 1


def _play_tui(a: argparse.Namespace) -> int:
    from .tui import IFAgentApp
    session = _build(a)
    try:
        IFAgentApp(session).run()
    finally:
        session.backend.close()
    return 0


async def _models(check: bool) -> int:
    from rich.console import Console
    from rich.table import Table

    presets = load_presets()
    c = Console(highlight=False)
    t = Table(title=f"Model presets (default: {presets.get('default')})")
    for col in ("name", "server", "model", "protocol", "memory", "price in/out per Mtok"):
        t.add_column(col)
    for name in presets["models"]:
        cfg = resolve_model(name, presets)
        price = f"${cfg.price_in:g} / ${cfg.price_out:g}" if cfg.price_in or cfg.price_out else "free (local)"
        t.add_row(name, cfg.server, cfg.model, cfg.protocol, cfg.memory, price)
    c.print(t)
    c.print("Any model on a server works as SERVER:MODEL. Servers: " + ", ".join(
        f"{n} ({s.get('type')}{', ' + s['base_url'] if s.get('base_url') else ''})" for n, s in presets["servers"].items()))
    if check:
        from .providers import make_provider
        for name, srv in presets["servers"].items():
            if srv.get("type") not in ("ollama", "openai") or "localhost" not in str(srv.get("base_url", "")):
                continue
            prov = make_provider(resolve_model(f"{name}:probe", presets))
            try:
                found = await prov.list_models()  # type: ignore[attr-defined]
                c.print(f"[green]{name}[/]: {len(found)} model(s): " + ", ".join(f"{name}:{m}" for m in found[:20]))
            except Exception as e:
                c.print(f"[dim]{name}: not reachable ({type(e).__name__})[/]")
            finally:
                await prov.aclose()
    return 0


def _engines(story: str | None = None) -> int:
    from rich.console import Console
    from rich.table import Table

    from .engines import FORMATS, best_runner, detect_format, matrix

    c = Console(highlight=False)
    t = Table(title="IF engines", padding=(0, 1))
    t.add_column("format", no_wrap=True)
    t.add_column("extensions", no_wrap=True)
    t.add_column("runner", no_wrap=True)
    t.add_column("backend", no_wrap=True)
    t.add_column("status", no_wrap=True)
    t.add_column("install", overflow="fold", max_width=44)
    last_format = None
    for row in matrix():
        status = "[green]ready[/]" if row["available"] else "[dim]missing[/]"
        fmt = str(row["format"]) if row["format"] != last_format else ""
        exts = str(row["extensions"]) if row["format"] != last_format else ""
        last_format = row["format"]
        install = "" if row["available"] else str(row["install"])
        t.add_row(fmt, exts, str(row["runner"]), str(row["backend"]), status, install)
    c.print(t)

    c.print("[dim]--backend auto picks the first ready runner for the story's format. "
            "Override with --backend and --interpreter.[/]")

    if story:
        from pathlib import Path
        if not Path(story).is_file():
            c.print(f"[red]no story file at {story}[/]")
            return 2
        fmt = detect_format(story)
        label = FORMATS[fmt].label if fmt in FORMATS else "unknown"
        runner = best_runner(fmt) if fmt in FORMATS else None
        c.print(f"\n{story}\n  format: [bold]{fmt}[/] ({label})")
        if runner:
            c.print(f"  auto would use: [green]{runner.name}[/] via the {runner.backend} backend")
        else:
            from .engines import explain
            c.print(f"  [yellow]not playable here[/]\n{explain(fmt)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
