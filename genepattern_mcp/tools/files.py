"""
upload_local_file: send a file from the user's computer to their GenePattern Files tab, only from the
folders the user allowed (--local-dir, or `genepattern-mcp folders add`, re-read on every call). The
bytes go from disk to GenePattern; they never pass through the conversation.
"""
import asyncio
import os
from typing import List, Optional

from pydantic import BaseModel, Field

from ..client import GenePatternClient, GenePatternError

CHUNK = 1 << 20   # bytes read from disk at a time


class UploadResult(BaseModel):
    name: str = Field(description="the file's path in the Files tab: give this to run_module as the file input")
    url: str = Field(description="the file's address on the GenePattern server")
    size: int = Field(description="bytes uploaded")
    local_path: str = Field(description="the file that was uploaded, on this computer")


ADD_FOLDER = ("The user can allow the file's folder by running `genepattern-mcp folders add FOLDER` in a terminal "
              "(it counts at once), or upload the file in the GenePattern web UI.")


def local_file(folders: List[str], path: str) -> str:
    """The real path of a file the user may upload: inside one of the folders (after following
    symlinks), not hidden and not inside a hidden folder (such as .ssh), and a regular file.
    A relative path is taken from the first folder."""
    given = os.path.expanduser(path.strip())
    if not given:
        raise GenePatternError("Give the path of the file on this computer.")
    if not folders:
        raise GenePatternError("No folders on this computer are open for uploads. " + ADD_FOLDER)
    if not os.path.isabs(given):
        given = os.path.join(folders[0], given)
    real = os.path.realpath(given)
    root = next((d for d in folders if real.startswith(d + os.sep)), None)
    if root is None:
        raise GenePatternError(f"{path} isn't in a folder open for uploads ({', '.join(folders)}). " + ADD_FOLDER)
    if any(part.startswith(".") for part in os.path.relpath(real, root).split(os.sep)):
        raise GenePatternError(f"{path} is hidden, or in a hidden folder; hidden files aren't uploaded.")
    if not os.path.exists(real):
        raise GenePatternError(f"There's no file {path} on this computer.")
    if not os.path.isfile(real):
        raise GenePatternError(f"{path} isn't a file (folders can't be uploaded; upload the files in it one by one).")
    return real


def files_tab_path(dest: Optional[str], filename: str) -> str:
    """A clean path in the Files tab: dest (a file name, or a folder ending in /), else the file's name."""
    d = (dest or "").strip().replace("\\", "/")
    if not d or d.endswith("/"):
        d += filename
    parts = [p for p in d.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        raise GenePatternError(f"{dest!r} isn't a usable Files tab path; give a name such as data/{filename}.")
    if any(ord(c) < 32 for c in d):
        raise GenePatternError("A Files tab path can't contain control characters.")
    return "/".join(parts)


class _FileBody:
    """The file's bytes, read in chunks off the event loop; can be read again (a retry after a 401)."""

    def __init__(self, path: str, size: int):
        self.path, self.size = path, size

    async def __aiter__(self):
        with open(self.path, "rb") as f:
            left = self.size
            while left > 0:
                chunk = await asyncio.to_thread(f.read, min(CHUNK, left))
                if not chunk:
                    raise GenePatternError(f"{self.path} got shorter while it was being uploaded; try again.")
                left -= len(chunk)
                yield chunk


def register(registry, gp: GenePatternClient):
    settings = gp.settings

    async def upload_local_file(path: str, dest: Optional[str] = None) -> UploadResult:
        """Upload a file from this computer to the user's GenePattern Files tab, to use as a job input.
        path: the file on this computer, e.g. ~/Desktop/data.gct; only files inside the folders the user
        allowed (whoami lists them as local_folders) can be sent, and hidden files never are. The user
        allows more folders with `genepattern-mcp folders add FOLDER` in a terminal.
        dest: where to put it in the Files tab: a file name, or a folder ending in / (default: the file's
        own name, at the top). Never replaces a file already there. Returns the Files tab name to give
        run_module. Ask the user before uploading a file they didn't name."""
        real = local_file(settings.upload_folders()[0], path)
        name = files_tab_path(dest, os.path.basename(real))
        user = await gp.current_user_cached()
        url = gp.user_file_url(user, name)
        if await gp.file_exists(url):
            raise GenePatternError(
                f"Your Files tab already has {name}. Use that file, or upload this one under another name with dest.")
        size = os.path.getsize(real)
        await gp.upload_user_file(name, _FileBody(real, size), size)
        return UploadResult(name=name, url=url, size=size, local_path=real)

    registry.add("write", upload_local_file)
