# Sessions run parallel TA lanes

Status: accepted

An Evaluation Session may have multiple Teaching Assistants evaluating simultaneously. Each Slot belongs to exactly one Lane owned by its assigned TA, and Ripple Recalculation only shifts downstream Slots within the same Lane. A single-TA session is modelled as one Lane; this adds a lane dimension to scheduling and ETAs but supports multi-TA parallel queues and per-TA analytics without a later schema rewrite.
