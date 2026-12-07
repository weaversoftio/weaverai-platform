#!/usr/bin/env python3
"""
Merge multiple docker-archive (docker save) tar files into one.
Usage: merge-docker-archives.py in1.tar in2.tar ... out.tar
"""
import io, json, os, shutil, sys, tarfile, tempfile

def merge(inputs, output):
    temp_dirs = []
    all_entries = []

    for path in inputs:
        d = tempfile.mkdtemp()
        temp_dirs.append(d)
        with tarfile.open(path, "r") as tf:
            tf.extractall(d)
        with open(os.path.join(d, "manifest.json")) as f:
            all_entries.extend(json.load(f))

    manifest_bytes = json.dumps(all_entries, separators=(",", ":")).encode()

    with tarfile.open(output, "w") as out:
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest_bytes)
        out.addfile(info, io.BytesIO(manifest_bytes))

        seen = set()
        for d in temp_dirs:
            for root, _, files in os.walk(d):
                for fname in files:
                    if fname == "manifest.json":
                        continue
                    full = os.path.join(root, fname)
                    arc = os.path.relpath(full, d)
                    if arc not in seen:
                        seen.add(arc)
                        out.add(full, arcname=arc)

    for d in temp_dirs:
        shutil.rmtree(d)

if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("usage: merge-docker-archives.py in1.tar ... out.tar")
    *ins, out = sys.argv[1:]
    merge(ins, out)
