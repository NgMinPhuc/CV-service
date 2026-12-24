"""Domain error hierarchy mapped to gRPC status codes at the API boundary."""

from __future__ import annotations


class DomainError(Exception):
    """Base class for all CV-service domain errors."""


class InvalidInputError(DomainError):
    """Raised when request parameters or uploaded documents fail validation."""


class NotFoundError(DomainError):
    """Raised when a requested CV, JD, or profile does not exist."""


class PermissionDeniedError(DomainError):
    """Raised when the caller does not own or have access to a resource."""


class UnauthenticatedError(DomainError):
    """Raised when authentication credentials are missing or invalid."""


class ExternalServiceError(DomainError):
    """Raised when an upstream dependency (AI-service, Bedrock) fails."""


class PaidExternalServiceError(ExternalServiceError):
    """Upstream call was made and billed, but its response was unusable (cost must be recorded)."""

    def __init__(
        self, message: str, *, cost_usd: float = 0.0, input_tokens: int = 0, output_tokens: int = 0
    ) -> None:
        super().__init__(message)
        self.cost_usd = cost_usd
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


class CostCapExceededError(ExternalServiceError):
    """Raised when an LLM request exceeds the configured per-request cost cap."""


class BudgetExceededError(DomainError):
    """Raised when the daily LLM budget or the per-user daily request limit is exhausted."""


class PreconditionFailedError(DomainError):
    """Raised when a precondition is not met (e.g. user purged, concurrent suggest in progress)."""
