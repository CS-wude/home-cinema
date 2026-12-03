"""HolyArrs native library capability probe."""

from .. import components
from .base import EngineClient, TerminalEngineError, UnsupportedEngineOperation


class HolyArrs(EngineClient):
    name = "holyarrs"

    async def capabilities(self):
        if self.uses_default_transport and not components.setting(self.name, "api_key"):
            raise TerminalEngineError("HolyArrs API key is required")
        result = await self.request("/api/v1/titles")
        if not isinstance(result, (list, dict)):
            raise ConnectionError("Unexpected HolyArrs library response")
        return {"library_read"}

    async def apply_subscription(self, key, scope, operation_key):
        raise UnsupportedEngineOperation(
            "HolyArrs subscription writes require a verified ownership and reconciliation contract"
        )

    async def reconcile(self, operation_key, key, scope):
        raise UnsupportedEngineOperation(
            "HolyArrs subscription reconciliation is unsupported"
        )
