"""Shared error classification utilities."""


def is_transient_error(e: Exception) -> bool:
    """Check if an error (or its cause chain) is transient and worth retrying.

    Graphiti's Gemini client wraps 503 errors into bare ``Exception`` via
    ``raise Exception from e``, so ``str(e)`` is empty.  We must walk the
    ``__cause__`` chain to find the original ServerError.
    """
    current: BaseException | None = e
    while current is not None:
        err = str(current).lower()
        if "rate" in err or "429" in str(current) or "503" in str(current) or "unavailable" in err:
            return True
        type_name = type(current).__name__.lower()
        if "servererror" in type_name or "ratelimit" in type_name:
            return True
        current = getattr(current, "__cause__", None) or getattr(current, "__context__", None)
    return False
