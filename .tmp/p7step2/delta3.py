import re, pathlib
def rollup(p):
    txt = pathlib.Path(p).read_text(encoding="utf-8")
    out = {}
    for line in txt.splitlines():
        m = re.match(r"\| (H\d+) \| [^|]+ \| (\d+)/(\d+) \|", line)
        if m:
            out[m.group(1)] = int(m.group(2))
    return out
sets = {
 "dev": ("docs/AGENT_H_BASELINE.md", ".tmp/p7step2/AGENT_H_DEV_final.md"),
 "test": ("docs/AGENT_H_TEST_BASELINE.md", ".tmp/p7step2/AGENT_H_TEST_final.md"),
 "heldout": ("docs/AGENT_H_HELDOUT_BASELINE.md", ".tmp/p7step2/AGENT_H_HELDOUT_final.md"),
}
for name,(before,after) in sets.items():
    rb, ra = rollup(before), rollup(after)
    print(f"== {name}: pre-P7 {sum(rb.values())}/100 -> now {sum(ra.values())}/100")
    for k in sorted(rb, key=lambda k:int(k[1:])):
        if rb[k] != ra.get(k, -1):
            print(f"   {k}: {rb[k]}/5 -> {ra.get(k)}/5")
