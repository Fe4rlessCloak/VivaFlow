import argparse
import sys

from app.core.clock import get_now
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.user import Role
from app.services.accounts import (
    DEFAULT_SEED_ACCOUNTS,
    AccountConflictError,
    provision_account,
    seed_accounts,
)
from app.services.demo_seed import seed_demo


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="VivaFlow account provisioning and demo seed CLI.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    subcommands.add_parser(
        "seed-accounts",
        help="Idempotently create the default instructor, TA, and student accounts.",
    )
    subcommands.add_parser(
        "seed-demo",
        help=(
            "Idempotently create demo accounts, an open Evaluation Session with "
            "rubric, breaks, slots, bookings, and a sample Submission Import."
        ),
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

            if args.command == "seed-demo":
                result = seed_demo(session, now=now)
                state = "created" if result.session_created else "existing"
                print(
                    f"accounts created={result.accounts_created} "
                    f"existing={result.accounts_existing}"
                )
                print(
                    f"{state} evaluation_session id={result.session_id} "
                    f"slots={result.slot_count} "
                    f"booked_slots={result.booked_slot_count}"
                )
                print(
                    f"submission_import id={result.submission_import_id} "
                    f"file=demo-submission-import.csv"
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
    except (AccountConflictError, AppError, ValueError) as exc:
        print(getattr(exc, "message", str(exc)), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
