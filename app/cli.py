import argparse
import sys

from app.core.clock import get_now
from app.db.session import SessionLocal
from app.models.user import Role
from app.services.accounts import (
    DEFAULT_SEED_ACCOUNTS,
    AccountConflictError,
    provision_account,
    seed_accounts,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="VivaFlow account provisioning CLI.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    subcommands.add_parser(
        "seed-accounts",
        help="Idempotently create the default instructor, TA, and student accounts.",
    )

    provision = subcommands.add_parser(
        "provision",
        help="Idempotently create or verify one account.",
    )
    provision.add_argument(
        "--role",
        required=True,
        choices=[role.value for role in Role],
    )
    provision.add_argument("--full-name", required=True)
    provision.add_argument("--registration-number", required=True)
    provision.add_argument("--email", required=True)
    provision.add_argument("--password", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    now = get_now()

    try:
        with SessionLocal() as session:
            if args.command == "seed-accounts":
                results = seed_accounts(session, now=now)
                session.commit()
                for account, result in zip(DEFAULT_SEED_ACCOUNTS, results):
                    state = "created" if result.created else "existing"
                    print(
                        f"{state} {account.role.value} {account.email} "
                        f"id={result.user.id}"
                    )
                return 0

            result = provision_account(
                session,
                role=args.role,
                full_name=args.full_name,
                registration_number=args.registration_number,
                email=args.email,
                password=args.password,
                now=now,
            )
            session.commit()
            state = "created" if result.created else "existing"
            print(f"{state} {result.user.role} {result.user.email} id={result.user.id}")
            return 0
    except (AccountConflictError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
