"""Local file transfer relay server for testing.

This is a development/testing tool that runs a local WebSocket relay server,
allowing you to test the `prime ft send` and `prime ft receive` commands
without needing the actual Prime backend.

Usage:
    Terminal 1: prime ft serve
    Terminal 2: prime ft send ./myfile.txt
    Terminal 3: prime ft receive <code>
"""

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, Optional

import websockets
from rich.console import Console
from websockets.server import serve

from ..helper.code_generator import generate_transfer_code

console = Console()


@dataclass
class TransferSession:
    """Represents an active transfer session."""

    id: str
    code: str
    filename: Optional[str] = None
    filesize: Optional[int] = None
    status: str = "pending"
    created_at: float = field(default_factory=time.time)
    sender_ws: Optional[websockets.WebSocketServerProtocol] = None
    receiver_ws: Optional[websockets.WebSocketServerProtocol] = None
    # Buffer for storing data until receiver connects
    data_buffer: list = field(default_factory=list)
    transfer_complete: bool = False


# Global session store
sessions: Dict[str, TransferSession] = {}
sessions_by_code: Dict[str, TransferSession] = {}


async def handle_connection(websocket: websockets.WebSocketServerProtocol) -> None:
    """Handle incoming WebSocket connections."""
    session_id = websocket.request_headers.get("X-Session-Id")
    role = websocket.request_headers.get("X-Role", "sender")

    if not session_id:
        await websocket.close(1008, "Missing X-Session-Id header")
        return

    session = sessions.get(session_id)
    if not session:
        await websocket.close(1008, f"Session not found: {session_id}")
        return

    console.print(f"[blue]{role.capitalize()} connected to session {session.code}[/blue]")

    if role == "receiver":
        session.receiver_ws = websocket
        session.status = "connected"
        console.print(f"[blue]Receiver connected to session {session.code}[/blue]")

        # Notify sender that receiver is ready (if still connected)
        if session.sender_ws:
            try:
                await session.sender_ws.send(
                    json.dumps({"type": "transfer_ready", "receiver": "connected"})
                )
            except Exception:
                pass

        try:
            # First, send any buffered data to the receiver
            if session.data_buffer:
                console.print(
                    f"[cyan]Sending {len(session.data_buffer)} buffered messages...[/cyan]"
                )
                for buffered_msg in session.data_buffer:
                    await websocket.send(buffered_msg)

                # If transfer was already complete, we're done
                if session.transfer_complete:
                    console.print("[green]Receiver got all data![/green]")
                    # Clean up session
                    if session.id in sessions:
                        del sessions[session.id]
                    if session.code in sessions_by_code:
                        del sessions_by_code[session.code]
                    return

            # Otherwise, relay live data from sender to receiver
            while True:
                if session.sender_ws:
                    try:
                        data = await asyncio.wait_for(session.sender_ws.recv(), timeout=1.0)
                        await websocket.send(data)
                    except asyncio.TimeoutError:
                        continue
                    except websockets.exceptions.ConnectionClosed:
                        break
                else:
                    await asyncio.sleep(0.1)
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            session.receiver_ws = None

    else:  # sender
        session.sender_ws = websocket
        session.status = "waiting"

        try:
            # Wait for messages from sender and relay to receiver
            async for message in websocket:
                # Parse message to update session metadata
                if isinstance(message, str):
                    try:
                        msg = json.loads(message)
                        if msg.get("type") == "file_meta":
                            session.filename = msg.get("filename")
                            session.filesize = msg.get("filesize")
                            console.print(
                                f"[green]File: {session.filename} "
                                f"({session.filesize} bytes)[/green]"
                            )

                            # Buffer the metadata
                            session.data_buffer.append(message)

                            # Send ACK
                            await websocket.send(json.dumps({"type": "ack"}))
                            continue

                        elif msg.get("type") == "file_complete":
                            session.transfer_complete = True
                            session.data_buffer.append(message)
                            console.print(
                                "[green]Transfer complete! "
                                "Waiting for receiver to download...[/green]"
                            )
                            await websocket.send(json.dumps({"type": "ack"}))
                            # Don't clean up - let receiver get the data
                            break
                    except json.JSONDecodeError:
                        pass

                # Buffer all data
                session.data_buffer.append(message)

                # Also relay to receiver if already connected
                if session.receiver_ws:
                    try:
                        await session.receiver_ws.send(message)
                    except websockets.exceptions.ConnectionClosed:
                        session.receiver_ws = None

        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            session.sender_ws = None


def create_session() -> TransferSession:
    """Create a new transfer session."""
    session_id = str(uuid.uuid4())
    code = generate_transfer_code()

    session = TransferSession(id=session_id, code=code)
    sessions[session_id] = session
    sessions_by_code[code] = session

    return session


def get_session_by_code(code: str) -> Optional[TransferSession]:
    """Get a session by its transfer code."""
    return sessions_by_code.get(code)


def run_relay_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    api_port: int = 8766,
) -> None:
    """Start the local file transfer relay server.

    This runs a WebSocket server that relays file data between sender and receiver.
    Use this for testing the file transfer commands locally.

    Args:
        host: Host to bind to
        port: WebSocket port
        api_port: HTTP API port
    """
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class APIHandler(BaseHTTPRequestHandler):
        """Simple HTTP handler for session management."""

        def log_message(self, format: str, *args: object) -> None:
            pass  # Suppress default logging

        def do_POST(self) -> None:
            if self.path == "/api/v1/transfer/sessions":
                content_length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(content_length)

                try:
                    data = json.loads(body) if body else {}
                except json.JSONDecodeError:
                    data = {}

                session = create_session()
                session.filename = data.get("filename")
                session.filesize = data.get("filesize")

                response = {
                    "id": session.id,
                    "code": session.code,
                    "status": session.status,
                    "filename": session.filename,
                    "filesize": session.filesize,
                    "wsUrl": f"ws://{host}:{port}",
                    "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "expiresAt": time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600)
                    ),
                }

                console.print(f"[cyan]Created session: {session.code}[/cyan]")

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(response).encode())

            elif self.path.startswith("/api/v1/transfer/sessions/") and self.path.endswith(
                "/complete"
            ):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "completed"}).encode())

            else:
                self.send_response(404)
                self.end_headers()

        def do_GET(self) -> None:
            if self.path.startswith("/api/v1/transfer/sessions/"):
                code = self.path.split("/")[-1]
                session = get_session_by_code(code)

                if session:
                    response = {
                        "id": session.id,
                        "code": session.code,
                        "status": session.status,
                        "filename": session.filename,
                        "filesize": session.filesize,
                        "wsUrl": f"ws://{host}:{port}",
                        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "expiresAt": time.strftime(
                            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600)
                        ),
                    }

                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(response).encode())
                else:
                    self.send_response(404)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(
                        json.dumps({"detail": f"Session not found: {code}"}).encode()
                    )
            else:
                self.send_response(404)
                self.end_headers()

        def do_DELETE(self) -> None:
            self.send_response(200)
            self.end_headers()

    # Start HTTP API server in a thread
    def run_api_server() -> None:
        httpd = HTTPServer((host, api_port), APIHandler)
        httpd.serve_forever()

    api_thread = threading.Thread(target=run_api_server, daemon=True)
    api_thread.start()

    console.print("\n[bold green]File Transfer Relay Server[/bold green]")
    console.print(f"  WebSocket: ws://{host}:{port}")
    console.print(f"  HTTP API:  http://{host}:{api_port}")
    console.print("\n[dim]To test locally, set environment variable:[/dim]")
    console.print(f"  export PRIME_BASE_URL=http://{host}:{api_port}")
    console.print("\n[dim]Then in another terminal:[/dim]")
    console.print("  prime ft send ./yourfile.txt")
    console.print("\n[dim]Press Ctrl+C to stop[/dim]\n")

    async def main() -> None:
        async with serve(handle_connection, host, port):
            await asyncio.Future()  # Run forever

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        console.print("\n[yellow]Server stopped[/yellow]")

