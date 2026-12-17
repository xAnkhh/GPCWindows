"""Daemon lifetime rule (D-026), as plain logic with an injected clock.

- A GUI `goodbye` ends the daemon at once.
- A GUI connection lost without `goodbye` (crash) starts a grace period;
  a GUI that says hello before it runs out cancels it.
- ctl clients never keep the daemon alive.
- A GUI-started daemon that no GUI reaches within the grace period after
  start (the GUI died while starting it) ends too.
- --standalone ignores all of this; only a signal ends the daemon.
"""
import time

GRACE_S = 10.0


class Lifetime:
    def __init__(self, standalone=False, grace=GRACE_S, clock=time.monotonic):
        self.standalone = standalone
        self.grace = grace
        self.clock = clock
        self.guis = set()
        # Grace running until then; it also covers the first GUI's hello.
        self.deadline = None if standalone else clock() + grace
        self.exit_now = False

    def hello(self, cid, role):
        if role == "gui":
            self.guis.add(cid)
            self.deadline = None

    def goodbye(self, cid):
        if cid in self.guis:
            self.guis.discard(cid)
            if not self.guis and not self.standalone:
                self.exit_now = True

    def lost(self, cid):
        """Connection closed. Returns True when that started the grace period."""
        if cid not in self.guis:
            return False
        self.guis.discard(cid)
        if self.guis or self.standalone:
            return False
        self.deadline = self.clock() + self.grace
        return True

    def timeout(self):
        """Seconds until the grace period ends (for the event loop), or None."""
        if self.deadline is None:
            return None
        return max(self.deadline - self.clock(), 0.0)

    def should_exit(self):
        if self.exit_now:
            return True
        return self.deadline is not None and self.clock() >= self.deadline
