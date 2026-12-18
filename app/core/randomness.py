import random


def get_rng() -> random.Random:
    """Return a per-request random generator for shuffles.

    The default generator is freshly seeded from operating-system entropy.
    Tests override this dependency with a seeded ``random.Random`` so
    Auto-assign ordering is deterministic.
    """
    return random.Random()
