K = 8
M = 1 << 8

def model(frames, target):
    acc = [0] * K
    pre, post = [], []
    for fr in frames:
        pre.append({'out%d' % i: acc[i] for i in range(K)})
        if fr['reset']:
            new = [0] * K
        else:
            new = list(acc)
            for i in range(K):
                if fr['en%d' % i]:
                    new[i] = (acc[i] + int(fr['x%d' % i])) % M
        post.append({'out%d' % i: new[i] for i in range(K)})
        acc = new
    return pre[:target], post[:target]

# deliberately-coupled model for a negative control (adds neighbour x)
def model_coupled(frames, target):
    acc = [0] * K
    post = []
    for fr in frames:
        if fr['reset']:
            new = [0] * K
        else:
            new = list(acc)
            for i in range(K):
                if fr['en%d' % i]:
                    leak = int(fr['x%d' % ((i + 1) % K)]) if fr['en%d' % ((i + 1) % K)] else 0
                    new[i] = (acc[i] + int(fr['x%d' % i]) + leak) % M
        post.append({'out%d' % i: new[i] for i in range(K)})
        acc = new
    _, clean = model(frames, target)
    return post[:target], clean
