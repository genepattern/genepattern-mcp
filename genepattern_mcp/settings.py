"""
The server's settings, parsed once at startup (from the command line and environment, in cli.py) and
passed to create_server(). Nothing reads environment variables after this.
"""
import getpass
import os
import shlex
import ssl
from typing import Literal, Optional, Tuple
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from .folders import default_file
from .keychain import default_keychain_name

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    genepattern_url: str = Field(description="GenePattern server URL including /gp, without a trailing slash")
    token: Optional[SecretStr] = Field(None, description="a fixed token (GENEPATTERN_KEY); else the keychain is used")
    keychain_name: Optional[str] = Field(None, description="keychain entry; default from the server URL")
    keychain_account: str = Field(default_factory=getpass.getuser)
    ca_bundle: Optional[str] = Field(None, description="CA certificate file for a server with an internal CA")
    read_only: bool = False
    local_dirs: Tuple[str, ...] = Field((), description="folders on this computer whose files upload_local_file "
                                                        "may send to the Files tab (--local-dir)")
    folders_file: Optional[str] = Field(default_factory=default_file,
                                        description="more such folders, saved by `genepattern-mcp folders add` and "
                                                    "re-read on every use; None: only --local-dir")
    log_level: LogLevel = "WARNING"
    connect_timeout: float = 10.0
    read_timeout: float = 60.0

    @field_validator("genepattern_url")
    @classmethod
    def _check_url(cls, v):
        v = v.strip().rstrip("/")
        u = urlparse(v)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("the GenePattern URL must start with https:// (or http://) and include /gp, "
                             "e.g. https://gp.example.org/gp")
        return v

    @field_validator("ca_bundle")
    @classmethod
    def _check_ca_bundle(cls, v):
        if v is not None:
            v = os.path.expanduser(v)
            if not os.path.isfile(v):
                raise ValueError(f"the CA certificate file {v} doesn't exist")
        return v

    @field_validator("local_dirs")
    @classmethod
    def _check_local_dirs(cls, v):
        dirs = []
        for d in v:
            real = os.path.realpath(os.path.expanduser(d.strip()))
            if not os.path.isdir(real):
                raise ValueError(f"the --local-dir folder {d} doesn't exist")
            if real == os.path.dirname(real):
                raise ValueError("--local-dir can't be the whole disk; give the folders you keep data in")
            if real not in dirs:
                dirs.append(real)
        return tuple(dirs)

    def upload_folders(self):
        """(folders, notes): the folders upload_local_file may send from now, --local-dir ones first."""
        from .folders import allowed
        return allowed(self.local_dirs, self.folders_file)

    @property
    def keychain_entry(self) -> str:
        return self.keychain_name or default_keychain_name(self.genepattern_url)

    @property
    def rest_url(self) -> str:
        return self.genepattern_url + "/rest"

    def ssl_verify(self):
        """What to verify the server's certificate against: the CA file if given, else the defaults."""
        if self.ca_bundle:
            return ssl.create_default_context(cafile=self.ca_bundle)
        return True

    def login_command(self) -> str:
        """The command that gets a new token into the keychain entry this server reads, quoted for a shell."""
        args = ["genepattern-mcp", "login", "--genepattern", self.genepattern_url,
                "--keychain-name", self.keychain_entry]
        if self.keychain_account != getpass.getuser():   # login's default account is the same login name
            args += ["--account", self.keychain_account]
        if self.ca_bundle:
            args += ["--ca-bundle", self.ca_bundle]
        return shlex.join(args)
