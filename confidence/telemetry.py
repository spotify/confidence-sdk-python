import json
import threading
from collections import deque
from typing import Any, Deque, Dict, Optional, Tuple
from typing_extensions import TypeAlias
from enum import IntEnum

# Try to import protobuf components, fallback to mock types if unavailable
try:
    from confidence.telemetry_pb2 import (
        ProtoMonitoring,
        ProtoLibraryTraces,
        ProtoPlatform,
    )

    # Define type aliases for the protobuf classes
    ProtoTrace: TypeAlias = ProtoLibraryTraces.ProtoTrace
    ProtoLibrary: TypeAlias = ProtoLibraryTraces.ProtoLibrary
    ProtoTraceId: TypeAlias = ProtoLibraryTraces.ProtoTraceId
    ProtoStatus: TypeAlias = ProtoLibraryTraces.ProtoTrace.ProtoRequestTrace.ProtoStatus
    from google.protobuf.json_format import MessageToDict

    PROTOBUF_AVAILABLE = True
except ImportError:
    PROTOBUF_AVAILABLE = False

    # Fallback enum classes that match protobuf enum values
    class ProtoLibrary(IntEnum):
        PROTO_LIBRARY_UNSPECIFIED = 0
        PROTO_LIBRARY_CONFIDENCE = 1
        PROTO_LIBRARY_OPEN_FEATURE = 2
        PROTO_LIBRARY_REACT = 3

    class ProtoTraceId(IntEnum):
        PROTO_TRACE_ID_UNSPECIFIED = 0
        PROTO_TRACE_ID_RESOLVE_LATENCY = 1
        PROTO_TRACE_ID_STALE_FLAG = 2
        PROTO_TRACE_ID_FLAG_TYPE_MISMATCH = 3
        PROTO_TRACE_ID_WITH_CONTEXT = 4

    class ProtoStatus(IntEnum):
        PROTO_STATUS_UNSPECIFIED = 0
        PROTO_STATUS_SUCCESS = 1
        PROTO_STATUS_ERROR = 2
        PROTO_STATUS_TIMEOUT = 3
        PROTO_STATUS_CACHED = 4

    class ProtoPlatform(IntEnum):
        PROTO_PLATFORM_UNSPECIFIED = 0
        PROTO_PLATFORM_JS_WEB = 4
        PROTO_PLATFORM_JS_SERVER = 5
        PROTO_PLATFORM_PYTHON = 6
        PROTO_PLATFORM_GO = 7

    # Mock trace class for type compatibility
    class ProtoTrace:
        def __init__(self):
            self.id = None
            self.request_trace = None


# Backend limit for one upload body, measured in uploaded JSON bytes.
MAX_UPLOAD_BYTES = 256 * 1024


class Telemetry:
    _instance: Optional["Telemetry"] = None
    _initialized: bool = False
    version: str
    _traces: Deque[Tuple[Any, int]]
    _buffered_bytes: int
    _disabled: bool

    def __new__(cls, version: str, disabled: bool = False) -> "Telemetry":
        if cls._instance is None:
            cls._instance = super(Telemetry, cls).__new__(cls)
            cls._initialized = False
            cls._disabled = disabled
        return cls._instance

    def __init__(self, version: str, disabled: bool = False) -> None:
        if not self._initialized:
            self.version = version
            self._traces = deque()
            self._buffered_bytes = 0
            self._lock = threading.Lock()
            self._disabled = disabled
            self._initialized = True

    def add_trace(
        self, trace_id: ProtoTraceId, duration_ms: int, status: ProtoStatus
    ) -> Optional[Dict[str, Any]]:
        """Buffers a trace. If it would push the buffer past MAX_UPLOAD_BYTES,
        the current buffer is returned as a payload to upload first."""
        if self._disabled or not PROTOBUF_AVAILABLE:
            return None
        trace = ProtoTrace()
        trace.id = trace_id
        request_trace = ProtoTrace.ProtoRequestTrace()
        request_trace.millisecond_duration = duration_ms
        request_trace.status = status
        trace.request_trace.CopyFrom(request_trace)
        size = len(json.dumps(MessageToDict(trace)).encode())
        with self._lock:
            batch = None
            if self._traces and self._buffered_bytes + size > MAX_UPLOAD_BYTES:
                batch = self._drain_locked()
            self._traces.append((trace, size))
            self._buffered_bytes += size
            while len(self._traces) > 1 and self._buffered_bytes > MAX_UPLOAD_BYTES:
                self._buffered_bytes -= self._traces.popleft()[1]
            return batch

    def drain(self) -> Optional[Dict[str, Any]]:
        """Removes all buffered traces and returns them as a Monitoring JSON
        payload, or None when there is nothing to upload."""
        if self._disabled or not PROTOBUF_AVAILABLE:
            return None
        with self._lock:
            return self._drain_locked()

    def _drain_locked(self) -> Optional[Dict[str, Any]]:
        if not self._traces:
            return None
        traces = [trace for trace, _ in self._traces]
        self._traces.clear()
        self._buffered_bytes = 0
        monitoring = ProtoMonitoring()
        library_traces = monitoring.library_traces.add()
        library_traces.library = ProtoLibrary.PROTO_LIBRARY_CONFIDENCE
        library_traces.library_version = self.version
        library_traces.traces.extend(traces)
        monitoring.platform = ProtoPlatform.PROTO_PLATFORM_PYTHON
        payload: Dict[str, Any] = MessageToDict(monitoring)
        return payload
