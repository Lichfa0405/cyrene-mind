"""Run from this directory or any working directory after downloading the history folder."""
from pathlib import Path
from hashlib import sha256
import json
here = Path(__file__).resolve().parent
for name, digest in json.loads((here/'SHA256.json').read_text()).items():
    dest = here/name
    if dest.exists():
        if sha256(dest.read_bytes()).hexdigest() != digest:
            raise FileExistsError(dest)
        continue
    data = b''.join(p.read_bytes() for p in sorted(here.glob(name+'.part??')))
    if sha256(data).hexdigest() != digest:
        raise ValueError('Missing or damaged parts: '+name)
    dest.write_bytes(data)
    print(name)
