from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
TESTGAME = FIXTURES / "testgame.z5"
WALKTHROUGH = ["open mailbox", "take leaflet", "n", "take key", "s",
               "unlock door with key", "open door", "d", "take idol"]


@pytest.fixture
def testgame() -> str:
    return str(TESTGAME)
