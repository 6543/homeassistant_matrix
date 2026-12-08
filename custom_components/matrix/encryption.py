"""Encryption status as a repair issue."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from matrix_ha_client import EncryptionStatus, MatrixHaClient

from .const import DOMAIN


def is_ready(status: EncryptionStatus) -> bool:
    """The identity is unlocked, this device is verified and keys are backed up."""
    return (
        status.identity == "ready"
        and status.device_verified
        and status.backup == "enabled"
    )


async def async_check_encryption(
    hass: HomeAssistant, entry_id: str, title: str, client: MatrixHaClient
) -> EncryptionStatus:
    """Create or remove the repair issue for the encryption of one account."""
    status = await client.encryption_status()
    issue_id = f"encryption_{entry_id}"
    if is_ready(status):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    else:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="encryption_not_ready",
            translation_placeholders={"account": title},
        )
    return status
