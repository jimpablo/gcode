"""The fake server must fail a test when its replies are not used up exactly."""

import pytest
from conftest import Gcode
from fake_server import FakeServer


def test_unused_reply_fails():
    with pytest.raises(AssertionError, match="never used"), FakeServer() as server:
        server.say("Nobody asks for this")


def test_request_without_a_reply_fails(gcode: Gcode):
    with pytest.raises(AssertionError, match="more request"), FakeServer() as server:
        gcode.write_models(
            {
                "fake": {
                    "baseUrl": server.url,
                    "api": "anthropic-messages",
                    "apiKey": "test-key",
                    "models": [{"id": "model"}],
                }
            }
        )
        gcode.run("Say hi")
