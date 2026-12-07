import re

text = open("p4_unit.log", encoding="utf-8", errors="replace").read()
blocks = re.split(r"\n_{4,} (.+?) _{4,}\n", text)
pairs = list(zip(blocks[1::2], blocks[2::2]))
for name, body in pairs:
    if not name.endswith("]") and "[" in name:
        pass
    lines = [l for l in body.splitlines() if l.startswith("E   ") or l.startswith("tests\\") or l.startswith("tests/")]
    keep = []
    for l in lines:
        if l.startswith("E   ") or ((": in " in l) and not l.startswith("E")):
            keep.append(l.strip())
        if len(keep) >= 6:
            break
    print("##", name)
    for l in keep:
        print("  ", l)
