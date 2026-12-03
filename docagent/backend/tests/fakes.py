import asyncio
from copy import deepcopy

from app.models.schemas import AIOutput
from app.services.llm import Generation


class MockProvider:
    """Only injected by tests. No mock mode or fallback exists in the application."""

    def __init__(self, outputs=None, delay=0):
        self.outputs = list(outputs or [AIOutput()])
        self.calls = []
        self.delay = delay
        self.active = 0
        self.max_active = 0

    async def generate(self, schema, system, payload):
        self.calls.append({"system": system, "payload": deepcopy(payload)})
        value = self.outputs.pop(0) if self.outputs else AIOutput()
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(self.delay)
            if isinstance(value, Exception):
                raise value
            return Generation(schema.model_validate(value.model_dump()), {"totalTokenCount": 42})
        finally:
            self.active -= 1

    async def close(self):
        pass
