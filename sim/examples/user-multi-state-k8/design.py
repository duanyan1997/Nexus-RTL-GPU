import nexus


@nexus.module
async def multi_state_k8(
    en0: nexus.In[nexus.Stream[nexus.Bool]],
    x0: nexus.In[nexus.Stream[nexus.U[8]]],
    en1: nexus.In[nexus.Stream[nexus.Bool]],
    x1: nexus.In[nexus.Stream[nexus.U[8]]],
    en2: nexus.In[nexus.Stream[nexus.Bool]],
    x2: nexus.In[nexus.Stream[nexus.U[8]]],
    en3: nexus.In[nexus.Stream[nexus.Bool]],
    x3: nexus.In[nexus.Stream[nexus.U[8]]],
    en4: nexus.In[nexus.Stream[nexus.Bool]],
    x4: nexus.In[nexus.Stream[nexus.U[8]]],
    en5: nexus.In[nexus.Stream[nexus.Bool]],
    x5: nexus.In[nexus.Stream[nexus.U[8]]],
    en6: nexus.In[nexus.Stream[nexus.Bool]],
    x6: nexus.In[nexus.Stream[nexus.U[8]]],
    en7: nexus.In[nexus.Stream[nexus.Bool]],
    x7: nexus.In[nexus.Stream[nexus.U[8]]],
    *,
    out0: nexus.Out[nexus.Stream[nexus.U[8]]],
    out1: nexus.Out[nexus.Stream[nexus.U[8]]],
    out2: nexus.Out[nexus.Stream[nexus.U[8]]],
    out3: nexus.Out[nexus.Stream[nexus.U[8]]],
    out4: nexus.Out[nexus.Stream[nexus.U[8]]],
    out5: nexus.Out[nexus.Stream[nexus.U[8]]],
    out6: nexus.Out[nexus.Stream[nexus.U[8]]],
    out7: nexus.Out[nexus.Stream[nexus.U[8]]],
) -> None:
    acc0: nexus.U[8] = 0
    acc1: nexus.U[8] = 0
    acc2: nexus.U[8] = 0
    acc3: nexus.U[8] = 0
    acc4: nexus.U[8] = 0
    acc5: nexus.U[8] = 0
    acc6: nexus.U[8] = 0
    acc7: nexus.U[8] = 0
    out0.drive(nexus.live(acc0))
    out1.drive(nexus.live(acc1))
    out2.drive(nexus.live(acc2))
    out3.drive(nexus.live(acc3))
    out4.drive(nexus.live(acc4))
    out5.drive(nexus.live(acc5))
    out6.drive(nexus.live(acc6))
    out7.drive(nexus.live(acc7))
    while True:
        if en0.observe():
            acc0 = (acc0 + x0.observe()) & 0xFF
        if en1.observe():
            acc1 = (acc1 + x1.observe()) & 0xFF
        if en2.observe():
            acc2 = (acc2 + x2.observe()) & 0xFF
        if en3.observe():
            acc3 = (acc3 + x3.observe()) & 0xFF
        if en4.observe():
            acc4 = (acc4 + x4.observe()) & 0xFF
        if en5.observe():
            acc5 = (acc5 + x5.observe()) & 0xFF
        if en6.observe():
            acc6 = (acc6 + x6.observe()) & 0xFF
        if en7.observe():
            acc7 = (acc7 + x7.observe()) & 0xFF
        await nexus.cycle()
