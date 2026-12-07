import re, pathlib
def rollup(p):
    txt = pathlib.Path(p).read_text(encoding="utf-8")
    out = {}
    for line in txt.splitlines():
        m = re.match(r"\| (H\d+) \| [^|]+ \| (\d+)/(\d+) \|", line)
        if m:
            out[m.group(1)] = int(m.group(2))
    return out
for suite, a, b in [
    ("dev", ".tmp/p7step2/AGENT_H_DEV_after_step2.md", ".tmp/p7step2/AGENT_H_DEV_final.md"),
    ("test", ".tmp/p7step2/AGENT_H_TEST_after_step2.md", ".tmp/p7step2/AGENT_H_TEST_final.md"),
    ("heldout", ".tmp/p7step2/AGENT_H_HELDOUT_after_step2.md", ".tmp/p7step2/AGENT_H_HELDOUT_final.md"),
]:
    ra, rb = rollup(a), rollup(b)
    changed = [(k, ra.get(k), rb.get(k)) for k in sorted(set(ra)|set(rb), key=lambda k:int(k[1:])) if ra.get(k)!=rb.get(k)]
    print(f"{suite}: green {sum(ra.values())}/100 -> {sum(rb.values())}/100; changed={changed}")
