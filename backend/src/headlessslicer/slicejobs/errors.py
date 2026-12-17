"""Typed errors of the slice job API: ``code`` is stable, ``message`` is for people."""


class SliceJobError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status: int = 422,
        *,
        recommendation: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.recommendation = recommendation
