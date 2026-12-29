#!/usr/bin/env python3
"""Remove duplicate Certificate objects that point at the role's certificate files.

Argument: a JSON object {"certs_dir": ..., "sans": [[name, ...], ...]} with the names of every
certificate the plan is about to upsert. The plan matches a Certificate on its names, which only
works while there is at most one per set of names. Of several, one is kept (the server's default
certificate if it is among them) and the others are deleted. Objects whose certificate is not a file in certs_dir (ACME, uploaded by hand) are left
alone. Prints one line per set it cleaned up, nothing otherwise.
Environment: STALWART_CLI, STALWART_URL, STALWART_USER, STALWART_PASSWORD.
"""
import collections
import json
import os
import subprocess
import sys


def cli(*args):
    command = [os.environ.get("STALWART_CLI", "stalwart-cli"), *args, "--no-color"]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        sys.exit(f"stalwart-cli {' '.join(args)} failed: {result.stderr or result.stdout}")
    return result.stdout


def rows(*args):
    return [json.loads(line) for line in cli(*args, "--json").splitlines() if line.startswith("{")]


def main():
    wanted = json.loads(sys.argv[1])
    managed = {frozenset(names) for names in wanted["sans"]}
    certs_dir = wanted["certs_dir"].rstrip("/") + "/"

    groups = collections.defaultdict(list)
    for cert in rows("query", "Certificate", "--fields", "subjectAlternativeNames"):
        names = frozenset(cert.get("subjectAlternativeNames") or {})
        if names in managed:
            groups[names].append(cert["id"])
    groups = {names: ids for names, ids in groups.items() if len(ids) > 1}
    if not groups:
        return

    # Only SystemSettings can point at a Certificate object (Stalwart picks them by name otherwise).
    default = rows("get", "SystemSettings")[0].get("defaultCertificateId")

    for names, ids in sorted(groups.items(), key=lambda g: sorted(g[0])):
        ours = [i for i in ids
                if (rows("get", "Certificate", i)[0].get("certificate") or {}).get("filePath", "").startswith(certs_dir)]
        drop = [i for i in ours if i != (default if default in ours else ours[0])]
        if drop:
            cli("delete", "Certificate", "--ids", ",".join(drop))
            print(f"{', '.join(sorted(names))}: removed {len(drop)} duplicate certificate object(s)")


if __name__ == "__main__":
    main()
