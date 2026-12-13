"""Operator-only delivery of an existing job to a trusted local consumer."""

import argparse
import json
import os
import stat
import sys

from app import Settings, deliver


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--submit-id", required=True)
    parser.add_argument("--count", type=int, choices=(1, 2, 4), required=True)
    args = parser.parse_args()
    if not stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode):
        parser.error("Pipe JSON directly to a trusted consumer; do not log or save signed URLs")
    try:
        links = deliver(Settings.from_environment(), args.submit_id, args.count)
    except Exception as exc:
        parser.exit(1, f"Delivery failed ({type(exc).__name__}); no generation submitted\n")
    json.dump({"image_urls": links}, sys.stdout)


if __name__ == "__main__":
    main()
