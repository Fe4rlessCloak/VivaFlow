# VivaFlow frontend

CSC336 Web Technologies · COMSATS University Islamabad  
Hashaam Sargaana (FA24-BCS-047) · Frontend and integration  
Abdullah Faisal · Backend

## Run locally

Use the [backend setup](../README.md) to prepare PostgreSQL, migrate, seed demo accounts and run FastAPI at 127.0.0.1 on port 8000. In another terminal at the repository root, use a recent Node.js installation (tested with 26.15.1).

```powershell
cd frontend
npm.cmd ci
npm.cmd run dev
```

Open the URL printed by Vite, normally http://localhost:5173. On macOS or Linux use npm instead of npm.cmd. The dev server forwards /api to FastAPI. No frontend environment variables are required. For deployment, route /api to FastAPI and send other browser routes to index.html.

## Verification

From frontend, run `npm.cmd test` for the Fetch helper and `npm.cmd run build` for the production bundle. Run `node smoke.mjs` with a fresh open seed-demo dataset, FastAPI running, port 5192 free and Edge installed. Set BROWSER_CHANNEL to chrome for Google Chrome. The browser check signs in as the three demo roles, visits their first Evaluation Session, reloads, checks profile and signs out. A separate intercepted browser flow simulates booking through grading. Use a disposable demo database for demonstrations. Reading an active queue can trigger the backend No-show sweep.

For the real write test run `node integration.mjs` from frontend with port 5193 free. This creates a new local Evaluation Session on every run and uses the seeded users. It changes only that new Evaluation Session and its related records. Successful runs leave a completed record. Interrupted runs can leave test records in an earlier state. Do not run it against a shared production environment.

## Demo accounts

Use the public passwords in the [seed-demo table](../README.md) in the backend README, lines 162–167. The browser scripts read that table locally through demo.mjs. No password or token belongs in the browser bundle.

| Portal | Demo email | Password source |
| --- | --- | --- |
| Instructor | instructor@vivaflow.dev | Demo Instructor row |
| TA | ta@vivaflow.dev | Demo TA row |
| Student | student@vivaflow.dev | Demo Student row |

## Files and features

| Path | Responsibility |
| --- | --- |
| src/main.jsx | Registration, login, user profile, role routes and Evaluation Session lists |
| src/api.js, src/ui.jsx | Authenticated Fetch, error handling, polling, forms and status labels |
| src/Staff.jsx | Scheduling, weighted rubric CRUD, Lanes, scheduled Breaks, lifecycle actions, assignments and CSV imports |
| src/Student.jsx | Booking, cancellation, Check-in, live ETA and private results |
| src/Queue.jsx | Live Lane controls, overrides, Breaks, grading, draft notes and corrections |
| src/Reports.jsx | Score, duration, penalty and TA charts, consistency, history and grade CSV |
| src/style.css, vite.config.js | Tailwind styles and development proxy |
| test/, smoke.mjs, integration.mjs | Fetch tests, browser checks and live integration exercise |

## Limits

The backend lists only open Evaluation Sessions to students. Use My Slots or the ID for active and completed work. TA lookup requires a profile ID. A live Break created elsewhere requires its numeric ID to end early. Scheduled Break creation supports the after-Slot format. History and directory results show the first API page. Refresh after lifecycle changes and use Update reports for the latest statistics.

See the [viva guide](VIVA_GUIDE.md) for design decisions, likely questions and the presentation sequence.

