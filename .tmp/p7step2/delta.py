import re, pathlib
def rollup(p):
    txt = pathlib.Path(p).read_text(encoding="utf-8")
    out = {}
    for line in txt.splitlines():
        m = re.match(r"\| (H\d+) \| [^|]+ \| (\d+)/(\d+) \|", line)
        if m:
            out[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return out
for suite, a, b in [
    ("dev", ".tmp/p7step2/AGENT_H_DEV_after_step2.md", ".tmp/p7step2/AGENT_H_DEV_final.md"),
    ("test", ".tmp/p7step2/AGENT_H_TEST_after_step2.md", ".tmp/p7step2/AGENT_H_TEST_final.md"),
    ("heldout", ".tmp/p7step2/AGENT_H_HELDOUT_after_step2.md", None),
]:
    ra = rollup(a)
    rb = rollup(b) if b else {}
    keys = sorted(set(ra) | set(rb), key=lambda k: int(k[1:]))
    print(f"== {suite}")
    for k in keys:
        print(f"  {k}: before={ra.get(k)} after={rb.get(k)}")
