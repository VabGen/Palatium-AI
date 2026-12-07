import re, pathlib
def rows(p):
    txt = pathlib.Path(p).read_text(encoding="utf-8")
    out = {}
    for line in txt.splitlines():
        m = re.match(r"\| (N\w+) \| (\d+)/(\d+) \([^)]*\) \|", line)
        if m:
            out[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return out
b = rows(str(pathlib.Path.home()) + r"\AppData\Local\Temp\palatium_baseline\n_final.md")
a = rows(".tmp/p7step2/AGENT_N_final.md")
print("case  before  after")
for k in sorted(set(b) | set(a)):
    print(f"{k:5s} {b.get(k)}  ->  {a.get(k)}")
