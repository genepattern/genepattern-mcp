"""whoami: who the server acts as, and that server's limits."""
import asyncio
from typing import List, Optional

from pydantic import BaseModel, Field

from ..client import GenePatternClient, GenePatternError


class WhoAmI(BaseModel):
    user: str = Field(description="GenePattern user ID the tools act as")
    admin: Optional[bool] = Field(None, description="whether that account is a GenePattern admin")
    server: str = Field(description="GenePattern server URL")
    genepattern_version: Optional[str] = None
    running_jobs: Optional[int] = Field(None, description="this user's jobs now queued or running")
    max_simultaneous_jobs: Optional[int] = Field(None, description="how many of this user's jobs may run at once")
    disk_used: Optional[str] = Field(None, description="disk space used by this user's files and jobs")
    disk_quota: Optional[str] = Field(None, description="this user's disk quota, if there is one")
    above_quota: Optional[bool] = None
    system_message: Optional[str] = Field(None, description="the server's current notice to users, if any")
    local_folders: List[str] = Field(default_factory=list,
                                     description="folders on this computer whose files upload_local_file can send "
                                                 "to the Files tab; the user adds more with `genepattern-mcp folders "
                                                 "add FOLDER`")
    notes: List[str] = Field(default_factory=list, description="anything that couldn't be read")


def register(registry, gp: GenePatternClient):

    async def whoami() -> WhoAmI:
        """Who the GenePattern tools act as (user ID, admin or not), the server and its version, this
        user's running jobs and job limit, disk use and quota, the server's current notice to users, and the
        folders on this computer files can be uploaded from. Call this first."""
        user = await gp.current_user()  # fails with a clear message if not signed in
        admin, version, disk, message = await asyncio.gather(
            gp.is_admin(), gp.version(), gp.disk_info(), gp.system_message(), return_exceptions=True)
        result = WhoAmI(user=user, server=gp.settings.genepattern_url)
        if not gp.settings.read_only:
            result.local_folders, folder_notes = gp.settings.upload_folders()
            result.notes.extend(folder_notes)
        for name, value in (("admin", admin), ("version", version), ("disk", disk), ("system message", message)):
            if isinstance(value, GenePatternError):
                result.notes.append(f"Couldn't read the {name}: {value}")
            elif isinstance(value, BaseException):
                raise value
        if not isinstance(admin, BaseException):
            result.admin = admin
        if not isinstance(version, BaseException):
            result.genepattern_version = version
        if not isinstance(message, BaseException):
            result.system_message = message
        if not isinstance(disk, BaseException):
            result.running_jobs = disk.get("numProcessingJobs")
            result.max_simultaneous_jobs = disk.get("maxSimultaneousJobs")
            result.disk_used = (disk.get("diskUsageTotal") or {}).get("displayValue")
            result.disk_quota = (disk.get("diskQuota") or {}).get("displayValue")
            result.above_quota = disk.get("aboveQuota")
        return result

    registry.add("read", whoami)
