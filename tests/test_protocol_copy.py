"""The field-test tools keep their own copy of the protocol module; keep the two identical."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_protocol_copies_match() -> None:
    tools = (ROOT / "tools" / "cloudhawk_protocol.py").read_text(encoding="utf-8")
    integration = (ROOT / "custom_components" / "cloudhawk" / "protocol.py").read_text(encoding="utf-8")
    assert tools == integration, "copy tools/cloudhawk_protocol.py over custom_components/cloudhawk/protocol.py"
