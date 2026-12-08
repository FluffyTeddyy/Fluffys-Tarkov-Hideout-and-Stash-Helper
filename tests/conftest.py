"""Shared test fixtures."""
import pytest

from hideouthelper.data import HideoutDb, refresh_data


@pytest.fixture(scope="session")
def db():
    """The real tarkov.dev data (downloaded on the first run: a fresh copy has none yet)."""
    problems = refresh_data("pve")
    assert not problems, problems
    return HideoutDb("pve")
