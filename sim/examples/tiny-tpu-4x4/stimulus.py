"""Fixed Tiny TPU workload with signed extrema, busy starts and reset abort."""

from tpu_workload import matmul, transactions


SIZE = 4
LATENCY = 3 * SIZE
ZERO = [0] * (SIZE * SIZE)
POISON = [17] * (SIZE * SIZE)
TARGET_CYCLES = 200


def matrix(values):
    return [values[offset:offset + SIZE] for offset in range(0, len(values), SIZE)]


def frames():
    def row(a=ZERO, b=ZERO, start=False, reset=False):
        return dict(reset=reset, start=start, matrix_a=matrix(a), matrix_b=matrix(b))

    pattern = transactions(SIZE, 12)
    extremes = [-128 if i % 2 == 0 else 127 for i in range(SIZE)]
    columns = extremes * SIZE
    rows = [value for value in extremes for _ in range(SIZE)]
    pattern.extend([(rows, columns), (ZERO, POISON)])

    yield from (row(reset=True) for _ in range(4))
    for index, (a, b) in enumerate(pattern):
        if index == 2:
            yield row(POISON, POISON, start=True)
            yield from (row(rows, columns, start=True) for _ in range(SIZE + 2))
            yield row(start=True, reset=True)
            yield row(reset=True)
            yield row()
            yield row()
        yield row(a, b, start=True)
        yield from (row(POISON, POISON, start=True) for _ in range(LATENCY))
    yield from (row() for _ in range(5))


def model(drives):
    """Run the controller contract and independent matrix multiplication."""
    remaining = 0
    pending = None
    result = ZERO
    done = False
    pre, post = [], []
    counts = dict(accepted=0, completed=0, aborted=0, ignored_start=0)
    for drive in drives:
        pre.append((bool(remaining), done, result))
        done = False
        if drive['reset']:
            counts['aborted'] += int(remaining > 0)
            remaining, pending, result = 0, None, ZERO
        elif remaining:
            counts['ignored_start'] += int(drive['start'])
            remaining -= 1
            if remaining == 0:
                done, result = True, pending
                counts['completed'] += 1
        elif drive['start']:
            a = [word for row in drive['matrix_a'] for word in row]
            b = [word for row in drive['matrix_b'] for word in row]
            remaining, pending = LATENCY, matmul(a, b, SIZE)
            counts['accepted'] += 1
        post.append((bool(remaining), done, result))
    if remaining or len(pre) != TARGET_CYCLES + 2 or counts != dict(
        accepted=15, completed=14, aborted=1, ignored_start=174
    ):
        raise ValueError(f'incomplete TPU workload: {counts}, frames={len(pre)}')
    return pre, post, counts
