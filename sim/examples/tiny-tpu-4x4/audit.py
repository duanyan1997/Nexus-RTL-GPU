"""Check both TPU phases with the independent math and transaction model."""

import json
from pathlib import Path
import sys

from stimulus import SIZE, TARGET_CYCLES, frames, model


def packed_matrix(values, layout, bits):
    axis = list(range(SIZE))
    row = layout['element']
    if (layout['kind'] != 'vec' or row['kind'] != 'vec'
            or layout['length'] != SIZE or row['length'] != SIZE
            or layout['element_offsets'] != [index * SIZE * bits for index in axis]
            or row['element_offsets'] != [index * bits for index in axis]
            or row['element']['width'] != bits):
        raise ValueError('expected row-major, low-index-first TPU layout')
    return sum((value & ((1 << bits) - 1)) << (index * bits) for index, value in enumerate(values))


def audit(work, job=None):
    from io_contract import compare, parse_samples, vcd_samples

    case = json.loads((work / 'case.json').read_text(encoding='utf-8'))
    binding_path = work / 'port-binding.json'
    binding = (json.loads(binding_path.read_text(encoding='utf-8'))['logical_to_physical']
               if binding_path.is_file() else {name: name for name in case['inputs'] | case['outputs']})
    logical_drives = list(frames())
    physical_drives = []
    for drive in logical_drives:
        physical = {binding[name]: int(drive[name]) for name in ('start', 'reset')}
        for name in ('matrix_a', 'matrix_b'):
            port = binding[name]
            values = [word for row in drive[name] for word in row]
            physical[port] = packed_matrix(values, case['input_layouts'][port], 8)
        physical_drives.append(physical)
    if case['frames'] != physical_drives or case['target_cycles'] != TARGET_CYCLES:
        raise ValueError('frozen TPU input frames differ from the independent schedule')

    port = binding['out']
    layouts = case['output_layouts']
    outputs = case['outputs']
    fields = {field['name']: field for field in layouts[port]['fields']}
    if outputs != {port: 514} or set(fields) != {'busy', 'done', 'matrix_c'}:
        raise ValueError('unexpected TPU output layout')

    def encode(row):
        busy, done, values = row
        packed = packed_matrix(values, fields['matrix_c']['layout'], 32)
        return {port: ((int(busy) << fields['busy']['offset'])
                       | (int(done) << fields['done']['offset'])
                       | (packed << fields['matrix_c']['offset']))}

    pre, post, counts = model(logical_drives)
    comparisons = {}
    log = (work / 'reference-source-cpu.log').read_text(encoding='utf-8')
    for prefix, observations, phase in [('PRE', pre, 'pre_sample_phase'), ('SMP', post, 'gpu_sample_phase')]:
        expected = list(map(encode, observations))
        try:
            cpu = parse_samples(log, outputs, len(expected), layouts=layouts, radix=2, prefix=prefix)
        except ValueError as error:
            raise ValueError(f'TPU reference {prefix} is incomplete') from error
        variants = [('original', cpu)]
        if job is not None:
            waveform = work / 'runs' / f'{job}-0' / 'observed.vcd'
            gpu = vcd_samples(waveform, outputs, TARGET_CYCLES, phase=case[phase], layouts=layouts)
            variants.append(('gpu', gpu))
        for name, actual in variants:
            differences = compare(actual, expected[:len(actual)], outputs, layouts=layouts)
            if differences:
                raise ValueError(f'{name} {prefix} disagrees with the TPU model: {differences[:1]}')
            comparisons[f'{name}_{prefix}'] = len(actual)
        completed = next(cycle for cycle, (_, done, _) in enumerate(observations) if done)
        wrong = cpu.copy()
        wrong[completed] = {port: cpu[completed][port] ^ (1 << fields['matrix_c']['offset'])}
        if not compare(wrong, expected, outputs, layouts=layouts):
            raise ValueError('corrupted TPU result passed the independent check')
    return dict(counts, compared=comparisons, bits_per_sample=514, flipped_result_bit_rejected=True)


if __name__ == '__main__':
    work = Path(sys.argv[1]).resolve()
    runner = work if (work / 'io_contract.py').is_file() else Path(__file__).resolve().parents[2] / 'runner'
    sys.path.insert(0, str(runner))
    print(json.dumps(audit(work, *sys.argv[2:]), indent=2))
