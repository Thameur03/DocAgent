class AppError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


class ProviderError(AppError):
    """Safe, public error. Never include raw provider bodies or credentials."""
