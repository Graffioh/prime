"""Tests for file transfer functionality."""

import json
from unittest.mock import MagicMock

import pytest
from prime_cli.api.transfer import TransferClient, TransferSession
from prime_cli.helper.code_generator import (
    ADJECTIVES,
    NOUNS,
    PHRASES,
    decode_transfer_code,
    generate_short_code,
    generate_transfer_code,
)
from prime_cli.ws import MessageType, _parse_binary_message


class TestTransferSession:
    """Test TransferSession model."""

    def test_transfer_session_from_dict(self) -> None:
        """Test creating TransferSession from API response."""
        data = {
            "id": "session-123",
            "code": "majestic-penguin-for-you-4729",
            "status": "pending",
            "filename": "test.txt",
            "filesize": 1024,
            "wsUrl": "wss://transfer.example.com/ws/session-123",
            "createdAt": "2024-01-01T00:00:00Z",
            "expiresAt": "2024-01-01T01:00:00Z",
        }
        session = TransferSession.model_validate(data)

        assert session.id == "session-123"
        assert session.code == "majestic-penguin-for-you-4729"
        assert session.status == "pending"
        assert session.filename == "test.txt"
        assert session.filesize == 1024
        assert session.ws_url == "wss://transfer.example.com/ws/session-123"
        assert session.created_at == "2024-01-01T00:00:00Z"
        assert session.expires_at == "2024-01-01T01:00:00Z"

    def test_transfer_session_optional_fields(self) -> None:
        """Test TransferSession with optional fields missing."""
        data = {
            "id": "session-123",
            "code": "8338-galileo-collect-fidel",
            "status": "pending",
            "wsUrl": "wss://transfer.example.com/ws/session-123",
            "createdAt": "2024-01-01T00:00:00Z",
            "expiresAt": "2024-01-01T01:00:00Z",
        }
        session = TransferSession.model_validate(data)

        assert session.filename is None
        assert session.filesize is None


class TestTransferClient:
    """Test TransferClient API methods."""

    def test_create_session(self) -> None:
        """Test creating a transfer session."""
        mock_api = MagicMock()
        mock_api.post.return_value = {
            "id": "session-123",
            "code": "fluffy-dragon-my-king-1337",
            "status": "pending",
            "filename": "test.txt",
            "filesize": 1024,
            "wsUrl": "wss://transfer.example.com/ws/session-123",
            "createdAt": "2024-01-01T00:00:00Z",
            "expiresAt": "2024-01-01T01:00:00Z",
        }

        client = TransferClient(mock_api)
        session = client.create_session(filename="test.txt", filesize=1024)

        mock_api.post.assert_called_once_with(
            "/transfer/sessions",
            json={"filename": "test.txt", "filesize": 1024},
        )
        assert session.code == "fluffy-dragon-my-king-1337"

    def test_get_session(self) -> None:
        """Test getting a transfer session by code."""
        mock_api = MagicMock()
        mock_api.get.return_value = {
            "id": "session-123",
            "code": "sparkly-unicorn-forever-9001",
            "status": "pending",
            "filename": "test.txt",
            "filesize": 1024,
            "wsUrl": "wss://transfer.example.com/ws/session-123",
            "createdAt": "2024-01-01T00:00:00Z",
            "expiresAt": "2024-01-01T01:00:00Z",
        }

        client = TransferClient(mock_api)
        session = client.get_session("sparkly-unicorn-forever-9001")

        mock_api.get.assert_called_once_with("/transfer/sessions/sparkly-unicorn-forever-9001")
        assert session.id == "session-123"


class TestMessageType:
    """Test WebSocket message types."""

    def test_message_type_values(self) -> None:
        """Test message type enum values."""
        assert MessageType.FILE_META.value == "file_meta"
        assert MessageType.FILE_CHUNK.value == "file_chunk"
        assert MessageType.FILE_COMPLETE.value == "file_complete"
        assert MessageType.TRANSFER_READY.value == "transfer_ready"
        assert MessageType.ACK.value == "ack"
        assert MessageType.ERROR.value == "error"


class TestBinaryMessageParsing:
    """Test binary WebSocket message parsing."""

    def test_parse_binary_message(self) -> None:
        """Test parsing a valid binary message."""
        header = {"type": "file_chunk", "index": 0, "size": 100}
        header_bytes = json.dumps(header).encode("utf-8")
        header_len = len(header_bytes).to_bytes(4, "big")
        chunk_data = b"x" * 100

        message = header_len + header_bytes + chunk_data
        parsed = _parse_binary_message(message)

        assert parsed["type"] == "file_chunk"
        assert parsed["index"] == 0
        assert parsed["size"] == 100

    def test_parse_invalid_binary_message(self) -> None:
        """Test parsing an invalid binary message returns empty dict."""
        invalid_message = b"invalid"
        parsed = _parse_binary_message(invalid_message)

        assert parsed == {}

    def test_parse_empty_binary_message(self) -> None:
        """Test parsing an empty binary message returns empty dict."""
        parsed = _parse_binary_message(b"")

        assert parsed == {}


class TestCodeGenerator:
    """Test transfer code generation."""

    def test_word_lists_have_correct_size(self) -> None:
        """Test that word lists have the expected sizes for encoding."""
        assert len(ADJECTIVES) == 256, f"Expected 256 adjectives, got {len(ADJECTIVES)}"
        assert len(NOUNS) == 256, f"Expected 256 nouns, got {len(NOUNS)}"
        assert len(PHRASES) == 64, f"Expected 64 phrases, got {len(PHRASES)}"

    def test_word_lists_are_unique(self) -> None:
        """Test that all words in each list are unique."""
        assert len(ADJECTIVES) == len(set(ADJECTIVES)), "Duplicate adjectives found"
        assert len(NOUNS) == len(set(NOUNS)), "Duplicate nouns found"
        assert len(PHRASES) == len(set(PHRASES)), "Duplicate phrases found"

    def test_generate_transfer_code_format(self) -> None:
        """Test that generated codes have the correct format."""
        code = generate_transfer_code()
        parts = code.split("-")

        # Should have at least 4 parts (phrase may contain hyphens)
        assert len(parts) >= 4, f"Code should have at least 4 parts: {code}"

        # First word should be an adjective
        assert parts[0] in ADJECTIVES, f"First word should be adjective: {parts[0]}"

        # Second word should be a noun
        assert parts[1] in NOUNS, f"Second word should be noun: {parts[1]}"

        # Third word should be an adjective
        assert parts[2] in ADJECTIVES, f"Third word should be adjective: {parts[2]}"

        # Remaining parts should form a valid phrase
        phrase = "-".join(parts[3:])
        assert phrase in PHRASES, f"Phrase should be valid: {phrase}"

    def test_generate_transfer_code_uniqueness(self) -> None:
        """Test that generated codes are unique."""
        codes = set()
        num_codes = 1000

        for _ in range(num_codes):
            code = generate_transfer_code()
            assert code not in codes, f"Duplicate code generated: {code}"
            codes.add(code)

        assert len(codes) == num_codes

    def test_generate_short_code_format(self) -> None:
        """Test that short codes have the correct format."""
        code = generate_short_code()
        parts = code.split("-")

        assert len(parts) == 3, f"Short code should have 3 parts: {code}"
        assert parts[0] in ADJECTIVES, f"First word should be adjective: {parts[0]}"
        assert parts[1] in NOUNS, f"Second word should be noun: {parts[1]}"
        assert len(parts[2]) == 4, f"Suffix should be 4 hex chars: {parts[2]}"

        # Verify suffix is valid hex
        int(parts[2], 16)

    def test_decode_transfer_code(self) -> None:
        """Test that codes can be decoded back to unique IDs."""
        # Generate a code and decode it
        code = generate_transfer_code()
        decoded_id = decode_transfer_code(code)

        # The decoded ID should be a positive integer
        assert isinstance(decoded_id, int)
        assert decoded_id >= 0

    def test_decode_invalid_code_raises(self) -> None:
        """Test that invalid codes raise ValueError."""
        with pytest.raises(ValueError):
            decode_transfer_code("invalid")

        with pytest.raises(ValueError):
            decode_transfer_code("not-a-valid-code")

        with pytest.raises(ValueError):
            decode_transfer_code("majestic-penguin")  # Too short

