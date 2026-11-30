"""Let Docker restart the entire service if a required process cannot start."""

import json
import os
import signal
import sys

while True:
    sys.stdout.write("READY\n")
    sys.stdout.flush()
    line = sys.stdin.readline()
    if not line:
        break
    headers = dict(pair.split(":", 1) for pair in line.split())
    payload = sys.stdin.read(int(headers["len"]))
    process = next(
        (part.partition(":")[2] for part in payload.split() if part.startswith("processname:")), None
    )
    print(json.dumps({"event": "container.component_fatal", "process": process}), file=sys.stderr, flush=True)
    sys.stdout.write("RESULT 2\nOK")
    sys.stdout.flush()
    os.kill(os.getppid(), signal.SIGTERM)
