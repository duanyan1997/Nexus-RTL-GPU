import random

TARGET = 128
FRAMES = 130
K = 8

def frames():
    rng = random.Random(20261130)
    for c in range(FRAMES):
        reset = c < 3 or c == 70
        fr = dict(reset=reset)
        for i in range(K):
            en = 0 if reset else rng.randrange(2)
            x = 0 if reset else rng.randrange(1 << 8)
            fr['en%d' % i] = bool(en)
            fr['x%d' % i] = x
        yield fr
