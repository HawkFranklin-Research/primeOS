"""Structured JSON-Lines event emitter so future Linux/Windows GUIs can drive hawk-os live."""

from __future__ import annotations

import json
import sys
import threading
from datetime import datetime, timezone
from typing import Any


class EventBus:
    """Emits human-readable logs OR machine-readable NDJSON events (--json-events)."""

    def __init__(self, json_mode: bool = False) -> None:
        self.json_mode = json_mode
        self._lock = threading.Lock()

    def emit(
        self,
        event_type: str,
        stage: str,
        message: str,
        percent: int | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            if self.json_mode:
                payload: dict[str, Any] = {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "type": event_type,
                    "stage": stage,
                    "message": message,
                }
                if percent is not None:
                    payload["percent"] = percent
                if data:
                    payload["data"] = data
                print(json.dumps(payload), flush=True)
            else:
                pct = f" [{percent:3d}%]" if percent is not None else ""
                prefix = f"[{stage}]{pct}"
                stream = sys.stderr if event_type == "error" else sys.stdout
                print(f"{prefix} {message}", file=stream, flush=True)

    def info(self, stage: str, message: str, percent: int | None = None, data: dict[str, Any] | None = None) -> None:
        self.emit("progress" if percent is not None else "info", stage, message, percent=percent, data=data)

    def error(self, stage: str, message: str, data: dict[str, Any] | None = None) -> None:
        self.emit("error", stage, message, data=data)

    def result(self, stage: str, message: str, data: dict[str, Any]) -> None:
        self.emit("result", stage, message, percent=100, data=data)
