"""WebSocket file streaming utilities for file transfer."""

import asyncio
import json
import os
from enum import Enum
from pathlib import Path
from typing import AsyncGenerator, Callable, Optional

import websockets
from websockets import ClientConnection

# Default chunk size: 64KB for efficient streaming
DEFAULT_CHUNK_SIZE = 64 * 1024

# Maximum retries for transient failures
MAX_RETRIES = 3

# Timeout for WebSocket operations (seconds)
WS_TIMEOUT = 30


class MessageType(str, Enum):
    """WebSocket message types for file transfer protocol."""

    # Sender -> Relay
    FILE_META = "file_meta"
    FILE_CHUNK = "file_chunk"
    FILE_COMPLETE = "file_complete"

    # Relay -> Receiver
    TRANSFER_READY = "transfer_ready"

    # Bidirectional
    ACK = "ack"
    ERROR = "error"
    PING = "ping"
    PONG = "pong"


class TransferError(Exception):
    """Exception raised during file transfer."""

    pass


async def _read_file_chunks(
    filepath: Path,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> AsyncGenerator[bytes, None]:
    """Read file in chunks asynchronously.

    Args:
        filepath: Path to the file to read
        chunk_size: Size of each chunk in bytes

    Yields:
        File chunks as bytes
    """
    loop = asyncio.get_event_loop()

    def _read_chunk(f, size: int) -> bytes:
        return f.read(size)

    with open(filepath, "rb") as f:
        while True:
            chunk = await loop.run_in_executor(None, _read_chunk, f, chunk_size)
            if not chunk:
                break
            yield chunk


async def send_file(
    ws_url: str,
    filepath: Path,
    api_key: str,
    session_id: str,
    on_progress: Optional[Callable[[int, int], None]] = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> None:
    """Send a file over WebSocket.

    Args:
        ws_url: WebSocket URL from transfer session
        filepath: Path to the file to send
        api_key: API key for authentication
        session_id: Transfer session ID
        on_progress: Optional callback(bytes_sent, total_bytes) for progress updates
        chunk_size: Size of each chunk in bytes

    Raises:
        TransferError: If transfer fails
    """
    filesize = os.path.getsize(filepath)
    filename = filepath.name
    bytes_sent = 0

    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-Session-Id": session_id,
    }

    try:
        async with websockets.connect(
            ws_url,
            additional_headers=headers,
            max_size=None,  # No limit on message size
            ping_interval=20,
            ping_timeout=WS_TIMEOUT,
        ) as ws:
            # Send file metadata
            meta_msg = json.dumps(
                {
                    "type": MessageType.FILE_META.value,
                    "filename": filename,
                    "filesize": filesize,
                }
            )
            await ws.send(meta_msg)

            # Wait for acknowledgment
            response = await asyncio.wait_for(ws.recv(), timeout=WS_TIMEOUT)
            msg = json.loads(response)
            if msg.get("type") == MessageType.ERROR.value:
                raise TransferError(msg.get("message", "Unknown error"))
            if msg.get("type") != MessageType.ACK.value:
                raise TransferError(f"Unexpected response: {msg}")

            # Stream file chunks
            chunk_index = 0
            async for chunk in _read_file_chunks(filepath, chunk_size):
                # Send chunk as binary with header
                header = json.dumps(
                    {
                        "type": MessageType.FILE_CHUNK.value,
                        "index": chunk_index,
                        "size": len(chunk),
                    }
                ).encode("utf-8")

                # Protocol: 4-byte header length + header + chunk data
                header_len = len(header).to_bytes(4, "big")
                await ws.send(header_len + header + chunk)

                bytes_sent += len(chunk)
                chunk_index += 1

                if on_progress:
                    on_progress(bytes_sent, filesize)

            # Send completion message
            complete_msg = json.dumps(
                {
                    "type": MessageType.FILE_COMPLETE.value,
                    "total_chunks": chunk_index,
                    "total_bytes": bytes_sent,
                }
            )
            await ws.send(complete_msg)

            # Wait for final acknowledgment
            response = await asyncio.wait_for(ws.recv(), timeout=WS_TIMEOUT)
            msg = json.loads(response)
            if msg.get("type") == MessageType.ERROR.value:
                raise TransferError(msg.get("message", "Transfer failed"))
            if msg.get("type") != MessageType.ACK.value:
                raise TransferError(f"Transfer not acknowledged: {msg}")

    except websockets.exceptions.ConnectionClosed as e:
        raise TransferError(f"Connection closed unexpectedly: {e}") from e
    except asyncio.TimeoutError as e:
        raise TransferError("Transfer timed out waiting for response") from e
    except Exception as e:
        if isinstance(e, TransferError):
            raise
        raise TransferError(f"Transfer failed: {e}") from e


async def receive_file(
    ws_url: str,
    output_path: Path,
    api_key: str,
    session_id: str,
    expected_size: Optional[int] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> Path:
    """Receive a file over WebSocket.

    Args:
        ws_url: WebSocket URL from transfer session
        output_path: Path where the file will be saved
        api_key: API key for authentication
        session_id: Transfer session ID
        expected_size: Expected file size in bytes (for progress calculation)
        on_progress: Optional callback(bytes_received, total_bytes) for progress updates

    Returns:
        Path to the saved file

    Raises:
        TransferError: If transfer fails
    """
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-Session-Id": session_id,
        "X-Role": "receiver",
    }

    bytes_received = 0
    total_size = expected_size or 0

    try:
        async with websockets.connect(
            ws_url,
            additional_headers=headers,
            max_size=None,
            ping_interval=20,
            ping_timeout=WS_TIMEOUT,
        ) as ws:
            # Wait for transfer ready or file meta
            response = await asyncio.wait_for(ws.recv(), timeout=WS_TIMEOUT * 2)

            # Handle text messages (JSON)
            if isinstance(response, str):
                msg = json.loads(response)
            else:
                # Binary message - parse header
                msg = _parse_binary_message(response)

            if msg.get("type") == MessageType.ERROR.value:
                raise TransferError(msg.get("message", "Unknown error"))

            # Get file metadata
            if msg.get("type") == MessageType.FILE_META.value:
                filename = msg.get("filename", output_path.name)
                total_size = msg.get("filesize", 0)

                # If output_path is a directory, use the filename from metadata
                if output_path.is_dir():
                    output_path = output_path / filename

                # Send acknowledgment
                await ws.send(json.dumps({"type": MessageType.ACK.value}))

            # Open file for writing
            transfer_complete = False
            with open(output_path, "wb") as f:
                while True:
                    try:
                        data = await asyncio.wait_for(ws.recv(), timeout=WS_TIMEOUT)
                    except asyncio.TimeoutError:
                        raise TransferError("Timeout waiting for data")
                    except websockets.exceptions.ConnectionClosed as e:
                        # Clean close (1000) after receiving data is OK
                        if e.code == 1000 and bytes_received > 0:
                            transfer_complete = True
                            break
                        raise

                    # Handle text messages
                    if isinstance(data, str):
                        msg = json.loads(data)
                        if msg.get("type") == MessageType.FILE_COMPLETE.value:
                            # Send final acknowledgment
                            try:
                                await ws.send(json.dumps({"type": MessageType.ACK.value}))
                            except websockets.exceptions.ConnectionClosed:
                                pass  # Server may close before we can ACK
                            transfer_complete = True
                            break
                        elif msg.get("type") == MessageType.ERROR.value:
                            raise TransferError(msg.get("message", "Transfer error"))
                        elif msg.get("type") == MessageType.PING.value:
                            await ws.send(json.dumps({"type": MessageType.PONG.value}))
                            continue
                        continue

                    # Binary message - extract chunk
                    header_len = int.from_bytes(data[:4], "big")
                    header = json.loads(data[4 : 4 + header_len].decode("utf-8"))
                    chunk = data[4 + header_len :]

                    if header.get("type") != MessageType.FILE_CHUNK.value:
                        continue

                    f.write(chunk)
                    bytes_received += len(chunk)

                    if on_progress and total_size > 0:
                        on_progress(bytes_received, total_size)

            if not transfer_complete and bytes_received == 0:
                raise TransferError("No data received")

            return output_path

    except websockets.exceptions.ConnectionClosed as e:
        # Clean close with data received is success
        if e.code == 1000 and bytes_received > 0:
            return output_path
        raise TransferError(f"Connection closed unexpectedly: {e}") from e
    except asyncio.TimeoutError as e:
        raise TransferError("Transfer timed out") from e
    except Exception as e:
        if isinstance(e, TransferError):
            raise
        raise TransferError(f"Transfer failed: {e}") from e


def _parse_binary_message(data: bytes) -> dict:
    """Parse a binary WebSocket message.

    Args:
        data: Raw binary data

    Returns:
        Parsed message dict
    """
    try:
        header_len = int.from_bytes(data[:4], "big")
        header = json.loads(data[4 : 4 + header_len].decode("utf-8"))
        return header
    except Exception:
        return {}


async def wait_for_receiver(
    ws: ClientConnection,
    timeout: float = 300,
) -> bool:
    """Wait for a receiver to connect to the transfer session.

    Args:
        ws: WebSocket connection
        timeout: Maximum time to wait in seconds

    Returns:
        True if receiver connected, False if timed out
    """
    try:
        response = await asyncio.wait_for(ws.recv(), timeout=timeout)
        msg = json.loads(response)
        return msg.get("type") == MessageType.TRANSFER_READY.value
    except asyncio.TimeoutError:
        return False

