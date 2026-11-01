"""Run under ALTERYX's python: open every Velocity-written .yxdb with PyYXDBReader and
compare with the reference dump (manifest.json pairs written file -> reference)."""
import sys, os, json, base64, math
BIN = os.path.dirname(os.path.dirname(os.path.dirname(sys.executable)))  # <Alteryx>/bin
sys.path.insert(0, BIN); os.add_dll_directory(BIN)
import PyYXDBReader as m
man = json.load(open(os.path.join(sys.argv[1], 'manifest.json')))
ok = 0
for e in man:
    t = json.load(open(e['truth']))
    try:
        y = m.AlteryxYXDB(); y.open(e['written'])
        n = y.get_num_records()
        rows = [y.read_record() for _ in range(n)]
        meta = y.get_record_meta(); y.close()
    except Exception as ex:
        print('ALTERYX COULD NOT READ', os.path.basename(t['file']), repr(ex)[:150]); continue
    err = None
    if n != t['n']: err = f'rows {n} vs {t["n"]}'
    else:
        for i, (a, b) in enumerate(zip(rows, t['rows'])):
            for j, (x, y2) in enumerate(zip(a, b)):
                if isinstance(x, (bytes, bytearray)): x = base64.b64encode(x).decode()
                same = (x is None and y2 is None) or (x is not None and y2 is not None and (x == y2 or (isinstance(y2, float) and math.isclose(float(x), y2, rel_tol=1e-6))))
                if not same: err = f'row {i} col {j} ({meta[j]["name"]}): {str(x)[:50]!r} vs {str(y2)[:50]!r}'; break
            if err: break
    if err: print('DIFF', os.path.basename(t['file']), err)
    else: ok += 1
print(f'Alteryx read back {ok}/{len(man)} Velocity-written files identically')
