from __future__ import annotations


class AnalyzerError(Exception):
    status_code = 500

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class RpcConnectionError(AnalyzerError):
    status_code = 503


class RpcQueryError(AnalyzerError):
    status_code = 502


class InvalidRangeError(AnalyzerError):
    """A block range the caller can fix, such as an end before its start.

    This is not the provider failing: answering 502 for it read as a gateway
    error when the fix was in the request, so it carries its own 422 and keeps
    its message.
    """

    status_code = 422


class DecodeError(AnalyzerError):
    status_code = 422


class RateLimitError(AnalyzerError):
    status_code = 429


class UnsupportedTargetError(AnalyzerError):
    """A trace root the chain cannot follow, such as a token contract on TRON.

    TRON's address-scoped transfer endpoint answers for a contract with every
    transfer of that contract, so tracing one as a root produced a report that
    read USDT's whole activity as one wallet's dispersal: thousands of nodes, a
    suspicious root wallet that was a token, and freeze actions addressed to
    exchanges for a case that did not exist. The request is refused instead.
    """

    status_code = 422


class ChainUnavailableError(AnalyzerError):
    status_code = 400
