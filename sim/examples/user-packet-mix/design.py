"""A user-file case: varying widths, dynamic shifts, parity and persistent state."""
import nexus

@nexus.module
async def packet_mix(lhs:nexus.In[nexus.Stream[nexus.U[13]]],rhs:nexus.In[nexus.Stream[nexus.U[13]]],
                     shift:nexus.In[nexus.Stream[nexus.U[13]]],*,history:nexus.Out[nexus.Stream[nexus.U[13]]],
                     mixed:nexus.Out[nexus.Stream[nexus.U[13]]],equal:nexus.Out[nexus.Stream[nexus.Bool]],
                     odd:nexus.Out[nexus.Stream[nexus.Bool]])->None:
    previous:nexus.U[13]=0
    history.drive(nexus.live(previous))
    mixed.drive((lhs^rhs)+(nexus.live(previous)>>shift))
    equal.drive(lhs==rhs)
    odd.drive(nexus.parity(lhs^rhs))
    while True:
        previous=lhs.observe()+rhs.observe()
        await nexus.cycle()
