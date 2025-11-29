"""File transfer commands for sending/receiving files between hosts."""

import asyncio
import os
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)

from ..api.transfer import TransferClient
from ..client import APIClient, APIError
from ..ws import TransferError, receive_file, send_file

app = typer.Typer(
    help="Transfer files between local machine and remote hosts",
    no_args_is_help=True,
)
console = Console()


def _format_size(size: int) -> str:
    """Format file size in human-readable format."""
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size < 1024:
            return f"{size:.1f} {unit}" if size != int(size) else f"{int(size)} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


@app.command()
def send(
    file_path: str = typer.Argument(..., help="Path to the file to send"),
    timeout: int = typer.Option(
        300, "--timeout", "-t", help="Timeout in seconds waiting for receiver"
    ),
) -> None:
    """Send a file to a remote host.

    Creates a transfer session and waits for the receiver to connect.
    The receiver must run 'prime ft receive <code>' with the provided code.

    Example:
        prime ft send ./my_model.pt
    """
    try:
        # Validate file exists
        path = Path(file_path).resolve()
        if not path.exists():
            console.print(f"[red]Error: File not found: {file_path}[/red]")
            raise typer.Exit(1)

        if not path.is_file():
            console.print(f"[red]Error: Not a file: {file_path}[/red]")
            raise typer.Exit(1)

        filesize = os.path.getsize(path)
        filename = path.name

        console.print(f"Sending '{filename}' ({_format_size(filesize)})")

        # Create API client and transfer session
        base_client = APIClient()
        transfer_client = TransferClient(base_client)

        with console.status("[bold blue]Creating transfer session...", spinner="dots"):
            session = transfer_client.create_session(filename=filename, filesize=filesize)

        # Display transfer code
        console.print(f"Code is: [bold cyan]{session.code}[/bold cyan]")
        console.print("\nOn the other computer run\n")
        console.print(f"[bold]prime ft receive {session.code}[/bold]\n")

        # Get API key for WebSocket auth
        api_key = base_client.api_key
        if not api_key:
            console.print("[red]Error: No API key configured[/red]")
            raise typer.Exit(1)

        # Create progress bar
        progress = Progress(
            TextColumn("[bold blue]{task.description}"),
            BarColumn(),
            DownloadColumn(),
            TransferSpeedColumn(),
            TimeRemainingColumn(),
            console=console,
        )

        task_id = None

        def on_progress(bytes_sent: int, total_bytes: int) -> None:
            nonlocal task_id
            if task_id is not None:
                progress.update(task_id, completed=bytes_sent)

        # Run the async transfer
        async def do_transfer() -> None:
            nonlocal task_id
            with progress:
                task_id = progress.add_task(filename, total=filesize)
                await send_file(
                    ws_url=session.ws_url,
                    filepath=path,
                    api_key=api_key,
                    session_id=session.id,
                    on_progress=on_progress,
                )

        try:
            asyncio.run(do_transfer())
            console.print(f"\n[green]Successfully sent '{filename}'[/green]")

            # Mark session as complete
            try:
                transfer_client.complete_session(session.id)
            except APIError:
                pass  # Best effort

        except TransferError as e:
            console.print(f"\n[red]Transfer failed: {e}[/red]")
            try:
                transfer_client.cancel_session(session.id)
            except APIError:
                pass
            raise typer.Exit(1)
        except KeyboardInterrupt:
            console.print("\n[yellow]Transfer cancelled[/yellow]")
            try:
                transfer_client.cancel_session(session.id)
            except APIError:
                pass
            raise typer.Exit(1)

    except APIError as e:
        console.print(f"[red]Error: {e}[/red]")
        raise typer.Exit(1)
    except Exception as e:
        if isinstance(e, (typer.Exit, KeyboardInterrupt)):
            raise
        console.print(f"[red]Unexpected error: {e}[/red]")
        import traceback

        traceback.print_exc()
        raise typer.Exit(1)


@app.command()
def receive(
    code: str = typer.Argument(..., help="Transfer code from the sender"),
    output: Optional[str] = typer.Option(
        None, "--output", "-o", help="Output file path (defaults to current directory)"
    ),
) -> None:
    """Receive a file from a remote host.

    Use the transfer code provided by the sender.

    Example:
        prime ft receive majestic-penguin-for-you-4729
        prime ft receive fluffy-dragon-my-king-1337 -o ./downloads/
    """
    try:
        # Create API client
        base_client = APIClient()
        transfer_client = TransferClient(base_client)

        # Get session details
        with console.status("[bold blue]Connecting to transfer session...", spinner="dots"):
            session = transfer_client.get_session(code)

        filename = session.filename or "received_file"
        filesize = session.filesize or 0

        console.print(f"Receiving '{filename}' ({_format_size(filesize)})")

        # Determine output path
        if output:
            output_path = Path(output).resolve()
            if output_path.is_dir():
                output_path = output_path / filename
        else:
            output_path = Path.cwd() / filename

        # Ensure parent directory exists
        output_path.parent.mkdir(parents=True, exist_ok=True)

        # Get API key for WebSocket auth
        api_key = base_client.api_key
        if not api_key:
            console.print("[red]Error: No API key configured[/red]")
            raise typer.Exit(1)

        # Create progress bar
        progress = Progress(
            TextColumn("[bold blue]{task.description}"),
            BarColumn(),
            DownloadColumn(),
            TransferSpeedColumn(),
            TimeRemainingColumn(),
            console=console,
        )

        task_id = None

        def on_progress(bytes_received: int, total_bytes: int) -> None:
            nonlocal task_id
            if task_id is not None:
                progress.update(task_id, completed=bytes_received)

        # Run the async transfer
        async def do_receive() -> Path:
            nonlocal task_id
            with progress:
                task_id = progress.add_task(filename, total=filesize)
                return await receive_file(
                    ws_url=session.ws_url,
                    output_path=output_path,
                    api_key=api_key,
                    session_id=session.id,
                    expected_size=filesize,
                    on_progress=on_progress,
                )

        try:
            saved_path = asyncio.run(do_receive())
            console.print(f"\n[green]Successfully received '{saved_path}'[/green]")

        except TransferError as e:
            console.print(f"\n[red]Transfer failed: {e}[/red]")
            raise typer.Exit(1)
        except KeyboardInterrupt:
            console.print("\n[yellow]Transfer cancelled[/yellow]")
            # Clean up partial file
            if output_path.exists():
                try:
                    output_path.unlink()
                except OSError:
                    pass
            raise typer.Exit(1)

    except APIError as e:
        console.print(f"[red]Error: {e}[/red]")
        raise typer.Exit(1)
    except Exception as e:
        if isinstance(e, (typer.Exit, KeyboardInterrupt)):
            raise
        console.print(f"[red]Unexpected error: {e}[/red]")
        import traceback

        traceback.print_exc()
        raise typer.Exit(1)


@app.command()
def status(
    code: str = typer.Argument(..., help="Transfer code to check"),
) -> None:
    """Check the status of a transfer session.

    Example:
        prime ft status majestic-penguin-for-you-4729
    """
    try:
        base_client = APIClient()
        transfer_client = TransferClient(base_client)

        session = transfer_client.get_session(code)

        console.print(f"\n[bold]Transfer Session: {session.code}[/bold]")
        console.print(f"  Status: {session.status}")
        if session.filename:
            console.print(f"  Filename: {session.filename}")
        if session.filesize:
            console.print(f"  Size: {_format_size(session.filesize)}")
        console.print(f"  Created: {session.created_at}")
        console.print(f"  Expires: {session.expires_at}")

    except APIError as e:
        console.print(f"[red]Error: {e}[/red]")
        raise typer.Exit(1)


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host", "-h", help="Host to bind to"),
    port: int = typer.Option(8765, "--port", "-p", help="WebSocket port"),
    api_port: int = typer.Option(8766, "--api-port", help="HTTP API port"),
) -> None:
    """Start a local relay server for testing file transfers.

    This runs a local WebSocket relay that simulates the Prime backend,
    allowing you to test send/receive commands locally.

    Example:
        Terminal 1: prime ft serve
        Terminal 2: PRIME_BASE_URL=http://127.0.0.1:8766 prime ft send ./file.txt
        Terminal 3: PRIME_BASE_URL=http://127.0.0.1:8766 prime ft receive <code>
    """
    from ..testing.ft_relay_server import run_relay_server

    run_relay_server(host=host, port=port, api_port=api_port)

