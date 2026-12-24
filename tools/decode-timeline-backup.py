#!/usr/bin/python3 -I
"""Print the media paths inside a DaVinci Resolve timeline backup (Resolve 21).

Format: an 8-byte header, then a zstd frame (magic 28 B5 2F FD).
The decompressed payload is protobuf. Media paths are plain UTF-8 strings, often
followed directly by a protobuf tag byte (e.g. "C2434.MP4B"), so don't anchor
the regex end on a non-letter. Needs the `zstd` CLI.

usage: decode-timeline-backup.py <Timeline.YYYYMMDDHHMMSS> [--all]
"""
import re, subprocess, sys

EXT = r"(?:mp4|mov|mxf|m4v|mts|avi|wav|mp3|aif|aiff)" if "--all" in sys.argv else r"(?:mp4|mov|mxf|m4v|mts|avi)"
RX = re.compile(r"(?i)(?:[A-Z]:\\|/Volumes/|/Users/)[^\x00-\x1f\"<>|*?]{1,400}?\." + EXT)


def media_paths(blob: bytes) -> list[str]:
    i = blob.find(b"\x28\xb5\x2f\xfd", 0, 64)
    if i < 0:
        raise ValueError("no zstd frame in the first 64 bytes")
    out = subprocess.run(["zstd", "-d", "-c"], input=blob[i:], capture_output=True, check=True).stdout
    return sorted(set(RX.findall(out.decode("utf-8", "replace"))))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for p in media_paths(open(sys.argv[1], "rb").read()):
        print(p)
