from mcp.server.fastmcp import Context
from typing import Dict, Any, Optional
from ._shared import _make_request, mcp, GENEPATTERN_URL, LOCAL_FILES_ENABLED, gp_tool


@gp_tool("destructive")
def rename_file(context: Context, user: str, path: str, name: str) -> Dict[str, Any]:
    """
    Renames a file or directory in the user's upload space.
    This operation is only implemented for files and directories within the uploads directory.

    Args:
        context: The MCP context.
        user: The ID of the user for whom the directory or file will be renamed
        path: The path to the file or directory to rename, relative to the uploads directory (e.g., 'data.txt' or 'samples/data.txt').
        name: The new name for the file or directory.
    """
    params = {"path": f"/users/{user}/{path}", "name": name}
    return _make_request(context, "PUT", "/v1/data/rename", params=params)

# ------------------------------------------------------------------------------

@gp_tool("read")
def get_download_link(context: Context, user: str, path: str) -> Dict[str, Any]:
    """
    Returns a download link to a file in the user's upload directory.

    Args:
        context: The MCP context.
        user: The ID of the user who owns the file.
        path: The path to the file, relative to the uploads directory (e.g., 'data.txt' or 'samples/data.txt').

    Returns:
        A dictionary containing the download URL.
    """
    download_url = f"{GENEPATTERN_URL}/users/{user}/{path}"
    return {"download_url": download_url}

# ------------------------------------------------------------------------------

@gp_tool("write")
def create_directory(context: Context, user: str, path: str) -> Dict[str, Any]:
    """
    Creates a new directory in the user's upload space.
    This operation is not recursive; the parent directory must already exist.

    Args:
        context: The MCP context.
        user: user: The ID of the user for whom the directory will be created
        path: The path for the new directory, relative to the uploads directory (e.g., 'new_folder' or 'new_folder/sub_folder').
    """
    return _make_request(context, "PUT", f"/v1/data/createDirectory//users/{user}/{path}")

# ------------------------------------------------------------------------------

@gp_tool("destructive")
def delete_file_or_directory(context: Context, user: str, path: str) -> Dict[str, Any]:
    """
    Deletes a file or directory.
    Supports deleting from the user's upload space or from job results.

    Args:
        context: The MCP context.
        user: user: The ID of the user for whom the directory or file will be deleted
        path: The path to the file or directory to delete. For user uploads, use paths relative to the uploads directory (e.g., 'data.txt' or 'samples/data.txt'). For job results, use paths like 'jobResults/123/output.txt'.
    """
    return _make_request(context, "DELETE", f"/v1/data/delete//users/{user}/{path}")

# ------------------------------------------------------------------------------

@gp_tool("write")
def copy_file(context: Context, source: str, destination: str) -> Dict[str, Any]:
    """
    Copies a file from a source path to a destination path in the user's upload space.
    The source can be a user-uploaded file or a job result file. The destination must be in the user's upload space.

    Args:
        context: The MCP context.
        source: The path of the file to copy. For user uploads, use paths relative to the uploads directory (e.g., 'data.txt'). For job results, use paths like 'jobResults/123/output.txt'.
        destination: The destination path relative to the uploads directory (e.g., 'copied_file.txt' or 'archive/copied_file.txt').
    """
    params = {"from": source, "to": destination}
    return _make_request(context, "POST", "/v1/data/copy", params=params)

# ------------------------------------------------------------------------------

@gp_tool("destructive")
def move_file(context: Context, source: str, destination: str) -> Dict[str, Any]:
    """
    Moves a file or directory to a new location in the user's upload space.
    The source can be a user-uploaded item or a job result. The destination must be in the user's upload space.
    Cannot move a directory into itself or a child of itself.

    Args:
        context: The MCP context.
        source: The path of the file or directory to move. For user uploads, use paths relative to the uploads directory (e.g., 'old_data.txt'). For job results, use paths like 'jobResults/123/output.txt'.
        destination: The destination path relative to the uploads directory (e.g., 'new_data.txt' or 'archive/new_data.txt').
    """
    params = {"from": source, "to": destination}
    return _make_request(context, "PUT", "/v1/data/move", params=params)

# ------------------------------------------------------------------------------

@gp_tool("read")
def get_user_files(context: Context) -> Dict[str, Any]:
    """
    Retrieves a JSON representation of the file and directory structure in the current user's upload space,
    similar to what is displayed in the 'Files' tab.
    """
    return _make_request(context, "GET", "/v1/data/user/files")

# ------------------------------------------------------------------------------

# REMOVED: Downloading directories from S3 is not currently supported
#
# @mcp.tool()
# def download_item(context: Context, path: str) -> Dict[str, Any]:
#     """
#     Downloads a file or directory. Currently, only directory downloads are implemented,
#     which are returned as a zip archive. Single file downloads should use the DataServlet.
#
#     Args:
#         context: The MCP context.
#         path: The path to the directory to download, relative to the uploads directory (e.g., 'my_folder' or 'samples/my_folder').
#     """
#     params = {"path": path}
#     return _make_request(context, "GET", "/v1/data/download", params=params)

# ------------------------------------------------------------------------------

if LOCAL_FILES_ENABLED:
    @gp_tool("destructive")
    def upload_file(
        context: Context, path: str, file_content: bytes, replace: bool = False
    ) -> Dict[str, Any]:
        """
        Uploads a file to a specified path in the user's upload directory.
        The file content is sent as the raw request body.

        Args:
            context: The MCP context.
            path: The destination path for the file, relative to the user's upload root (e.g., 'new_data.txt' or 'folder/new_data.txt').
            file_content: The raw byte content of the file to upload.
            replace: If True, overwrite the file if it already exists. Defaults to False.
        """
        params = {"replace": replace}
        return _make_request(context, "PUT", f"/v1/data/upload/{path}", params=params, data=file_content)

# ------------------------------------------------------------------------------

if LOCAL_FILES_ENABLED:
    @gp_tool("write")
    def upload_job_input_from_body(
        context: Context, name: str, file_content: bytes
    ) -> Dict[str, Any]:
        """
        Uploads a file to be used as a job input. The file content is sent as the raw request body,
        and the filename is specified as a query parameter. The file is stored in a temporary location.

        Args:
            context: The MCP context.
            name: The name of the file being uploaded.
            file_content: The raw byte content of the file.
        """
        params = {"name": name}
        return _make_request(context, "POST", "/v1/data/upload/job_input", params=params, data=file_content)

# ------------------------------------------------------------------------------

if LOCAL_FILES_ENABLED:
    @gp_tool("write")
    def upload_job_input_from_form(
        context: Context, file_content: bytes, file_name: str
    ) -> Dict[str, Any]:
        """
        Uploads a file from a multipart form to be used as a job input.
        This method creates a new resource and is an alternative to sending raw file data in the request body.

        Args:
            context: The MCP context.
            file_content: The raw byte content of the file.
            file_name: The name to assign to the file in the form data.
        """
        files = {"file": (file_name, file_content)}
        return _make_request(context, "POST", "/v1/data/upload/job_input_form", files=files)

# ------------------------------------------------------------------------------

if LOCAL_FILES_ENABLED:
    @gp_tool("write")
    def upload_job_output(
        context: Context, name: str, jobid: str, file_content: bytes
    ) -> Dict[str, Any]:
        """
        Uploads a file to be associated as an output file for a specific job.
        The user must have write permissions for the target job.

        Args:
            context: The MCP context.
            name: The name to give the output file.
            jobid: The ID of the job to associate the file with.
            file_content: The raw byte content of the file.
        """
        params = {"name": name, "jobid": jobid}
        return _make_request(context, "POST", "/v1/data/upload/job_output", params=params, data=file_content)

# ------------------------------------------------------------------------------

@gp_tool("write")
def create_pipeline(
    context: Context, path: str, name: Optional[str] = None
) -> Dict[str, Any]:
    """
    Creates a provenance pipeline from a given job result file.

    Args:
        context: The MCP context.
        path: The path to the job result file to use for creating the pipeline, typically in the format 'jobResults/123/output.gct'.
        name: The name for the new pipeline. If not provided, a default name (e.g., 'job_123') will be generated.
    """
    params = {}
    if name:
        params["name"] = name
    return _make_request(context, "PUT", f"/v1/data/createPipeline/{path}", params=params)