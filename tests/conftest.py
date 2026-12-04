import pytest

from confidence.confidence import Confidence


@pytest.fixture(autouse=True)
def no_background_telemetry(request, monkeypatch):
    # Keep telemetry uploads out of resolve assertions; see test_telemetry.
    if request.module.__name__.endswith("test_telemetry"):
        return
    monkeypatch.setattr(Confidence, "_upload_telemetry_in_background", lambda *_: None)
    monkeypatch.setattr(
        Confidence, "_upload_telemetry_async_in_background", lambda *_: None
    )
