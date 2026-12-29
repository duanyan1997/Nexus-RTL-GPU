"""Bounded retry for transport loss only; callers must use idempotent operations."""
import time

class TransportFailure(RuntimeError):pass

def recover(action,seconds,*,clock=time.monotonic,pause=time.sleep,notify=print):
    deadline=clock()+seconds;attempt=0
    while True:
        try:return action()
        except TransportFailure as error:
            remaining=deadline-clock()
            if remaining<=0:raise
            attempt+=1
            notify(f'Transport retry {attempt}: same frozen run/operation, no new job; {remaining:.0f}s remaining')
            pause(min(2,remaining))
            if clock()>=deadline:raise error
