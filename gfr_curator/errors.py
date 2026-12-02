"""Exceptions raised by the curation pipeline. Only the CLI turns these into exit codes."""


class CurationError(Exception):
    """A curation run cannot continue. The message is shown to the user as-is."""

    def __init__(self, message: str, hint: str = None):
        super().__init__(message)
        self.hint = hint


class LLMError(CurationError):
    """The LLM request failed, or its output could not be used."""
