#!/usr/bin/env python3
"""Decrypt and validate a Nikon new-generation Z5 II firmware container.

The RSA private key and derived AES material stay in memory. Only decrypted
firmware components and a non-secret validation report are written to disk.
"""
from __future__ import annotations

import argparse
import binascii
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


def crc16_xmodem(data: bytes) -> int:
    return binascii.crc_hqx(data, 0)


def to_wsl_path(path: Path) -> str:
    resolved = path.resolve()
    drive, tail = os.path.splitdrive(str(resolved))
    if not drive:
        return resolved.as_posix()
    return f"/mnt/{drive[0].lower()}{tail.replace(os.sep, '/')}"


def unwrap_rsa_slot(ciphertext: bytes, pem_path: Path, slot: str) -> bytes:
    openssl = shutil.which("openssl")
    if openssl:
        command = [
            openssl, "pkeyutl", "-decrypt", "-inkey", str(pem_path),
            "-pkeyopt", "rsa_padding_mode:pkcs1",
        ]
    else:
        wsl = shutil.which("wsl.exe")
        if not wsl:
            raise RuntimeError("OpenSSL is required to unwrap the firmware RSA slot")
        command = [
            wsl, "-d", "Ubuntu-24.04", "--exec", "openssl", "pkeyutl",
            "-decrypt", "-inkey", to_wsl_path(pem_path),
            "-pkeyopt", "rsa_padding_mode:pkcs1",
        ]
    result = subprocess.run(command, input=ciphertext, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise ValueError(f"RSA slot {slot} unwrap failed (rc={result.returncode})")
    return result.stdout


def decrypt_z5ii(firmware: bytes, pem_path: Path):
    if len(firmware) < 0x280:
        raise ValueError("firmware is shorter than the 608-byte outer header")

    slot_results = []
    aes_material = None
    for label, start in (("A", 0x20), ("B", 0x120)):
        try:
            plain = unwrap_rsa_slot(firmware[start:start + 0x100], pem_path, label)
        except ValueError as exc:
            slot_results.append({"slot": label, "unwrap_ok": False, "error": str(exc)})
            continue
        slot_results.append({"slot": label, "unwrap_ok": True, "plaintext_length": len(plain)})
        if len(plain) == 48:
            aes_material = plain
            break
    if aes_material is None:
        raise ValueError(f"neither RSA slot yielded 48-byte AES material: {slot_results}")

    aes_key = aes_material[:32]
    iv = aes_material[32:]
    counter_two = (int.from_bytes(iv, "big") + 2).to_bytes(16, "big")
    decryptor = Cipher(algorithms.AES(aes_key), modes.CTR(counter_two)).decryptor()
    ciphertext_tail = firmware[0x280:]
    decrypted_tail = decryptor.update(ciphertext_tail) + decryptor.finalize()
    inner_plain = b" " * 32 + decrypted_tail

    _reserved, count, directory_size, _r1, _r2 = struct.unpack_from(">HHIII", inner_plain, 32)
    expected_directory_size = 48 + 32 * count
    if directory_size != expected_directory_size:
        raise ValueError(
            f"unexpected directory size {directory_size}, expected {expected_directory_size}"
        )

    components = []
    for index in range(count):
        pos = 48 + index * 32
        raw_name, rel_offset, length, record_reserved = struct.unpack_from(
            ">16sIIQ", inner_plain, pos
        )
        name = raw_name.split(b"\0", 1)[0].decode("ascii")
        raw = inner_plain[rel_offset:rel_offset + length]
        if len(raw) != length:
            raise ValueError(f"component {name} extends beyond decrypted payload")
        payload = raw[:-2]
        stored_crc = int.from_bytes(raw[-2:], "big")
        computed_crc = crc16_xmodem(payload)
        components.append({
            "name": name,
            "offset_from_0x260": rel_offset,
            "length": length,
            "payload_length": len(payload),
            "stored_crc16": f"{stored_crc:04x}",
            "computed_crc16": f"{computed_crc:04x}",
            "crc_ok": stored_crc == computed_crc,
            "reserved": record_reserved,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "_payload": payload,
        })

    if len(inner_plain) < 16:
        raise ValueError("missing 16-byte package trailer")
    package_crc_offset = len(inner_plain) - 16
    stored_package_crc = int.from_bytes(inner_plain[package_crc_offset:package_crc_offset + 2], "big")
    computed_package_crc = crc16_xmodem(inner_plain[:package_crc_offset])

    report = {
        "firmware_size": len(firmware),
        "firmware_sha256": hashlib.sha256(firmware).hexdigest(),
        "rsa_slot_results": slot_results,
        "aes_material_length": len(aes_material),
        "directory": {
            "component_count": count,
            "declared_size": directory_size,
            "computed_size": expected_directory_size,
        },
        "components": [{k: v for k, v in c.items() if k != "_payload"} for c in components],
        "package_crc16": {
            "stored": f"{stored_package_crc:04x}",
            "computed": f"{computed_package_crc:04x}",
            "ok": stored_package_crc == computed_package_crc,
        },
        "inner_plain_length": len(inner_plain),
    }
    return inner_plain, components, report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--firmware", required=True, type=Path)
    parser.add_argument("--pem", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    firmware = args.firmware.read_bytes()
    inner_plain, components, report = decrypt_z5ii(firmware, args.pem)

    args.out.mkdir(parents=True, exist_ok=True)
    component_dir = args.out / "components"
    component_dir.mkdir(parents=True, exist_ok=True)
    (args.out / "inner-plain.bin").write_bytes(inner_plain)
    for component in components:
        (component_dir / component["name"]).write_bytes(component["_payload"])
    (args.out / "container-report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    print(json.dumps({
        "component_count": report["directory"]["component_count"],
        "all_component_crc_ok": all(c["crc_ok"] for c in report["components"]),
        "package_crc_ok": report["package_crc16"]["ok"],
        "components": [
            {"name": c["name"], "payload_length": c["payload_length"]}
            for c in report["components"]
        ],
    }, indent=2))
    return 0 if all(c["crc_ok"] for c in report["components"]) and report["package_crc16"]["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
