"""Voice Comms for VerseMFD. The audio meter and call connection are independent."""

__version__ = "0.1.3"
MODULE_VERSION = "0.1.0"
MODULE_ID = "voice-comms"
MARKETPLACE_ID = "voice-comms-4x81p"


def valid_app_id(value: object) -> bool:
    """Check the public decimal identifier only. Discord decides access."""
    return (type(value) is str and 1 <= len(value) <= 20 and value[0] != "0"
            and value.isascii() and value.isdecimal() and int(value) < 2**64)
