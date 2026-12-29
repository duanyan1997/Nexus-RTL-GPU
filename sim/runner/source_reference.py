"""Freeze original four-state RTL as an explicit source-equivalence reference."""
import hashlib
import json
from pathlib import Path
import re
from io_contract import testbench,parse_samples,compare
from observable_bits import validate_row
from reference_tool import sha,verify_reference
from stimulus_adapter import audit_input_protocol
from case_contract import CLAIM
from case_contract import reference_run_timeout


def frame_sha(case):
    return hashlib.sha256(json.dumps(case['frames'],sort_keys=True,separators=(',',':')).encode()).hexdigest()


def read_rows(case,text):
    rows={};stats={}
    for prefix,key in [('PRE','expected_pre'),('SMP','expected')]:
        data=parse_samples(text,case['outputs'],len(case['frames']),layouts=case['output_layouts'],radix=2,prefix=prefix)
        rows[key]=data
        stats[prefix]=dict(frames=len(data),defined_bits=sum(sum(m.bit_count() for m in validate_row(r,case['output_layouts'])[1].values()) for r in data))
    audit_input_protocol(case,rows['expected_pre'])
    return rows,stats


def verify_waveform(path, case, rows):
    """Sample the raw testbench VCD at the actual reference PRE/SMP times."""
    widths = {'clk': 1, **case['inputs'], **case['outputs']}
    signals, values = {}, {}
    timestamp, sample = -1, 0
    samples = len(case['frames']) * 2
    with path.open(encoding='ascii') as waveform:
        header = []
        for line in waveform:
            header.append(line)
            if line.strip() == '$enddefinitions $end':
                break
            fields = line.split()
            if fields and fields[0] == '$var':
                _, _, width, signal, name, *_ = fields
                if name not in widths or widths[name] != int(width) or name in signals:
                    raise ValueError('source waveform declaration differs')
                signals[name] = signal
        if (set(signals) != set(widths) or not re.search(r'\$timescale\s+1ps\s+\$end', ''.join(header))
                or header[-1].strip() != '$enddefinitions $end'):
            raise ValueError('incomplete source waveform declarations or timescale')
        for line in waveform:
            event = line.strip()
            if not event or event.startswith('$'):
                continue
            if event.startswith('#'):
                next_tick = int(event[1:])
                if next_tick <= timestamp:
                    raise ValueError('source waveform timestamps out of order')
                while sample < samples:
                    cycle, post = divmod(sample, 2)
                    if next_tick <= 10000 * cycle + (16000 if post else 11000):
                        break
                    if any(signal not in values for signal in signals.values()):
                        raise ValueError('incomplete source waveform values')
                    signals_at_sample = {}
                    for name, width in widths.items():
                        bits = values[signals[name]]
                        if len(bits) > width:
                            raise ValueError('source waveform value exceeds width')
                        pad = bits[0] if bits[0] in 'xz' else '0'
                        signals_at_sample[name] = bits.rjust(width, pad)
                    for name, expected in {'clk': post, **case['frames'][cycle]}.items():
                        if signals_at_sample[name] != format(expected, f'0{widths[name]}b'):
                            raise ValueError(f'source waveform differs on {name} at cycle {cycle}')
                    observed = {name: signals_at_sample[name] for name in case['outputs']}
                    expected = rows['expected' if post else 'expected_pre'][cycle]
                    if compare([observed], [expected], case['outputs'], layouts=case['output_layouts']):
                        raise ValueError(f'source waveform differs from reference trace at cycle {cycle}')
                    sample += 1
                timestamp = next_tick
            else:
                if event.startswith('b'):
                    bits, signal = event[1:].split()
                else:
                    bits, signal = event[0], event[1:]
                if not re.fullmatch('[01xXzZ]+', bits):
                    raise ValueError('invalid source waveform value')
                values[signal] = bits.lower()
    if sample != samples:
        raise ValueError(f'incomplete source waveform {sample}/{samples}')


def capture_reference(case,work,reference,run):
    work=Path(work)
    if case.get('profile')!='stimulus' or case.get('validation_claim')!=CLAIM or case.get('reference_pending') is not True:
        raise ValueError('explicit pending source-equivalence request required')
    waveform = work/'reference-source.vcd'
    if any((work/name).exists() for name in ('reference-source.v', 'source-reference.json', waveform.name)):
        raise FileExistsError('refusing existing source reference')
    verify_reference(reference)
    source_sha=sha(work/'raw.sv');frames_sha=frame_sha(case)
    tools={n:sha(p) for n,p in reference['tools'].items()}
    (work/'reference-source.v').write_text(testbench(case,case['top'],False,source_waveform=True),encoding='utf-8')
    commands=[[str(a) for a in [*reference['compiler'],'-g2012','-s','tb','-o',work/'reference-source.vvp',work/'reference-source.v',work/'raw.sv']],
              [str(a) for a in [*reference['runtime'],work/'reference-source.vvp']]]
    run(commands[0],'reference-source-build.log')
    budget=reference_run_timeout(case,default=180)
    run(commands[1],'reference-source-cpu.log',budget)
    rows,stats=read_rows(case,(work/'reference-source-cpu.log').read_text(encoding='utf-8'))
    verify_reference(reference)
    if (tools!={n:sha(p) for n,p in reference['tools'].items()} or sha(work/'raw.sv')!=source_sha or frame_sha(case)!=frames_sha):
        raise ValueError('source/reference tool/input drift during capture')
    result=dict(case,**rows);result['reference_pending']=False
    result['reference_waveform'] = waveform.name
    receipt=dict(status='SOURCE_REFERENCE_CAPTURED_NOT_GPU',validation_claim=CLAIM,source_sha256=source_sha,
                 frames_sha256=frames_sha,log_sha256=sha(work/'reference-source-cpu.log'),
                 waveform_sha256=sha(waveform),
                 tools=tools,reference=reference['metadata'],commands=commands,phases=stats,
                 reference_run_timeout_seconds=budget)
    (work/'source-reference.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
    verify_captured_reference(work,result)
    return result


def verify_captured_reference(work,case):
    work=Path(work)
    if case.get('profile')!='stimulus' or case.get('validation_claim')!=CLAIM or case.get('reference_pending') is not False:
        raise ValueError('source-equivalence classification missing')
    receipt=json.loads((work/'source-reference.json').read_text(encoding='utf-8'))
    budget=receipt.get('reference_run_timeout_seconds',180)
    if type(budget) is not int or budget!=reference_run_timeout(case,default=180):
        raise ValueError('source reference execution budget differs')
    if (receipt['status']!='SOURCE_REFERENCE_CAPTURED_NOT_GPU' or receipt['validation_claim']!=CLAIM
        or receipt['source_sha256']!=sha(work/'raw.sv') or receipt['frames_sha256']!=frame_sha(case)
        or receipt['log_sha256']!=sha(work/'reference-source-cpu.log')):
        raise ValueError('frozen original reference identity differs')
    tools=json.loads((work/'tools.json').read_text(encoding='utf-8'))
    if receipt['tools']!={n:tools[n]['sha256'] for n in ['iverilog','vvp']}:
        raise ValueError('source reference tools differ from actual reference receipt')
    if receipt['reference']!=json.loads((work/'reference-backend.json').read_text(encoding='utf-8')):
        raise ValueError('source reference backend differs')
    rows,stats=read_rows(case,(work/'reference-source-cpu.log').read_text(encoding='utf-8'))
    if 'reference_waveform' in case or 'waveform_sha256' in receipt:
        waveform = work/'reference-source.vcd'
        if case.get('reference_waveform') != waveform.name or receipt.get('waveform_sha256') != sha(waveform):
            raise ValueError('frozen source waveform identity differs')
        verify_waveform(waveform, case, rows)
    if receipt['phases']!=stats:raise ValueError('source reference completeness differs')
    for key,expected in rows.items():
        if compare(case[key],expected,case['outputs'],layouts=case['output_layouts']):
            raise ValueError('frozen expectation differs from original four-state source')
