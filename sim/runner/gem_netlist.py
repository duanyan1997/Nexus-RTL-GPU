"""Prepare the GEM netlist and its gate-level reference model."""
from collections import Counter
from pathlib import Path
import re
import shutil
import subprocess

from artifacts import digest as sha


def requires_conversion(text):
    # This chooses an external parser, never rewrites types/fields with regex.
    return bool(re.search(r'\b(?:struct|union|typedef|enum)\b|\]\s*\[',text))

def normalize(source,output,tool,expected_sha256,*,command_prefix=None,source_argument=None):
    source=Path(source);output=Path(output);tool=Path(tool)
    if output.exists():raise FileExistsError('refusing existing normalization output')
    receipt=dict(input_sha256=sha(source))
    if not requires_conversion(source.read_text()):
        shutil.copyfile(source,output);receipt['backend']='IDENTITY'
    else:
        if sha(tool)!=expected_sha256:raise ValueError('sv2v SHA does not match approved tool')
        # sv2v normally drops assertions. Preserve them, so unsupported ones fail
        # at the next tool boundary instead of silently losing verification.
        command=[*(command_prefix or [str(tool)]),'--exclude=Assert',str(source_argument or source)]
        try:
            if len(command)>1 and Path(command[0]).name in ('podman','docker') and command[1]=='run':
                from command_process import run_checked
                result=run_checked(command,work=output.parent,receipt_name='normalization',capture_output=True,check=True,timeout=120)
            else:result=subprocess.run(command,capture_output=True,check=True,timeout=120)
        except subprocess.CalledProcessError as error:
            output.with_suffix(output.suffix+'.stderr.log').write_bytes(error.stderr or b'')
            raise
        if not result.stdout.strip():raise ValueError('sv2v emitted empty output')
        if sha(tool)!=expected_sha256:raise ValueError('sv2v SHA changed during conversion')
        output.write_bytes(result.stdout)
        receipt.update(backend='SV2V',command=command,tool_sha256=expected_sha256,
                       stderr=result.stderr.decode('utf-8',errors='replace'))
    receipt['output_sha256']=sha(output)
    return receipt


COMBINATIONAL={'AND2_00_0','AND2_01_0','AND2_10_0','AND2_11_0','AND2_11_1','INV','BUF'}
SEQUENTIAL={'DFF','DFFSR','CKLNQD'}

def classify(netlist,top,registered):
    cells=Counter(cell['type'] for cell in netlist['modules'][top]['cells'].values())
    if set(cells)-COMBINATIONAL-SEQUENTIAL:raise ValueError('unknown/unflattened cell cannot be classified as combinational')
    state=sum(count for kind,count in cells.items() if kind in SEQUENTIAL)
    if not state and registered:raise ValueError('no clock baseline cannot waive required registered outputs')
    return dict(status='STATEFUL_BASELINE_REQUIRED' if state else 'NO_STATE_NO_CLOCK_DIAGNOSTIC',
                sequential_cells=state,cell_counts=dict(cells),
                reason='GEM cuda_test schedules only inferred sequential clock edges; observed snapshot remains mandatory')


def for_gem(pdk):
    pattern=r'\bmodule\s+DFF\s*\([^;]*;.*?\bendmodule\b'
    matches=list(re.finditer(pattern,pdk,flags=re.S))
    if len(matches)!=1:raise ValueError('exactly one DFF model required')
    replacement='''module DFF (CLK, D, Q);
input CLK, D;
output reg Q;
initial Q = 1'b0;
always @(posedge CLK) Q <= D;
endmodule'''
    return '// DFF state starts at zero to match GEM; requires normalized FF initialization.\n'+re.sub(pattern,lambda _:replacement,pdk,flags=re.S)
