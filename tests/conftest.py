import copy

import pytest

from agency import tools
from agency.town import LocalTown


@pytest.fixture
def town():
    """Seven honest agents, admitted without the exam. The exam has its own tests."""
    return LocalTown(exams=False).open()


@pytest.fixture(scope="session", autouse=True)
def read_each_picture_once():
    """Many tests use the same bills. Reading a picture always gives the same lines, so keep them."""
    read, seen = tools.read_lines, {}

    def once(png):
        if png not in seen:
            seen[png] = read(png)
        return copy.deepcopy(seen[png])

    tools.read_lines = once
    yield
    tools.read_lines = read
