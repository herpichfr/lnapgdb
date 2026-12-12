"""Shared fixtures: repo paths, a quiet logger, and a guard against network use."""

import json
import logging
import socket
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
MODELS_DIR = REPO_ROOT / 'models'
CONFIG_PATH = REPO_ROOT / 'config' / 'config.json'
SPARC4_FILE = REPO_ROOT / 'data' / '20260218_s4c1_000016.fits'


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Fail any test that tries to open a socket (database or network)."""
    def refuse(*args, **kwargs):
        raise AssertionError('tests must not open network connections')
    monkeypatch.setattr(socket.socket, 'connect', refuse)


@pytest.fixture
def test_logger():
    """Named logger that propagates to caplog."""
    return logging.getLogger('lnapgdb.tests')


@pytest.fixture(scope='session')
def config():
    """The tracked config/config.json, parsed."""
    with open(CONFIG_PATH) as f:
        return json.load(f)
