"""
The folders upload_local_file may send files from: the server's --local-dir options, plus the folders
saved with `genepattern-mcp folders add`, which the server re-reads on every use, so a folder added
while the assistant is running counts at once.

    genepattern-mcp folders list
    genepattern-mcp folders add FOLDER [FOLDER ...]
    genepattern-mcp folders remove FOLDER [FOLDER ...]

Folders are changed only here, in a terminal: no tool adds them, so the assistant can't open
folders for itself.
"""
import argparse
import os
import sys
import tempfile
from typing import List, Optional, Tuple

DEFAULT_FILE = os.path.join("~", ".genepattern", "upload-folders")


def default_file() -> str:
    return os.path.expanduser(DEFAULT_FILE)


def _real(path: str) -> str:
    return os.path.realpath(os.path.expanduser(path.strip()))


def read_saved(path: str) -> List[str]:
    """The folders saved in the file (one per line; blank lines and # comments skipped), as written."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return []
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def allowed(local_dirs, saved_file: Optional[str]) -> Tuple[List[str], List[str]]:
    """(folders, notes): the real paths of the --local-dir folders and the saved ones that exist, in
    order, without repeats; notes say which saved ones were skipped and why."""
    folders: List[str] = []
    notes: List[str] = []
    for d in list(local_dirs) + (read_saved(saved_file) if saved_file else []):
        real = _real(d)
        if not os.path.isdir(real):
            notes.append(f"The upload folder {d} doesn't exist, so it's skipped.")
        elif real == os.path.dirname(real):
            notes.append("The whole disk can't be an upload folder, so / is skipped.")
        elif real not in folders:
            folders.append(real)
    return folders, notes


def _write(path: str, folders: List[str]):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".upload-folders-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("# Folders genepattern-mcp may upload files from (genepattern-mcp folders add/remove)\n")
            f.writelines(d + "\n" for d in folders)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def add(paths: List[str], path: str) -> List[str]:
    """Save folders (as real paths); returns messages. Refuses folders that don't exist and /."""
    saved = read_saved(path)
    have = {_real(d) for d in saved}
    out = []
    for p in paths:
        real = _real(p)
        if not os.path.isdir(real):
            raise SystemExit(f"genepattern-mcp folders: {p} isn't a folder")
        if real == os.path.dirname(real):
            raise SystemExit("genepattern-mcp folders: the whole disk can't be an upload folder")
        if real in have:
            out.append(f"Already allowed: {real}")
            continue
        saved.append(real)
        have.add(real)
        out.append(f"Allowed: {real}")
    _write(path, saved)
    return out


def remove(paths: List[str], path: str) -> List[str]:
    saved = read_saved(path)
    out = []
    for p in paths:
        real = _real(p)
        keep = [d for d in saved if _real(d) != real and d != p.strip()]
        out.append(f"Removed: {real}" if len(keep) < len(saved) else f"Not in the list: {real}")
        saved = keep
    _write(path, saved)
    return out


def main(argv: List[str]) -> int:
    p = argparse.ArgumentParser(prog="genepattern-mcp folders",
                                description="The folders the assistant may upload files from to your GenePattern "
                                            "Files tab. Changes count at once, without restarting the assistant.")
    p.add_argument("action", choices=["list", "add", "remove"])
    p.add_argument("folder", nargs="*")
    p.add_argument("--file", default=None, help=argparse.SUPPRESS)   # tests
    args = p.parse_args(argv)
    path = args.file or default_file()
    if args.action in ("add", "remove") and not args.folder:
        p.error(f"give the folder to {args.action}")
    if args.action == "add":
        lines = add(args.folder, path)
    elif args.action == "remove":
        lines = remove(args.folder, path)
    else:
        folders, notes = allowed([], path)
        lines = folders + notes if folders or notes else [
            "No folders saved. Add one with: genepattern-mcp folders add FOLDER"]
        lines.append("(--local-dir folders given to `genepattern-mcp serve` count too.)")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
