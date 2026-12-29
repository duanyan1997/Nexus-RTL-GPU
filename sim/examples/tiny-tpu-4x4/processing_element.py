"""A weight-stationary multiply-accumulate cell with one pipeline register."""

import nexus


@nexus.struct
class PEInput:
    load_weight: nexus.Bool
    weight: nexus.S[8]
    activation: nexus.S[8]
    activation_valid: nexus.Bool
    partial_sum: nexus.S[32]
    partial_sum_valid: nexus.Bool


@nexus.struct
class PEPayload:
    activation: nexus.S[8]
    partial_sum: nexus.S[32]
    valid: nexus.Bool


@nexus.struct
class SignedValue[T]:
    value: T


def signed_bits(value, width: int, bit: int):
    # concat returns unsigned bits; construct the widened signed value in its
    # destination field's type until Nexus provides a scalar widening cast.
    if bit == width - 1:
        sign_weight: int = -(1 << bit)
        return sign_weight if value[bit] else 0
    bit_weight: int = 1 << bit
    return (bit_weight if value[bit] else 0) | signed_bits(value, width, bit + 1)


@nexus.module
async def processing_element(
    inputs: nexus.In[nexus.Stream[PEInput]],
    *,
    out: nexus.Out[nexus.Stream[PEPayload]],
) -> None:
    weight: nexus.S[8] = 0
    stage: PEPayload = PEPayload(activation=0, partial_sum=0, valid=False)
    out.drive(nexus.live(stage))

    while True:
        previous_weight = weight
        current = inputs.observe()
        if current.load_weight:
            weight = current.weight

        activation_wide = SignedValue[nexus.S[16]](
            value=signed_bits(current.activation, 8, 0)
        ).value
        weight_wide = SignedValue[nexus.S[16]](
            value=signed_bits(previous_weight, 8, 0)
        ).value
        product = activation_wide * weight_wide
        product_wide = SignedValue[nexus.S[32]](
            value=signed_bits(product, 16, 0)
        ).value
        # Weight loading flushes the pipeline. Share that enable across the
        # activation, accumulator, and valid registers instead of nested muxes.
        cell_valid = (
            ~current.load_weight & current.activation_valid & current.partial_sum_valid
        )

        stage = PEPayload(
            activation=nexus.mux(cell_valid, current.activation, 0),
            partial_sum=nexus.mux(cell_valid, current.partial_sum + product_wide, 0),
            valid=cell_valid,
        )
        # Commit the weight and payload together; neighbors see the old frame
        # until this edge, so each cell advances the wavefront by one cycle.
        await nexus.cycle()
