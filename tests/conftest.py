"""Shared fixtures. Lets Home Assistant load the custom integration when the
tests run under pytest-homeassistant-custom-component."""
from __future__ import annotations

import pytest

try:
    import pytest_homeassistant_custom_component  # noqa: F401
except ImportError:
    pass
else:

    @pytest.fixture(autouse=True)
    def auto_enable_custom_integrations(enable_custom_integrations):
        yield
