"""Object storage for document originals, kept separate from the database metadata.

Keys are opaque paths chosen by the application (``<organization>/<document>/original``),
never user-supplied file names. Two drivers: ``LocalStorage`` (a directory) and ``S3Storage``
(any S3-compatible service). ``build_storage(settings)`` picks one.
"""

from __future__ import annotations

import tempfile
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any

from pe_analyst.core.config import Settings


class StorageError(RuntimeError):
    """The storage backend failed (unreachable, permission denied, ...). Worth retrying."""


class ObjectNotFoundError(StorageError):
    """No object under that key."""


def validate_key(key: str) -> str:
    """Reject keys that could escape the storage root: absolute paths, ``..``, backslashes."""

    path = PurePosixPath(key)
    if not key or "\\" in key or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Invalid storage key: {key!r}")
    return key


def document_key(organization_id: str, document_id: str) -> str:
    return f"{organization_id}/{document_id}/original"


class ObjectStorage(ABC):
    @abstractmethod
    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    @abstractmethod
    def get(self, key: str) -> bytes: ...

    @abstractmethod
    def delete(self, key: str) -> None: ...

    @contextmanager
    def local_copy(self, key: str, suffix: str = "") -> Iterator[Path]:
        """A path to the object on local disk for the duration of the block, for libraries
        that need a file (pdfplumber, Tesseract). Removed afterwards."""

        data = self.get(key)
        handle = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)  # noqa: SIM115
        path = Path(handle.name)
        try:
            with handle:
                handle.write(data)
            yield path
        finally:
            path.unlink(missing_ok=True)


class LocalStorage(ObjectStorage):
    """Objects as files under ``root``. For development and single-machine deployments; the
    files are not encrypted by the application."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root / validate_key(key)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError as error:
            raise StorageError(f"Could not write {key}: {error}") from error

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise ObjectNotFoundError(key)
        try:
            return path.read_bytes()
        except OSError as error:
            raise StorageError(f"Could not read {key}: {error}") from error

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    @contextmanager
    def local_copy(self, key: str, suffix: str = "") -> Iterator[Path]:
        path = self._path(key)
        if not path.is_file():
            raise ObjectNotFoundError(key)
        if not suffix or path.name.endswith(suffix):
            yield path  # already on disk under a usable name; no copy needed
            return
        # Keys carry no extension, but some libraries decide the format by it.
        with super().local_copy(key, suffix) as copy:
            yield copy


class S3Storage(ObjectStorage):
    """Objects in an S3-compatible bucket."""

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        if client is None:
            import boto3

            client = boto3.client(
                "s3",
                endpoint_url=settings.storage_s3_endpoint_url,
                region_name=settings.storage_s3_region,
                aws_access_key_id=settings.storage_s3_access_key_id,
                aws_secret_access_key=settings.storage_s3_secret_access_key,
            )
        self.client = client
        self.bucket = settings.storage_s3_bucket
        self.encryption = settings.storage_s3_server_side_encryption

    def ensure_bucket(self) -> None:
        from botocore.exceptions import ClientError

        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError:
            self.client.create_bucket(Bucket=self.bucket)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        extra: dict[str, str] = {}
        if self.encryption:
            extra["ServerSideEncryption"] = self.encryption
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=validate_key(key),
                Body=data,
                ContentType=content_type,
                **extra,
            )
        except Exception as error:  # noqa: BLE001 - normalized for callers
            raise StorageError(f"Could not write {key}: {error}") from error

    def get(self, key: str) -> bytes:
        from botocore.exceptions import ClientError

        try:
            response = self.client.get_object(Bucket=self.bucket, Key=validate_key(key))
            return bytes(response["Body"].read())
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            if code in ("NoSuchKey", "404"):
                raise ObjectNotFoundError(key) from error
            raise StorageError(f"Could not read {key}: {error}") from error
        except Exception as error:  # noqa: BLE001 - normalized for callers
            raise StorageError(f"Could not read {key}: {error}") from error

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=validate_key(key))
        except Exception as error:  # noqa: BLE001 - normalized for callers
            raise StorageError(f"Could not delete {key}: {error}") from error


def build_storage(settings: Settings) -> ObjectStorage:
    if settings.storage_backend == "s3":
        return S3Storage(settings)
    return LocalStorage(settings.upload_dir)


__all__ = [
    "LocalStorage",
    "ObjectNotFoundError",
    "ObjectStorage",
    "S3Storage",
    "StorageError",
    "build_storage",
    "document_key",
    "validate_key",
]
