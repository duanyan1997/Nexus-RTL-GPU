"""Generate a complete bit-level trace independently of the HDL compiler."""
import json
from pathlib import Path
import random

rng=random.Random(20261114);frames=[];expected=[]
for c in range(130):
    lhs=rng.randrange(8192);rhs=lhs if c%7==0 else rng.randrange(8192);shift=rng.randrange(16)
    reset=int(c<4 or c==65);previous=0 if reset else (lhs+rhs)&8191
    frames.append(dict(reset=reset,lhs=lhs,rhs=rhs,shift=shift))
    expected.append(dict(history=previous,mixed=((lhs^rhs)+(previous>>shift))&8191,equal=int(lhs==rhs),odd=(lhs^rhs).bit_count()%2))
case=dict(schema=1,source='design.py',entry='packet_mix',files=['design.py'],
          inputs=dict(reset=1,lhs=13,rhs=13,shift=13),outputs=dict(history=13,mixed=13,equal=1,odd=1),
          frames=frames,expected=expected,target_cycles=128,observation='POST_EDGE_SETTLED',registered_outputs=['history'])
Path(__file__).with_name('case.json').write_text(json.dumps(case,indent=2))
print('WROTE_USER_CASE_NOT_GPU_PASS')
