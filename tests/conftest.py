"""Shared pytest fixtures for the gemini-work-bridge tests."""

import pytest
from fakes import FakeDriveService, FakeGmailService


@pytest.fixture
def drive_service():
    return FakeDriveService()


@pytest.fixture
def gmail_service():
    return FakeGmailService()
