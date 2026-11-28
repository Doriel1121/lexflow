#!/usr/bin/env python3
"""Queue re-embedding of all chunks whose vectors came from a different embedding model.

Usage (inside the backend container):
    python scripts/reembed.py               # all organizations
    python scripts/reembed.py --org 42      # one organization
Run it once after switching AI_EMBEDDING_PROVIDER / *_EMBEDDING_MODEL. Progress is
visible in worker logs; the task re-queues itself until no stale chunks remain.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.workers.maintenance_tasks import reembed_chunks_task  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--org", type=int, default=None, help="organization id (default: all)")
    parser.add_argument("--batch-size", type=int, default=200)
    args = parser.parse_args()
    result = reembed_chunks_task.delay(organization_id=args.org, batch_size=args.batch_size)
    print(f"Queued re-embedding task {result.id}")


if __name__ == "__main__":
    main()
