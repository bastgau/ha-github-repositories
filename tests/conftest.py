"""Shared fixtures for the GitHub Repositories tests.

The client test scope runs without Home Assistant (CI installs only the client's dependencies), and pytest
loads this file for it too: the Home Assistant fixtures are imported only when Home Assistant is installed.
"""

from importlib.util import find_spec

# Imported before any Home Assistant fixture starts, so that Home Assistant finds the
# integration under the repository's custom_components/.
import custom_components  # noqa: F401  # pylint: disable=unused-import

if find_spec("pytest_homeassistant") is not None:
    from .fixtures import (  # noqa: F401  # pylint: disable=unused-import
        config_entry_fixture,
        mock_analytics_fixture,
        mock_card_fixture,
        mock_client_fixture,
    )
