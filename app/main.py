"""CLI:  python -m app.main"""
from rich.console import Console
from rich.syntax import Syntax
from rich.table import Table

from .agent import run

console = Console()


def show(state: dict) -> None:
    status = state.get("status")
    if state.get("sql") and status in ("ok", "failed"):
        console.print("[bold]1. SQL[/bold]")
        console.print(Syntax(state["sql"], "sql", theme="monokai", word_wrap=True))
    if status == "ok":
        console.print("[bold]2. Result[/bold]")
        t = Table(show_lines=False)
        for c in state["columns"]:
            t.add_column(str(c))
        for r in state["rows"]:
            t.add_row(*[str(v) for v in r])
        console.print(t)
    console.print(
        f"[dim]SQL cache: {'HIT' if state.get('cache_hit') else 'MISS'} | "
        f"Summary cache: {'HIT' if state.get('summary_hit') else 'MISS/off'} | "
        f"Gemini calls this question: {state.get('llm_calls', '?')}[/dim]"
    )
    console.print(f"[bold]3. Answer[/bold] ({status})\n{state.get('answer', '')}")
    if status == "ok":
        console.print(f"[dim]Rows: {len(state['rows'])}[/dim]")
    console.print("[bold]4. Assumptions[/bold]")
    console.print("\n".join(f"- {a}" for a in state.get("assumptions") or []) or "None")


if __name__ == "__main__":
    console.print("[green]Text2SQL agent ready. Empty line = quit.[/green]")
    while True:
        q = console.input("\n[cyan]Question> [/cyan]").strip()
        if not q:
            break
        show(run(q))
