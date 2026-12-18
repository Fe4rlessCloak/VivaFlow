from pydantic import Field

from app.schemas.session import StrictRequest


class ManualAssignmentRequest(StrictRequest):
    student_id: int = Field(gt=0)
