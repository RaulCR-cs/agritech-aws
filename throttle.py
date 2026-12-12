"""The request cap from template.yaml, rebuilt locally so the dry run behaves like the real API.

API Gateway throttles with a token bucket: the bucket holds up to `burst` tokens, refills at
`rate` tokens a second, and every request takes one. An empty bucket means a 429.
"""
import pathlib
import re
import threading
import time

TEMPLATE = pathlib.Path(__file__).with_name("template.yaml")


def limits_from_template(path=TEMPLATE):
    """Read (rate, burst) straight from template.yaml so the local cap can't drift from the deployed one."""
    text = pathlib.Path(path).read_text()
    rate = re.search(r"ThrottlingRateLimit:\s*([\d.]+)", text)
    burst = re.search(r"ThrottlingBurstLimit:\s*(\d+)", text)
    if not (rate and burst):
        raise ValueError(f"no throttling settings in {path}")
    return float(rate.group(1)), int(burst.group(1))


class TokenBucket:
    def __init__(self, rate, burst, clock=time.monotonic):
        self.rate, self.burst, self.clock = rate, burst, clock
        self.tokens = float(burst)
        self.last = clock()
        self.lock = threading.Lock()

    def take(self):
        """True if the request may go through, False if it should get a 429."""
        with self.lock:
            now = self.clock()
            self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens >= 1:
                self.tokens -= 1
                return True
            return False
