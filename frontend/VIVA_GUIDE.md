# VivaFlow frontend viva notes

## What to show in five minutes

1. Use separate browser tabs for instructor, TA and student. The [root README](../README.md) lists seed-demo credentials. Click the TA name to find the numeric user ID. Use an extra student such as student25@vivaflow.dev (registration number FA23-BCS-125) for a fresh booking.
2. As instructor, create a small Evaluation Session starting around the demo time, ending 30 minutes later. Set the deadline, a 10 minute Slot, a 5 minute grace period and optionally a Late Penalty tier of 0=10. Dates on screen use the device timezone. New Evaluation Sessions use the backend default Asia/Karachi timezone for naive CSV timestamps.
3. Add one criterion called Implementation with 10 marks and 100% weight. Add the TA by ID. Publish and note the Evaluation Session ID. Publishing freezes configuration and creates Slots. A custom demo avoids old bookings that might already be past grace.
4. As student, refresh the list, open the new Evaluation Session and book the first Slot. Refresh to show recovery. Cancel and rebook while open if time permits.
5. As instructor, start the Evaluation Session. As student, refresh the detail page or enter the ID under My Slots and check in. As TA, refresh the assigned list and open the active Lane. Start the viva, enter 8 and save a draft. Finalize. With no penalty the result should be 80. Show the student's private result.
6. As instructor, click **Update reports** after grading to show analytics and TA consistency (an ordinary Refresh does not refresh the independent analytics hooks). Download grades and optionally correct a finalized score with a reason. Show the audit history. Complete only after every booked Slot is completed or a terminal No-show. This locks corrections.

For a Late Penalty demo upload a CSV before finalization with exactly this header and a matching booked registration number. Change the timestamp to fall after the chosen deadline.

```csv
reg_no,submitted_at
FA23-BCS-125,2026-12-21T11:00:00+05:00
```

## Questions to expect

**Where does the role come from?** Registration sends full_name, registration_number, email and password. Only students self-register. Login returns a bearer token. main.jsx calls /auth/me to restore identity and mounts routes for that role. The server checks permissions on every request. Sign-out clears the tab token. There is no server logout endpoint. JavaScript can read sessionStorage, so avoid injecting untrusted HTML.

**Why a proxy?** api.js uses Fetch with relative /api/v1 paths. Vite forwards requests to port 8000 so the browser talks to a single origin. api.js handles the backend error envelope, empty responses, CSV downloads and expired credentials.

**Why polling?** Queue.jsx and Student.jsx refresh live views every five seconds. ui.jsx cancels the timer on unmount and ignores stale responses. On a transient same-path poll failure, loaded data and any unsaved form stay mounted while an error and Retry notice appears. The server computes Estimated Starts and runs the lazy No-show sweep. A waiting student keeps the scheduled floor, while a checked-in student can move earlier. A first No-show can be re-queued once if space permits. Late arrival affects the queue. Late Submission affects marks.

**Where is state kept?** React state holds form and request data. React Router keeps the role and Evaluation Session ID in the URL. Staff.jsx manages setup and assignment. Reports.jsx displays server aggregates. No client grading or scheduling algorithm is needed.

## Build status and API constraints

Implemented role-based access, instructor scheduling, student booking, the TA console and instructor analytics. The student listing returns open Evaluation Sessions only. Browser local storage keeps per-user shortcuts to previously visited bookings. The server checks /me/slot again for active or completed work. On another browser or after staff assignment, use the Evaluation Session ID. Refresh after lifecycle changes.

The API has a student directory but no TA directory. Ask for the TA profile ID. Queue reads do not expose the live Break ID, so the posting browser remembers it in browser local storage for that Lane and prefills the End/Cancel form. The UI cannot confirm the remembered ID from queue reads; the server validates the supplied ID (that Lane's pending/active live Break) when End/Cancel is submitted, another browser must enter the numeric ID manually, and clearing browser storage loses the shortcut. History is now paginated with Previous/Next; the student directory still shows the first API page, so narrow student searches as needed. The UI supports adding, editing and removing draft criteria, adding and removing Lanes, and scheduling or removing after-Slot Breaks. Advanced draft operations remain API-only: reordering criteria, deleting a draft Evaluation Session, reassigning a Lane's TA, and clock-window scheduled Break creation or editing an existing scheduled Break.

The frontend branch frontend/hashaam is merged into main; these notes supplement the root README and this guide.

## Code to explain

- In main.jsx, login stores the bearer token and profile calls /auth/me. React Router selects the matching dashboard and redirects wrong-role routes.
- In ui.jsx, Form collects named fields and prevents duplicate submissions. useRead waits for a response before scheduling the next request. Cleanup cancels the timer and aborts a pending Fetch on refresh or navigation.
- In Staff.jsx, Setup converts local dates to ISO timestamps. Draft sends criterion changes and displays the server's weight total. Allocation handles manual and automatic assignment.
- Student.jsx restores the booked Slot. Live polls the private view; NoShowWatch polls for reinstatement and Refresh reloads corrected results. Queue.jsx uses the staff view and Scores sends numeric criterion marks. A draft can be partial, blank input cannot erase a saved mark, and corrections send only changed fields. Completion requires every criterion.
- Reports.jsx displays aggregate statistics with native progress bars and paginated history. The score distribution endpoint supplies summary statistics, so the chart shows minimum, median, mean and maximum. A missing average is shown as a dash. TA consistency flags are prompts for review; **Update reports** refreshes the analytics hooks.

**Why does a score of 8 out of 10 become 72?** At 100% weight it earns 80. A 10% Late Penalty deducts 8. FastAPI performs and stores the calculation.

**What if two people try to reserve the same Slot?** The backend resolves the conflict. The frontend displays the error and reloads availability.

**How do you handle expired credentials?** A 401 for the current token clears it and redirects to sign-in. A 403 displays a permission error and preserves the login.

**What if the instructor closes the Evaluation Session while a TA is grading?** Completion is blocked while a booked Slot is unresolved. After completion a live read may return 409 with session_not_active. The frontend stops that poll and reloads the session so the TA can review final results.

