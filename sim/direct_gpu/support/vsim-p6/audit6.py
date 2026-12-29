"""CPU qualification guards."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
G = HERE.parents[2]
sys.path[:0] = [str(G/'runner'), str(G/'direct_gpu')]

def check(ok,why):
    if not ok:raise ValueError(why)

def fail_test(f,*args):
    try:f(*args)
    except ValueError:return
    raise AssertionError('negative control accepted')
