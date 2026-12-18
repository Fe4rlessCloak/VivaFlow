# No-show sweep runs lazily on queue access

Status: accepted

A waiting Slot whose scheduled start plus the grace window has passed without Check-in is automatically marked No-show (and re-queued or made terminal) and downstream Estimated Starts are recalculated when the next queue API request touches the Lane, rather than by a background cron job or only by explicit TA action. This keeps students' Estimated Starts truthful without adding scheduler infrastructure; TA/instructor overrides can reinstate or manually re-queue a Slot, and every transition is recorded as a queue event with actor and timestamp.
