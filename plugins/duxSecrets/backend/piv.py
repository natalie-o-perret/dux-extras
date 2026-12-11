"""Read USB YubiKey PIV certificates without PINs or device changes."""

from cryptography.hazmat.primitives import serialization

from .bridge import RequestError

try:
    from ykman.pcsc import ScardSmartCardConnection, list_devices
    from yubikit.core import NotSupportedError
    from yubikit.core.smartcard import SW, ApduError
    from yubikit.piv import SLOT, PivSession
except (ImportError, OSError):
    list_devices = None


def sources():
    unavailable = {"label": "YubiKey PIV", "kind": "piv"}
    if list_devices is None:
        return [
            unavailable
            | {
                "id": "piv:missing-dependency",
                "error": "Install yubikey-manager and its Python modules for YubiKey certificates.",
            }
        ]
    try:
        return [
            {
                "id": "piv:" + device.fingerprint,
                "label": device.fingerprint,
                "kind": "piv",
                "reader": device.reader,
            }
            for device in sorted(list_devices(), key=lambda device: device.fingerprint)
        ]
    except Exception:
        return [
            unavailable
            | {
                "id": "piv:unavailable",
                "error": "YubiKey discovery unavailable. Check the PC/SC service and permissions.",
            }
        ]


def items(source):
    if source.get("error"):
        raise RequestError(source["error"])
    result = []
    try:
        # Do not use device.open_connection: its busy-device recovery can kill scdaemon.
        with ScardSmartCardConnection(source["reader"].createConnection()) as connection:
            session = PivSession(connection)
            for slot in SLOT:
                if slot == SLOT.ATTESTATION:
                    continue
                try:
                    cert = session.get_certificate(slot)
                except ApduError as exc:
                    if exc.sw == SW.FILE_NOT_FOUND:
                        continue
                    raise
                has_key = False
                key_status = "Unknown (device metadata unavailable)"
                try:
                    public_key = session.get_slot_metadata(slot).public_key
                    encoding = serialization.Encoding.DER
                    form = serialization.PublicFormat.SubjectPublicKeyInfo
                    has_key = public_key.public_bytes(
                        encoding, form
                    ) == cert.public_key().public_bytes(encoding, form)
                    key_status = (
                        "On YubiKey (not exportable)"
                        if has_key
                        else "Slot key does not match certificate"
                    )
                except NotSupportedError:
                    pass
                except ApduError as exc:
                    if exc.sw != SW.REFERENCE_DATA_NOT_FOUND:
                        raise
                    key_status = "No private key in this slot"
                result.append(
                    (
                        cert,
                        {
                            "slot": f"{slot.value:02x}",
                            "has_key": has_key,
                            "key_status": key_status,
                        },
                    )
                )
        return result
    except Exception as exc:
        raise RequestError(
            "Could not read YubiKey PIV. It may be busy, removed or disabled."
        ) from exc
