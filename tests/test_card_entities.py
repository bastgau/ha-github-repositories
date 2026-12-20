"""The card reads the sensors of the integration by translation key: its table must follow the sensors."""

from pathlib import Path
import re

from custom_components.github_repositories.sensor import ACCOUNT_SENSORS, REPOSITORY_SENSORS

DISCOVERY = Path(__file__).parents[1] / "card" / "src" / "discovery.js"


def test_card_reads_the_sensors_of_the_integration() -> None:
    """Every sensor the card maps is a translation key of the integration, and the others are known."""
    source = DISCOVERY.read_text(encoding="utf-8")
    block = re.search(r"export const ENTITY_KEYS = \{(.*?)\};", source, re.DOTALL)
    assert block is not None
    mapped = set(re.findall(r"^\s+(\w+):", block.group(1), re.MULTILINE))

    keys = {description.translation_key for description in (*ACCOUNT_SENSORS, *REPOSITORY_SENSORS)}
    # The installations sensors have no description: one class, one translation key.
    keys.add("installations")
    assert mapped <= keys
    # What the card does not show yet.
    assert keys - mapped == {"repository_type", "archive_status", "visibility"}
