import json
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from starlette.datastructures import UploadFile

from app.api.deps import DbSession, Now, require_roles
from app.models.submission_import import (
    SubmissionImport,
    SubmissionImportOutcome,
)
from app.models.user import Role, User
from app.schemas.submission_import import (
    SubmissionImportRead,
    SubmissionImportRowRead,
    SubmissionImportSummary,
)
from app.services import submission_imports as import_service

router = APIRouter(prefix="/sessions", tags=["submission-imports"])

StaffUser = Annotated[User, Depends(require_roles(Role.TA, Role.INSTRUCTOR))]


async def _extract_csv(request: Request) -> tuple[str, str | None]:
    content_type = request.headers.get("content-type", "").lower()
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None:
            raise import_service.invalid_import_payload(
                "Multipart Submission Import must include a 'file' field."
            )
        if isinstance(upload, UploadFile) or hasattr(upload, "read"):
            raw = await upload.read()
            filename = getattr(upload, "filename", None)
            if not isinstance(filename, str) or not filename:
                filename = None
        elif isinstance(upload, str):
            raw = upload.encode("utf-8")
            filename = None
        else:
            raise import_service.invalid_import_payload(
                "Multipart 'file' field must contain a CSV file."
            )
    elif content_type.startswith("application/json"):
        raw_body = await request.body()
        try:
            payload = json.loads(raw_body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise import_service.invalid_import_payload(
                "Submission Import JSON body could not be parsed."
            ) from exc
        if not isinstance(payload, dict):
            raise import_service.invalid_import_payload(
                "Submission Import JSON body must be an object with a 'csv' "
                "string."
            )
        csv_value = payload.get("csv")
        if csv_value is None:
            csv_value = payload.get("content")
        if not isinstance(csv_value, str):
            raise import_service.invalid_import_payload(
                "Submission Import JSON body must include a 'csv' string."
            )
        filename = payload.get("filename")
        if not isinstance(filename, str) or not filename:
            filename = None
        return csv_value, filename
    else:
        raw = await request.body()
        filename = None

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise import_service.invalid_import_payload(
            "Submission Import CSV must be UTF-8 encoded."
        ) from exc
    return text, filename


def _to_read(record: SubmissionImport) -> SubmissionImportRead:
    rows = [
        SubmissionImportRowRead(
            row_number=row.row_number,
            reg_no=row.reg_no,
            submitted_at=row.submitted_at_raw,
            parsed_submitted_at=row.parsed_submitted_at,
            outcome=SubmissionImportOutcome(row.outcome),
            message=row.message,
            student_id=row.student_id,
            slot_id=row.slot_id,
            lane_id=row.lane_id,
        )
        for row in record.rows
    ]
    counts = {outcome: 0 for outcome in SubmissionImportOutcome}
    for row in rows:
        counts[row.outcome] += 1
    return SubmissionImportRead(
        id=record.id,
        session_id=record.session_id,
        uploaded_by_id=record.uploaded_by_id,
        created_at=record.created_at,
        original_filename=record.original_filename,
        summary=SubmissionImportSummary(
            total=len(rows),
            applied=counts[SubmissionImportOutcome.APPLIED],
            unknown_reg_no=counts[SubmissionImportOutcome.UNKNOWN_REG_NO],
            not_booked=counts[SubmissionImportOutcome.NOT_BOOKED],
            invalid=counts[SubmissionImportOutcome.INVALID],
            flagged_finalized=counts[
                SubmissionImportOutcome.FLAGGED_FINALIZED
            ],
        ),
        rows=rows,
    )


@router.post(
    "/{session_id}/submission-imports",
    response_model=SubmissionImportRead,
    status_code=201,
)
async def upload_submission_import(
    session_id: int,
    request: Request,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
) -> SubmissionImportRead:
    csv_text, filename = await _extract_csv(request)
    record = import_service.create_submission_import(
        db,
        session_id=session_id,
        actor=current_user,
        csv_text=csv_text,
        original_filename=filename,
        now=now,
    )
    return _to_read(record)


@router.get(
    "/{session_id}/submission-imports",
    response_model=list[SubmissionImportRead],
)
def list_submission_imports(
    session_id: int,
    db: DbSession,
    current_user: StaffUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[SubmissionImportRead]:
    records = import_service.list_submission_imports(
        db,
        session_id=session_id,
        actor=current_user,
        limit=limit,
        offset=offset,
    )
    return [_to_read(record) for record in records]


@router.get(
    "/{session_id}/submission-imports/{import_id}",
    response_model=SubmissionImportRead,
)
def read_submission_import(
    session_id: int,
    import_id: int,
    db: DbSession,
    current_user: StaffUser,
) -> SubmissionImportRead:
    record = import_service.get_submission_import(
        db,
        session_id=session_id,
        import_id=import_id,
        actor=current_user,
    )
    return _to_read(record)
