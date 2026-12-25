"""The made-up model must fail a test when its replies are not used up exactly."""

import asyncio

import pytest
from faux import Faux

from gcode.agent.agent import Agent


def test_unused_reply_fails():
    with pytest.raises(AssertionError, match="never used"), Faux() as faux:
        faux.say("Nobody asks for this")


def test_question_without_a_reply_fails():
    async def ask(faux: Faux) -> None:
        async for _ in Agent(faux.stream, "", []).prompt("Say hi", faux.model):
            pass

    with pytest.raises(AssertionError, match="once more"), Faux() as faux:
        asyncio.run(ask(faux))
