"""Static cell connections for an N-by-N weight-stationary systolic array."""

import nexus

from processing_element import PEInput, processing_element


@nexus.module
async def systolic_array[N: int](
    activations: nexus.In[nexus.Stream[nexus.Vec[N, nexus.S[8]]]],
    activation_valid: nexus.In[nexus.Stream[nexus.Vec[N, nexus.Bool]]],
    weights: nexus.In[nexus.Stream[nexus.Vec[N, nexus.Vec[N, nexus.S[8]]]]],
    load_weights: nexus.In[nexus.Stream[nexus.Bool]],
    *,
    out: nexus.Out[nexus.Stream[nexus.Vec[N, nexus.S[32]]]],
) -> None:
    cells = nexus.vector(N)
    # Static row-major elaboration connects each PE to its left/upper neighbor.
    # Each column keeps its latest PE output as the next row is elaborated.
    for row in range(N):
        for column in range(N):
            if column == 0:
                activation = activations[row]
                valid = activation_valid[row]
            else:
                left = cells[column - 1]
                activation = left.activation
                valid = left.valid
            if row == 0:
                inputs = PEInput(
                    load_weight=load_weights, weight=weights[row][column],
                    activation=activation, activation_valid=valid,
                    partial_sum=0, partial_sum_valid=True,
                )
            else:
                above = cells[column]
                inputs = PEInput(
                    load_weight=load_weights, weight=weights[row][column],
                    activation=activation, activation_valid=valid,
                    partial_sum=above.partial_sum, partial_sum_valid=above.valid,
                )
            cell = processing_element(inputs=inputs)
            cells[column] = cell.out

    bottom = nexus.vector(N)
    for column in range(N):
        bottom[column] = cells[column].partial_sum
    out.drive(nexus.VecInit(bottom))
