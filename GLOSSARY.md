# VivaFlow

The shared language of VivaFlow, a web application for running live lab evaluations (vivas), queue scheduling, and rubric grading.

## Language

### Sessions and queues

**Evaluation Session**:
A scheduled lab evaluation event created by an instructor, with a start window, slot duration, buffer policy, rubric, and penalty rules.
_Avoid_: Lab, Exam, Session (alone)

**Lane**:
One Teaching Assistant's ordered sequence of Slots within an Evaluation Session. Multiple Lanes run in parallel.
_Avoid_: Sub-queue, Track, Stream

**Slot**:
A reserved turn in a Lane for one student at a scheduled start time, moving through states from Waiting to Completed or No-Show.
_Avoid_: Booking, Appointment, Queue entry

**Auto-assign**:
A staff-triggered action that randomly assigns a supplied list of students to open Slots across a session's Lanes without moving existing bookings.
_Avoid_: Enrollment, Roster import

**Break**:
A scheduled gap or live pause in a Lane during which no new viva starts; it absorbs overruns and pushes downstream Estimated Starts later, and a live Break may be ended early.
_Avoid_: Buffer, Pause

**Check-in**:
A student's timestamped confirmation that they are present for their Slot.

**Estimated Start (ETA)**:
The live projected start time of a waiting Slot.
_Avoid_: Wait time, Slot time

**Ripple Recalculation**:
The deterministic recomputation of downstream Slots' Estimated Starts in a Lane after a Slot starts, completes, overruns, finishes early, or is marked no-show.

### Assessment

**Evaluation**:
The single assessment record for a Slot, holding rubric criterion scores, late penalty, final score, feedback, and finalization time. One Slot has exactly one Evaluation.
_Avoid_: Viva (in data and API discussion), Grade, Mark, Result

**Rubric Criterion**:
A weighted component of an Evaluation Session's rubric with a title, maximum score, and weight percentage; all weights in a session must total 100%.
_Avoid_: Category, Question, Weight row

**Submission Deadline**:
The session-level cutoff against which a student's submission time is judged.
_Avoid_: Due date (for the viva slot), Slot start

**Late Submission**:
Submission of work after the Submission Deadline, which triggers the configured mark deduction.
_Avoid_: Late arrival

**Late Penalty**:
The tiered percentage deduction applied to an Evaluation's weighted total for a Late Submission, never reducing the score below zero.

**Submission Import**:
A staff-uploaded CSV mapping student registration numbers to external submission timestamps for an Evaluation Session.
_Avoid_: Portal sync, Upload

**TA Consistency View**:
An instructor analytics view comparing each Teaching Assistant's average awarded percentage per Rubric Criterion and overall final score against the session mean.
_Avoid_: Fairness score, Bias detector

### Queue edge cases

**Late Arrival**:
A Check-in after the grace window; it affects queue handling only, never marks.
_Avoid_: Late submission

**No-show**:
A Slot whose student has not checked in by the grace window after the scheduled start. A first No-show is re-queued; a second is terminal.
_Avoid_: Absent, Miss

**Re-queue**:
The one-time move of a no-show student's Slot three positions back in the same Lane as a second chance.
_Avoid_: Bump, Defer
