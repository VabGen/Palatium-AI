# scripts/verify_audit_chain.py
"""Daily (or on-demand) hash-chain integrity check for the audit log (040).

Exit codes:
  0 — chain OK (or empty log)
  1 — integrity errors found
  2 — configuration / IO failure

After a rotation (``scripts/rotate_audit_chain.py``) the hot file no longer starts at
``genesis``: its first record links to the last record of the cold file. Pass
``--anchor-file <cold file>`` to verify the hot file against that boundary; without it the
first line is an expected ``chain break``, not tampering.
"""

from __future__ import annotations

import argparse
import sys

from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Palatium audit hash chain")
    parser.add_argument(
        "--file",
        default="",
        help="Audit log path (default: AUDIT_LOG_FILE env or .cursor/logs/audit-chain.log)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help=(
            "Optional max records to verify, counting from the START of the file (debugging). "
            "Not a tail check: damage at the tail stays invisible while this is set."
        ),
    )
    parser.add_argument(
        "--anchor-file",
        default="",
        help=(
            "Cold file whose last current_hash is the boundary for the hot file after rotation. "
            "Use it for every hot file produced by scripts/rotate_audit_chain.py."
        ),
    )
    args = parser.parse_args(argv)

    from palatium_ai.core.observability.audit import GENESIS_HASH, AuditChainLogger, get_audit_logger

    logger = AuditChainLogger(file_path=Path(args.file.strip())) if args.file.strip() else get_audit_logger()

    anchor = GENESIS_HASH
    anchor_file = args.anchor_file.strip()
    if anchor_file:
        cold = AuditChainLogger(file_path=Path(anchor_file))
        try:
            anchor = cold.last_hash()
        except OSError as exc:
            print(f"audit-chain: cannot read anchor file {anchor_file}: {exc}", file=sys.stderr)
            return 2
        if anchor == GENESIS_HASH:
            print(f"audit-chain: anchor file {anchor_file} is empty; pass --file for the cold chain", file=sys.stderr)
            return 2

    try:
        errors = logger.verify_chain(limit=args.limit, anchor=anchor)
    except OSError as exc:
        print(f"audit-chain: IO failure: {exc}", file=sys.stderr)
        return 2

    if not errors:
        suffix = f" anchored at {anchor_file}" if anchor_file else ""
        print(f"audit-chain: OK ({logger.file_path}){suffix}")
        return 0

    print(f"audit-chain: CRITICAL — {len(errors)} error(s) in {logger.file_path}", file=sys.stderr)
    for err in errors[:50]:
        print(f"  - {err}", file=sys.stderr)
    if len(errors) > 50:
        print(f"  … {len(errors) - 50} more", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
