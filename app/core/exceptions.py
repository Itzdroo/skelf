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


class AnalysisTooLargeError(AnalyzerError):
    """The root's own activity says this trace will not fit the budget.

    Checked before any walk starts, from one block of the window. The message
    carries the estimate and what to narrow, because "too large" without a
    number is not something a visitor can act on.
    """

    status_code = 422


class AnalysisTimeoutError(AnalyzerError):
    """The wall-clock budget ran out mid-trace.

    A trace that runs past its budget is aborted at the next stage boundary so
    the slot is released and the visitor gets an answer, rather than holding the
    instance until the proxy gives up on everyone.
    """

    status_code = 504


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


# The sentence a visitor reads when a provider's free allowance is gone. It says
# what happened, that nothing was saved from the attempt, and that the app will
# not spend more provider calls until the allowance comes back: the failure is
# the provider's, not the case's, and a thinner trace would misrepresent it.
QUOTA_SPENT_MESSAGE = (
    "The blockchain data provider's free allowance for this app is spent, so the trace cannot be read "
    "right now. Nothing from this attempt was saved, and no more provider calls are being made until the "
    "allowance resets. Try again later."
)

# Fragments that only appear when a provider is refusing because its allowance is
# gone, as opposed to a transient 429 that a retry clears.
QUOTA_MARKERS = (
    "compute units",
    "daily limit",
    "daily request",
    "monthly capacity",
    "quota",
    "allowance",
    "credits have been used",
    "capacity limit",
    "max rate limit reached",
    "requests/day",
    "requests per day",
    "rate limit exceeded for",
    "exceeded your",
)


def provider_quota_exhausted(text: str) -> bool:
    """Whether a provider's own words say its allowance is spent."""

    lowered = str(text or "").lower()
    return any(marker in lowered for marker in QUOTA_MARKERS)


class ProviderQuotaError(AnalyzerError):
    """A provider's free allowance is spent, so the trace cannot be read.

    Raised where the provider says so, and again from the guard while the
    cooldown runs, so a visitor gets one plain sentence instead of a provider
    error or a trace quietly built from the reads that happened to work.
    """

    status_code = 429

    def __init__(self, provider: str = "", *, message: str = QUOTA_SPENT_MESSAGE) -> None:
        super().__init__(message, details={"provider": provider} if provider else {})
        self.provider = provider
