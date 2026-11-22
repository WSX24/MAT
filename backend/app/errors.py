class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, field_errors: dict | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.field_errors = field_errors
