"""Compare a stopped Z5 II scanout with the published v21 overlay digest."""
import argparse
import hashlib
import json
from pathlib import Path
import struct


def check(path, reference):
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64:
            raise ValueError("Truncated scanout header")
        magic, version, seq, w, h, stride, fmt, _, frame, video, ns = struct.unpack_from(
            "<8I3Q", header
        )
        if (magic, version, fmt) != (0x5A384642, 2, 1) or seq & 1 or not frame:
            raise ValueError("Unsupported or incomplete scanout")
        if [w, h] != reference["per_run"]["resolution"] or stride != w * 4:
            raise ValueError("Unexpected dimensions or stride")
        pixels = stream.read(h * stride)
        if len(pixels) != h * stride:
            raise ValueError("Truncated pixel data")
    digest = hashlib.sha256(pixels).hexdigest()
    nonblack = sum(bool(p & 0xFFFFFF) for p, in struct.iter_unpack("<I", pixels))
    return {
        "frame": frame,
        "scanout_time_ns": ns,
        "video": video,
        "nonblack_pixels": nonblack,
        "sha256": digest,
        "matches_v21": digest == reference["sha256"]["final_bgra_pixels"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scanout", type=Path)
    args = parser.parse_args()
    status = Path(__file__).resolve().parents[1] / "docs" / "status-20261218.json"
    result = check(args.scanout, json.loads(status.read_text(encoding="utf-8")))
    print(json.dumps(result, indent=2))
    return 0 if result["matches_v21"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
