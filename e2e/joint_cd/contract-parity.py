#!/usr/bin/env python3
"""Check exactly the frozen contract tree in the three source and docs copies."""
import argparse
from pathlib import Path
import subprocess

from prerequisites import HERE, ROOT, require


def inventory(directory):
    require(directory.is_dir(), "Missing contract: " + str(directory))
    files = {}
    for path in directory.rglob("*"):
        require(not path.is_symlink(), "Contract path is a symlink: " + str(path))
        if path.is_file():
            files[path.relative_to(directory).as_posix()] = path.read_bytes()
    return files


def parity(docs_root):
    source = HERE / "contracts"
    expected = inventory(source)
    require(len(expected) == 66, "Wrong number of frozen contract files.")
    for directory in (
        ROOT / "e2e/parallel_c/contracts",
        ROOT / "e2e/parallel_d/contracts",
        docs_root / "docs/implementation/joint-cd/contracts",
        docs_root / "docs/implementation/parallel-c/contracts",
        docs_root / "docs/implementation/parallel-d/contracts",
    ):
        require(inventory(directory) == expected, "Frozen contract bytes differ at " + str(directory))
    subprocess.run(["python3", str(source / "verify_contract.py"), "--contract", str(source)], check=True)
    print("All 66 contract files match in the three source copies and the three documentation copies.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs-root", type=Path, required=True)
    parity(parser.parse_args().docs_root)
