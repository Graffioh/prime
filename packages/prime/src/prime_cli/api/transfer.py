"""File transfer session API client."""

from typing import Optional

from prime_core import APIClient, APIError
from pydantic import BaseModel, ConfigDict, Field


class TransferSession(BaseModel):
    """Represents a file transfer session."""

    id: str
    code: str
    status: str
    filename: Optional[str] = None
    filesize: Optional[int] = None
    ws_url: str = Field(..., alias="wsUrl")
    created_at: str = Field(..., alias="createdAt")
    expires_at: str = Field(..., alias="expiresAt")

    model_config = ConfigDict(populate_by_name=True)


class TransferClient:
    """Client for file transfer session API endpoints."""

    def __init__(self, client: APIClient) -> None:
        self.client = client

    def create_session(self, filename: str, filesize: int) -> TransferSession:
        """Create a new transfer session for sending a file.

        Args:
            filename: Name of the file being transferred
            filesize: Size of the file in bytes

        Returns:
            TransferSession with unique code and WebSocket URL
        """
        try:
            response = self.client.post(
                "/transfer/sessions",
                json={"filename": filename, "filesize": filesize},
            )
            return TransferSession.model_validate(response)
        except Exception as e:
            if hasattr(e, "response") and hasattr(e.response, "text"):
                raise APIError(f"Failed to create transfer session: {e.response.text}")
            raise APIError(f"Failed to create transfer session: {str(e)}")

    def get_session(self, code: str) -> TransferSession:
        """Get transfer session details by code.

        Args:
            code: The unique transfer code (e.g., "majestic-penguin-for-you-4729")

        Returns:
            TransferSession with WebSocket URL for receiving
        """
        try:
            response = self.client.get(f"/transfer/sessions/{code}")
            return TransferSession.model_validate(response)
        except Exception as e:
            if hasattr(e, "response") and hasattr(e.response, "text"):
                raise APIError(f"Failed to get transfer session: {e.response.text}")
            raise APIError(f"Failed to get transfer session: {str(e)}")

    def complete_session(self, session_id: str) -> None:
        """Mark a transfer session as completed.

        Args:
            session_id: The session ID
        """
        try:
            self.client.post(f"/transfer/sessions/{session_id}/complete", json={})
        except Exception as e:
            if hasattr(e, "response") and hasattr(e.response, "text"):
                raise APIError(f"Failed to complete transfer session: {e.response.text}")
            raise APIError(f"Failed to complete transfer session: {str(e)}")

    def cancel_session(self, session_id: str) -> None:
        """Cancel a transfer session.

        Args:
            session_id: The session ID
        """
        try:
            self.client.delete(f"/transfer/sessions/{session_id}")
        except Exception as e:
            if hasattr(e, "response") and hasattr(e.response, "text"):
                raise APIError(f"Failed to cancel transfer session: {e.response.text}")
            raise APIError(f"Failed to cancel transfer session: {str(e)}")

