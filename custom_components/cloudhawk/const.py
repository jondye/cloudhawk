"""Constants for the CloudHawk mower integration."""

from __future__ import annotations

DOMAIN = "cloudhawk"
MANUFACTURER = "Yard Force"

# Poll interval while connected. The mower pushes status and battery every ~30 s, so this only
# keeps settings fresh and re-establishes the link after the mower drives out of range.
UPDATE_INTERVAL_S = 60

# Keep entities available this long after the last message, so a mower that is briefly out of
# range while mowing does not flap to "unavailable".
AVAILABILITY_GRACE_S = 300

# Write the mower clock when it is off by more than this (the mower does not handle DST).
CLOCK_TOLERANCE_MIN = 2

EVENT_SCHEDULE_CHANGED = f"{DOMAIN}_schedule_changed"
EVENT_COMMAND_RESULT = f"{DOMAIN}_command_result"
