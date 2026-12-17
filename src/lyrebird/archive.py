"""Deterministic skill/bundle archives (tar.gz and zip)."""

from __future__ import annotations

import gzip
import io
import tarfile
import zipfile

ARCHIVE_FORMATS = {"tar.gz": "application/gzip", "zip": "application/zip"}
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
FILE_MODE = 0o644


def build_tar_gz(files: dict[str, bytes]) -> bytes:
    """Deterministic tar.gz: sorted paths, fixed mtime/uid/gid/mode, no gzip name."""
    buffer = io.BytesIO()
    with (
        gzip.GzipFile(filename="", mode="wb", fileobj=buffer, mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar,
    ):
        for path in sorted(files):
            content = files[path]
            info = tarfile.TarInfo(name=path)
            info.size = len(content)
            info.mtime = 0
            info.mode = FILE_MODE
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def build_zip(files: dict[str, bytes]) -> bytes:
    """Deterministic zip: sorted paths, fixed timestamp and unix file mode."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(files):
            info = zipfile.ZipInfo(filename=path, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (0o100000 | FILE_MODE) << 16
            archive.writestr(info, files[path])
    return buffer.getvalue()


def build_archive(files: dict[str, bytes], fmt: str) -> tuple[bytes, str]:
    if fmt == "tar.gz":
        return build_tar_gz(files), ARCHIVE_FORMATS[fmt]
    if fmt == "zip":
        return build_zip(files), ARCHIVE_FORMATS[fmt]
    raise ValueError(f"unsupported archive format: {fmt!r}")
