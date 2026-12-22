"""Bounded in-memory activity log. All times are actual wall clock seconds, not candle time."""
import time
from collections import deque

class FeedActivity:
    def __init__(self,candle_minutes=15):
        self.candle_minutes=candle_minutes
        self.attempts=0
        self.successes=0
        self.errors=0
        self.last_attempt=None
        self.last_success=None
        self.last_error=None
        self.events=deque(maxlen=24)

    def begin(self):
        self.attempts+=1
        self.last_attempt=int(time.time())

    def finish(self,processed=0,error=None):
        now=int(time.time())
        if error:
            self.errors+=1
            self.last_error=error
            result="ERROR"
            msg=error
        else:
            self.successes+=1
            self.last_success=now
            self.last_error=None
            result="OK"
            msg=(f"{processed} completed candle(s) processed; strategy evaluated." if processed
                 else f"Market data checked; no new completed {self.candle_minutes}-minute candle.")
        self.events.append({"time":now,"result":result,"message":msg})

    def status(self):
        return {"attempts":self.attempts,"successes":self.successes,"errors":self.errors,
                "last_attempt":self.last_attempt,"last_success":self.last_success,
                "last_error":self.last_error,"events":list(self.events)}
