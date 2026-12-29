"""M4 proof-debt regression: Memory with THREE write ports (beyond the verified
two-write corpus), non-power-of-two depth (5), synchronous read (old data),
same-edge multi-write priority, backpressure and mid-run reset — one shared
parameterized Memory load.

Covers OPEN item memory: multi-write priority beyond two ports and same-edge
collisions combining several read/write ports (+ reinforces non-pow2/reset/
uninitialized-validity). Read is issued before the writes, so it returns the
pre-write value; among simultaneous writes the highest port index wins.
"""
import nexus
from nexus import Bool, Event, In, Index, Maybe, Memory, Out, U, struct


@struct
class Tx[D: int]:
    read_row: Index[D]
    row0: Index[D]
    row1: Index[D]
    row2: Index[D]
    data0: U[8]
    data1: U[8]
    data2: U[8]
    enable0: Bool
    enable1: Bool
    enable2: Bool


@nexus.module
async def ram3[D: int](
    command: In[Event[Tx[D]]],
    *,
    result: Out[Event[Maybe[U[8]]]],
) -> None:
    memory = Memory(U[8], depth=D, write_ports=3)
    read = memory.read_port(0)
    write0 = memory.write_port(0)
    write1 = memory.write_port(1)
    write2 = memory.write_port(2)
    while True:
        t = await command
        value = await (
            read.read(t.read_row),
            write0.write(t.row0, t.data0, enable=t.enable0),
            write1.write(t.row1, t.data1, enable=t.enable1),
            write2.write(t.row2, t.data2, enable=t.enable2),
        )
        yield result(value)


@nexus.module
async def memory_w3(
    command: In[Event[Tx[5]]],
    *,
    result: Out[Event[Maybe[U[8]]]],
) -> None:
    r = ram3[5](command)
    result.forward(r.result)
