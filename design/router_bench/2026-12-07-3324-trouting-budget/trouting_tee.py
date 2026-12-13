"""Run the real trouting.py, tee'ing its output with timestamps to $TROUTING_TEE_DIR."""
import os, subprocess, sys, time
REAL = os.path.expanduser("~/.local/opt/trouting/src/trouting.py")
os.environ["PYTHONUNBUFFERED"] = "1"
d = os.environ.get("TROUTING_TEE_DIR", "/tmp")
os.makedirs(d, exist_ok=True)
path = os.path.join(d, "trouting_%d.log" % int(time.time()))
t0 = time.time()
with open(path, "w") as fh:
    fh.write("argv: %r\n" % (sys.argv[1:],)); fh.flush()
    p = subprocess.Popen([os.path.expanduser("~/.local/opt/trouting/bin/trouting-python"), REAL, *sys.argv[1:]], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    for line in p.stdout:
        sys.stdout.write(line); sys.stdout.flush()
        fh.write("%7.1f %s" % (time.time() - t0, line)); fh.flush()
    rc = p.wait()
    fh.write("%7.1f EXIT %d\n" % (time.time() - t0, rc))
sys.exit(rc)
