import re
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn
from rich import box

from metascrub.scanner import scan_and_analyze, analyze_file
from metascrub.cleaner import clean_file, get_format
from metascrub.injector import make_organic_exif_blob, make_design_exif_blob, make_custom_exif_blob
from metascrub.batch import process_batch


def _fmt_size(size: int) -> str:
    if size < 1024:
        return f"{size}B"
    elif size < 1024 * 1024:
        return f"{size / 1024:.1f}KB"
    else:
        return f"{size / (1024*1024):.1f}MB"


def _prompt_filename(console: Console, prompt: str, default: str = "") -> str | None:
    """Prompt for a filename. Returns None if user cancels (b/back/c/cancel or Ctrl+C)."""
    try:
        val = click.prompt(prompt, default=default, show_default=True).strip()
        if val.lower() in ("b", "back", "c", "cancel"):
            console.print("[yellow]Cancelled.[/yellow]")
            return None
        return val
    except (KeyboardInterrupt, EOFError):
        console.print("\n[yellow]Cancelled.[/yellow]")
        return None


def run_interactive_scan(console: Console, scan_path: Path, recursive: bool = False):
    while True:
        console.print(f"\nScanning [cyan]{scan_path}[/cyan] ...")
        results = scan_and_analyze(scan_path, recursive=recursive)

        if not results:
            console.print("[yellow]No image files found.[/yellow]")
            return

        results.sort(key=lambda r: Path(r["path"]).name.lower())

        table = Table(box=box.ROUNDED, title=f"Scan Results - {len(results)} images")
        table.add_column("#", style="dim", width=4)
        table.add_column("File", style="cyan", no_wrap=True)
        table.add_column("Type", style="magenta", width=5)
        table.add_column("Size", style="white")
        table.add_column("AI?", style="bold", width=4)
        table.add_column("Tool", style="yellow")

        for i, r in enumerate(results, 1):
            fname = Path(r["path"]).name
            fmt = r.get("format", "?")
            size = _fmt_size(r.get("size", 0))
            if r.get("error"):
                ai_label = "[red]ERR[/red]"
                tool = r["error"]
            elif r.get("is_ai"):
                ai_label = "[red]YES[/red]"
                tool = r.get("ai_tool") or "Unknown"
            else:
                ai_label = "[green]NO[/green]"
                tool = "-"
            table.add_row(str(i), fname, fmt, size, ai_label, tool)

        console.print(table)

        total = len(results)
        try:
            choice = click.prompt(
                f"Select image #1-{total} (or 'a' all, 'q' quit): ",
                default="", show_default=False
            ).strip().lower()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Exited.[/yellow]")
            return

        if choice == "q":
            console.print("[yellow]Exited.[/yellow]")
            return

        if choice == "a":
            selected = list(range(total))
        else:
            selected = _parse_selection(choice, total)

        if not selected:
            console.print("[yellow]No valid selection.[/yellow]")
            continue

        if len(selected) == 1:
            idx = selected[0]
            r = results[idx]
            _process_image(console, Path(r["path"]), r.get("format"), idx + 1)
        else:
            _process_batch(console, [Path(results[idx]["path"]) for idx in selected])


def _process_image(console: Console, file_path: Path, fmt: str | None, num: int):
    while True:
        console.print()
        ai_info = analyze_file(file_path)
        ai_status = f"[red]YES - {ai_info.get('ai_tool') or 'Unknown'}[/red]" if ai_info.get("is_ai") else "[green]NO[/green]"
        console.print(Panel(
            f"[bold cyan]#{num}: {file_path.name}[/bold cyan]\n"
            f"AI: {ai_status}  |  Size: {_fmt_size(file_path.stat().st_size)}",
            border_style="blue"
        ))

        table = Table(box=box.SIMPLE, style="bold")
        table.add_column("Option", style="dim", width=6)
        table.add_column("Action", style="cyan")
        table.add_row("[1]", "Info - Show ALL metadata")
        table.add_row("[2]", "Clean - Strip AI metadata → output/ folder")
        table.add_row("[3]", "Data Manipulate - Modify metadata")
        table.add_row("[4]", "← Back to scan results")
        table.add_row("[5]", "Exit")
        console.print(table)

        try:
            action = click.prompt("Choose", default="", show_default=False).strip().lower()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Back to scan results.[/yellow]")
            return

        if action in ("1", "info"):
            _show_info(console, file_path, fmt)
        elif action in ("2", "clean"):
            _clean_image(console, file_path, fmt)
        elif action in ("3", "data"):
            _data_manipulate(console, file_path, fmt)
        elif action in ("4", "back"):
            return
        elif action in ("5", "exit"):
            console.print("[yellow]Exited.[/yellow]")
            raise SystemExit(0)
        else:
            console.print("[red]Invalid option.[/red]")


def _process_batch(console: Console, files: list[Path]):
    while True:
        console.print()
        console.print(Panel(
            f"[bold cyan]Batch mode[/bold cyan] - {len(files)} images selected\n"
            f"All results will be saved to the output/ folder",
            border_style="blue"
        ))

        table = Table(box=box.SIMPLE, style="bold")
        table.add_column("Option", style="dim", width=6)
        table.add_column("Action", style="cyan")
        table.add_row("[1]", "Info - Show ALL metadata for all selected")
        table.add_row("[2]", "Clean - Strip AI metadata for all → output/ folder")
        table.add_row("[3]", "Data Manipulate - Modify metadata for all")
        table.add_row("[4]", "← Back to scan results")
        table.add_row("[5]", "Exit")
        console.print(table)

        try:
            action = click.prompt("Choose", default="", show_default=False).strip().lower()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Back to scan results.[/yellow]")
            return

        if action in ("1", "info"):
            _batch_info(console, files)
        elif action in ("2", "clean"):
            _run_batch_action(console, files, "clean", "Cleaning")
        elif action in ("3", "data"):
            _batch_data_manipulate(console, files)
        elif action in ("4", "back"):
            return
        elif action in ("5", "exit"):
            console.print("[yellow]Exited.[/yellow]")
            raise SystemExit(0)
        else:
            console.print("[red]Invalid option.[/red]")


def _batch_info(console: Console, files: list[Path]):
    from metascrub.dumper import dump_image
    from metascrub.formatter import print_dump
    for f in files:
        console.print(f"\n[bold cyan]── {f.name} ──[/bold cyan]")
        try:
            print_dump(console, dump_image(f))
        except Exception as e:
            console.print(f"[red]Error: {e}[/red]")
    click.pause("Press any key to continue...")


def _batch_data_manipulate(console: Console, files: list[Path]):
    while True:
        console.print()
        console.print(f"[bold]Data Manipulation - [cyan]{len(files)} images[/cyan][/bold]")
        table = Table(box=box.SIMPLE)
        table.add_column("Option", style="dim", width=8)
        table.add_column("Action", style="cyan")
        table.add_row("[A]", "Auto Organic - inject realistic camera EXIF for all")
        table.add_row("[C]", "Custom Edit - type metadata once, apply to all")
        table.add_row("[D]", "Add Design App - Photoshop/Procreate/Canva style")
        table.add_row("[B]", "← Back")
        console.print(table)

        try:
            action = click.prompt("Choose", default="", show_default=False).strip().lower()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Back.[/yellow]")
            return

        if action in ("a", "auto"):
            _run_batch_action(console, files, "organic", "Injecting organic EXIF")
        elif action in ("c", "custom"):
            params = _prompt_custom_exif(
                console, f"Custom EXIF (applied to all {len(files)} images)"
            )
            if params is None:
                continue
            _run_batch_action(
                console, files, "custom", "Injecting custom EXIF", custom_params=params
            )
        elif action in ("d", "design"):
            _run_batch_action(console, files, "design", "Injecting design-app metadata")
        elif action in ("b", "back"):
            return
        else:
            console.print("[red]Invalid option.[/red]")


def _run_batch_action(
    console: Console,
    files: list[Path],
    action: str,
    label: str,
    custom_params: dict | None = None,
):
    out_dir = Path("output").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    with Progress(
        SpinnerColumn(),
        TextColumn("[cyan]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        console=console,
    ) as progress:
        task = progress.add_task(f"{label}...", total=len(files))

        def on_progress(i: int, total: int, result):
            progress.update(
                task, advance=1,
                description=f"{label} ({i}/{total}): {result.source.name}",
            )

        results = process_batch(
            files, out_dir, action,
            custom_params=custom_params,
            on_progress=on_progress,
        )

    saved = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]

    console.print()
    summary = Table(
        box=box.SIMPLE,
        title=f"{label} - {len(saved)} saved, {len(failed)} failed",
    )
    summary.add_column("File", style="cyan")
    summary.add_column("Result")
    for r in results:
        if r.ok:
            summary.add_row(r.source.name, f"[green]→ output/{r.output.name}[/green]")
        else:
            summary.add_row(f"[red]{r.source.name}[/red]", f"[red]✗ {r.error}[/red]")
    console.print(summary)
    console.print(f"[green]Saved {len(saved)} image(s) to {out_dir}[/green]")
    if failed:
        console.print(f"[red]{len(failed)} image(s) failed.[/red]")

    click.pause("Press any key to continue...")


def _prompt_custom_exif(console: Console, title: str) -> dict | None:
    console.print(f"  [bold]{title}:[/bold]")
    console.print("  (press Enter to skip any field, or Ctrl+C to cancel at any time)")

    try:
        make = click.prompt("    Camera Make", default="").strip()
        model = click.prompt("    Camera Model", default="").strip()
        lens = click.prompt("    Lens", default="").strip()
        software = click.prompt("    Software", default="").strip()
        date_str = click.prompt("    Date/Time (YYYY:MM:DD HH:MM:SS)", default="").strip()
        iso_raw = click.prompt("    ISO", default="").strip()
        fstop_raw = click.prompt("    F-Stop (e.g. 2.8)", default="").strip()
        shutter_raw = click.prompt("    Shutter Speed (e.g. 1/250)", default="").strip()
        focal_raw = click.prompt("    Focal Length (e.g. 50)", default="").strip()
        description = click.prompt("    Image Description", default="").strip()
        artist = click.prompt("    Artist", default="").strip()
        copyright_s = click.prompt("    Copyright", default="").strip()
    except (KeyboardInterrupt, EOFError):
        console.print("\n[yellow]Cancelled custom edit.[/yellow]")
        return None

    iso = int(iso_raw) if iso_raw.isdigit() else None
    focal = (int(focal_raw), 1) if focal_raw.isdigit() else None
    fnumber_val = None
    if fstop_raw:
        try:
            fval = float(fstop_raw)
            fnumber_val = (int(fval * 10), 10)
        except ValueError:
            pass
    shutter_val = None
    if shutter_raw:
        try:
            if "/" in shutter_raw:
                num, den = shutter_raw.split("/")
                shutter_val = (int(num), int(den))
            else:
                shutter_val = (1, int(shutter_raw))
        except ValueError:
            pass

    return {
        "make": make or None,
        "model": model or None,
        "lens": lens or None,
        "software": software or None,
        "date_str": date_str or None,
        "iso": iso,
        "fnumber": fnumber_val,
        "shutter": shutter_val,
        "focal": focal,
        "description": description or None,
        "artist": artist or None,
        "copyright_s": copyright_s or None,
    }


def _show_info(console: Console, file_path: Path, fmt: str | None):
    from metascrub.dumper import dump_image
    from metascrub.formatter import print_dump
    try:
        data = dump_image(file_path)
        print_dump(console, data)
    except Exception as e:
        console.print(f"[red]Error: {e}[/red]")
    click.pause("Press any key to continue...")


def _clean_image(console: Console, file_path: Path, fmt: str | None):
    from metascrub.dumper import dump_image
    out_dir = Path("output").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Prompt for output name
    default_name = f"{file_path.stem}_cleaned"
    custom_name = _prompt_filename(console, "Output filename (without extension)", default=default_name)
    if custom_name is None:
        return
    if not custom_name:
        custom_name = default_name
    out_name = f"{custom_name}{file_path.suffix}"
    out_path = out_dir / out_name

    if out_path.exists():
        if not click.confirm(f"[yellow]{out_name}[/yellow] exists. Overwrite?", default=False):
            console.print("[yellow]Skipped.[/yellow]")
            return

    console.print(f"Cleaning [cyan]{file_path.name}[/cyan] ...")

    try:
        cleaned = clean_file(file_path, in_place=False,
                             output_dir=out_dir)
        dest = out_dir / out_name
        if cleaned != dest:
            if dest.exists():
                dest.unlink()
            cleaned.rename(dest)
            cleaned = dest

        console.print(f"[green]Saved:[/green] {cleaned}")
        console.print()

        # Show remaining metadata
        remaining = analyze_file(cleaned)
        if remaining.get("is_ai"):
            console.print(f"[yellow]⚠ AI metadata may remain: {remaining.get('ai_tool')}[/yellow]")
        else:
            console.print("[green]✓ No AI metadata detected[/green]")

        meta = dump_image(cleaned)
        exif_count = 0
        for ifd_name, ifd_data in meta.get('exif', {}).items():
            if isinstance(ifd_data, dict):
                exif_count += len(ifd_data.get('tags', {}))
        if exif_count:
            console.print(f"[blue]Metadata:[/blue] {exif_count} EXIF tags remain")
        else:
            console.print("[blue]Metadata:[/blue] Fully stripped")

        if meta.get('text_chunks'):
            console.print(f"[blue]Text chunks:[/blue] {len(meta['text_chunks'])}")
        if meta.get('c2pa'):
            console.print(f"[blue]C2PA:[/blue] Present - not fully stripped")
        if meta.get('camera'):
            console.print(f"[blue]Camera:[/blue] {meta['camera'].get('make', '?')} {meta['camera'].get('model', '?')}")
    except Exception as e:
        console.print(f"[red]Error:[/red] {e}")

    click.pause("Press any key to continue...")


def _data_manipulate(console: Console, file_path: Path, fmt: str | None):
    from metascrub.cleaner import clean_image
    while True:
        console.print()
        console.print(f"[bold]Data Manipulation - [cyan]{file_path.name}[/cyan][/bold]")
        table = Table(box=box.SIMPLE)
        table.add_column("Option", style="dim", width=8)
        table.add_column("Action", style="cyan")
        table.add_row("[A]", "Auto Organic - inject realistic camera EXIF")
        table.add_row("[C]", "Custom Edit - manually type all metadata")
        table.add_row("[D]", "Add Design App - Photoshop/Procreate/Canva style")
        table.add_row("[B]", "← Back")
        console.print(table)

        try:
            action = click.prompt("Choose", default="", show_default=False).strip().lower()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Back.[/yellow]")
            return
        out_dir = Path("output").resolve()
        out_dir.mkdir(parents=True, exist_ok=True)

        if action in ("a", "auto"):
            default_name = f"{file_path.stem}_organic"
            name = _prompt_filename(console, "Output filename", default=default_name)
            if name is None:
                continue
            if not name:
                name = default_name
            out_path = out_dir / f"{name}{file_path.suffix}"

            data = file_path.read_bytes()
            w, h = _get_image_dimensions(file_path, fmt)
            blob = make_organic_exif_blob(w, h)
            cleaned = clean_image(data, fmt, exif_blob=blob)
            out_path.write_bytes(cleaned)
            console.print(f"[green]✓ Organic EXIF injected → {out_path}[/green]")
            click.pause("Press any key to continue...")

        elif action in ("c", "custom"):
            params = _prompt_custom_exif(
                console, f"Custom EXIF for [cyan]{file_path.name}[/cyan]"
            )
            if params is None:
                continue
            w, h = _get_image_dimensions(file_path, fmt)
            blob = make_custom_exif_blob(width=w, height=h, **params)

            default_name = f"{file_path.stem}_custom"
            name = _prompt_filename(console, "Output filename", default=default_name)
            if name is None:
                continue
            if not name:
                name = default_name
            out_path = out_dir / f"{name}{file_path.suffix}"

            data = file_path.read_bytes()
            cleaned = clean_image(data, fmt, exif_blob=blob)
            out_path.write_bytes(cleaned)
            console.print(f"[green]✓ Custom EXIF injected → {out_path}[/green]")
            click.pause("Press any key to continue...")

        elif action in ("d", "design"):
            default_name = f"{file_path.stem}_design"
            name = _prompt_filename(console, "Output filename", default=default_name)
            if name is None:
                continue
            if not name:
                name = default_name
            out_path = out_dir / f"{name}{file_path.suffix}"

            data = file_path.read_bytes()
            w, h = _get_image_dimensions(file_path, fmt)
            blob = make_design_exif_blob(w, h)
            cleaned = clean_image(data, fmt, exif_blob=blob)
            out_path.write_bytes(cleaned)
            console.print(f"[green]✓ Design-app metadata injected → {out_path}[/green]")
            click.pause("Press any key to continue...")

        elif action in ("b", "back"):
            return
        else:
            console.print("[red]Invalid option.[/red]")


def _parse_selection(choice: str, total: int) -> list[int]:
    if not choice:
        return []
    selected = set()
    parts = [p.strip() for p in choice.split(",")]
    for part in parts:
        if not part:
            continue
        m = re.match(r"^(\d+)-(\d+)$", part)
        if m:
            start, end = int(m.group(1)), int(m.group(2))
            selected.update(range(max(1, start), min(total, end) + 1))
        elif part.isdigit():
            n = int(part)
            if 1 <= n <= total:
                selected.add(n)
    return sorted(s - 1 for s in selected if 1 <= s <= total)


def _get_image_dimensions(path: Path, fmt: str | None) -> tuple:
    try:
        from PIL import Image
        img = Image.open(path)
        return img.size
    except Exception:
        return None, None
