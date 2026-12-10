class GatewayError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


class UpstreamProtocolError(GatewayError):
    def __init__(self):
        super().__init__(502, "Image provider returned an invalid or unsupported response")


class CacheFull(GatewayError):
    def __init__(self):
        super().__init__(507, "Image cache is full")
