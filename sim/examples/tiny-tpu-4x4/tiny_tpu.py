"""Matrix transaction controller with live wiring to the systolic array.

Each iteration computes next state, then commits it at ``await nexus.cycle()``.
Completed results remain visible until the next matrix is ready.
"""

import nexus

from processing_element import SignedValue
from systolic_array import systolic_array


@nexus.struct
class TPUOutput[N: int]:
    busy: nexus.Bool
    done: nexus.Bool
    matrix_c: nexus.Vec[N, nexus.Vec[N, nexus.S[32]]]


def zero_matrix(size: int, scalar_type: type):
    zero = SignedValue[scalar_type](value=0).value
    row = nexus.VecInit(nexus.vector(size, init=zero))
    return nexus.VecInit(nexus.vector(size, init=row))


def input_lanes(matrix_a, busy, phase, size: int):
    activations = nexus.vector(size)
    valid = nexus.vector(size)
    for lane in range(size):
        end_phase: int = lane + size
        lane_valid = busy & (phase >= lane) & (phase < end_phase)
        activation = matrix_a[0][lane] & 0
        for row in range(size):
            input_phase: int = row + lane
            activation = activation | nexus.mux(
                phase == input_phase, matrix_a[row][lane], 0
            )
        activations[lane] = nexus.mux(lane_valid, activation, 0)
        valid[lane] = lane_valid
    return nexus.VecInit(activations), nexus.VecInit(valid)


def capture_matrix(work, bottom_sums, phase, size: int):
    rows = nexus.vector(size)
    for row in range(size):
        captured = nexus.vector(size)
        for column in range(size):
            captured[column] = nexus.mux(
                phase == row + column + size,
                bottom_sums[column],
                work[row][column],
            )
        rows[row] = nexus.VecInit(captured)
    return nexus.VecInit(rows)


@nexus.module
async def tiny_tpu[N: int](
    matrix_a: nexus.In[nexus.Stream[nexus.Vec[N, nexus.Vec[N, nexus.S[8]]]]],
    matrix_b: nexus.In[nexus.Stream[nexus.Vec[N, nexus.Vec[N, nexus.S[8]]]]],
    start: nexus.In[nexus.Stream[nexus.Bool]],
    *,
    out: nexus.Out[nexus.Stream[TPUOutput[N]]],
) -> None:
    a_latched: nexus.Vec[N, nexus.Vec[N, nexus.S[8]]] = zero_matrix(N, nexus.S[8])
    work: nexus.Vec[N, nexus.Vec[N, nexus.S[32]]] = zero_matrix(N, nexus.S[32])
    result: nexus.Vec[N, nexus.Vec[N, nexus.S[32]]] = zero_matrix(N, nexus.S[32])
    phase: nexus.U[nexus.addr_width(3 * N)] = 0
    busy_state: nexus.Bool = False
    done_state: nexus.Bool = False

    a_live = nexus.live(a_latched)
    phase_live = nexus.live(phase)
    busy_live = nexus.live(busy_state)
    activations, activation_valid = input_lanes(a_live, busy_live, phase_live, N)
    array = systolic_array[N](
        activations=activations,
        activation_valid=activation_valid,
        weights=matrix_b,
        load_weights=start & ~busy_live,
    )
    bottom_sums = array.out
    out.drive(
        TPUOutput[N](
            busy=busy_live,
            done=nexus.live(done_state),
            matrix_c=nexus.live(result),
        )
    )

    while True:
        previous_work = work
        phase_value = phase
        busy = busy_state
        accepted = start.observe() & ~busy
        if accepted:
            a_latched = matrix_a.observe()
            # Every cell is replaced in phases N through 3*N-2 before publication.
            # Retaining the previous scratch contents avoids a wide launch-clear
            # mux; the separate result register keeps completed matrices stable.
            phase: nexus.U[nexus.addr_width(3 * N)] = 0
            busy_state = True
            done_state = False
        elif busy:
            work = capture_matrix(previous_work, bottom_sums.observe(), phase_value, N)
            if phase_value == 3 * N - 1:
                result = previous_work
                busy_state = False
                done_state = True
            else:
                phase = phase_value + 1
                done_state = False
        else:
            done_state = False

        await nexus.cycle()
