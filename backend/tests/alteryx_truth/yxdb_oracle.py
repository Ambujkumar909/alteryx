"""Dump every sample .yxdb with Alteryx's OWN reader (PyYXDBReader) -> JSON reference."""
import sys, os, glob, json, base64
BIN = os.path.dirname(os.path.dirname(os.path.dirname(sys.executable)))  # <Alteryx>/bin
sys.path.insert(0, BIN); os.add_dll_directory(BIN)
import PyYXDBReader as m
out_dir = sys.argv[1]
files = glob.glob(os.path.join(os.path.dirname(BIN), 'Samples', '**', '*.yxdb'), recursive=True) + \
        glob.glob(BIN + r'\RuntimeData\**\*.yxdb', recursive=True)
for k, f in enumerate(sorted(set(files))):
    try:
        y = m.AlteryxYXDB(); y.open(f)
        meta = [{'name': d['name'], 'type': str(d['type']).split('.')[-1], 'size': d['size'], 'scale': d['scale']} for d in y.get_record_meta()]
        n = y.get_num_records()
        rows = []
        for _ in range(n):
            r = y.read_record()
            rows.append([base64.b64encode(v).decode() if isinstance(v, (bytes, bytearray)) else v for v in r])
        y.close()
        json.dump({'file': f, 'meta': meta, 'n': n, 'rows': rows}, open(os.path.join(out_dir, f'{k:03d}.json'), 'w'), default=str)
    except Exception as e:
        print('FAIL', f, repr(e)[:200])
print('dumped', len(set(files)))
