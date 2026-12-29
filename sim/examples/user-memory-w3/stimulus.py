"""Fixed legal schedule for the 3-write-port, depth-5 Memory load.

Read-before-write semantics; among simultaneous writes port 2 > 1 > 0.
"""

DEPTH = 5
SLOT = 12
RESET = 4
TRANSACTIONS = 6 * 16
TARGET = 2 * (RESET + 1) + SLOT * TRANSACTIONS


def plan(depth):
    def command(read, row0, row1, row2, data0, data1, data2,
                enable0=False, enable1=False, enable2=False):
        return dict(read_row=read, row0=row0, row1=row1, row2=row2,
                    data0=data0, data1=data1, data2=data2,
                    enable0=enable0, enable1=enable1, enable2=enable2)

    for address in range(16):
        row = address % depth
        nxt = (row + 1) % depth
        value = address * 7 + 3
        yield command(row, row, row, row, value, value + 1, value + 2, True, True, True)
        yield command(row, row, row, row, value + 3, value + 4, value + 5, False, True, True)
        yield command(row, row, nxt, row, value + 6, value + 7, value + 8, True, False, True)
        yield command(row, row, row, row, 255, 254, 253)
        yield command(nxt, nxt, nxt, nxt, 252, 251, 250)
    yield None
    for address in range(16):
        row = address % depth
        yield command(row, row, row, row, 249, 248, 247)


def answers(commands, depth):
    contents = [None] * depth
    for command in commands:
        if command is None:
            contents = [None] * depth
            continue
        yield contents[command['read_row']]
        for port in (2, 1, 0):
            if command['enable%d' % port]:
                contents[command['row%d' % port]] = command['data%d' % port]


def schedule():
    def bundle(command, ready, reset=False):
        return dict(reset=reset,
                    command=dict(valid=command is not None, payload=command),
                    result=dict(ready=ready))

    for _ in range(RESET):
        yield bundle(None, False, reset=True)
    yield bundle(None, False)
    for command in plan(DEPTH):
        if command is None:
            for _ in range(RESET):
                yield bundle(None, False, reset=True)
            yield bundle(None, False)
            continue
        for step in range(SLOT):
            yield bundle(command if step == 0 else None, step >= 6)
    yield bundle(None, True)
    yield bundle(None, True)


def frames():
    return list(schedule())
