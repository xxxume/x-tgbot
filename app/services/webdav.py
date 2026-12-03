"""轻量 WebDAV 客户端（基于 httpx，支持 Basic Auth）。

仅实现备份所需的最小能力：创建目录（MKCOL）+ 上传文件（PUT）+ 删除（测试用）。
不依赖第三方 WebDAV SDK，兼容坚果云、Nextcloud、群晖等标准 WebDAV 服务。
"""
from __future__ import annotations

import mimetypes
from pathlib import Path
from urllib.parse import quote

import httpx

from .telegram import get_client


class WebDAVError(Exception):
    """WebDAV 操作失败。"""


def _split_path(path: str) -> list[str]:
    return [part for part in path.strip("/").split("/") if part]


def _build_url(base: str, parts: list[str]) -> str:
    return base.rstrip("/") + "/" + "/".join(quote(part, safe="") for part in parts)


def _auth(username: str, password: str) -> httpx.BasicAuth | None:
    if not username and not password:
        return None
    return httpx.BasicAuth(username, password)


async def ensure_remote_dirs(
    base_url: str, root_dir: str, dirs: list[str], auth: httpx.BasicAuth | None
) -> None:
    """逐级创建远端目录，已存在（405/409）视为成功。"""
    parts = _split_path(root_dir)

    async def walk(extra: list[str]) -> None:
        current: list[str] = []
        for part in parts + extra:
            current.append(part)
            url = _build_url(base_url, current)
            try:
                resp = await get_client().request("MKCOL", url, auth=auth, timeout=30)
            except httpx.HTTPError as exc:
                raise WebDAVError(f"创建目录失败: {exc}") from exc
            if resp.status_code not in (200, 201, 204, 301, 302, 405, 409):
                raise WebDAVError(
                    f"创建目录失败（HTTP {resp.status_code}）: {url}"
                )

    await walk(dirs)


async def upload_file(
    config: dict,
    local_path: Path,
    remote_relative: str,
) -> str:
    """上传文件到 WebDAV。

    :param config: 包含 url / username / password / remote_dir
    :param local_path: 本地文件路径
    :param remote_relative: 相对于“远端目录”的路径，如 1/2026-12-03/msg_8_a.jpg
    :return: 远端完整路径（便于记录日志）
    """
    base_url = (config.get("url") or "").strip()
    if not base_url:
        raise WebDAVError("WebDAV 地址未配置")

    root_dir = (config.get("remote_dir") or "").strip()
    relative_parts = _split_path(remote_relative)
    if not relative_parts:
        raise WebDAVError("远端文件路径为空")

    auth = _auth(
        (config.get("username") or "").strip(),
        config.get("password") or "",
    )

    # 先创建目录（不含文件名）
    await ensure_remote_dirs(base_url, root_dir, relative_parts[:-1], auth)

    remote_url = _build_url(base_url, _split_path(root_dir) + relative_parts)
    mime_type = mimetypes.guess_type(local_path.name)[0] or "application/octet-stream"

    try:
        # 先读取字节再上传：异步 httpx 不支持同步文件对象，且单文件最大 20MB 可接受
        content = local_path.read_bytes()
        resp = await get_client().put(
            remote_url,
            content=content,
            auth=auth,
            headers={"Content-Type": mime_type},
            timeout=180,
        )
    except (httpx.HTTPError, OSError) as exc:
        raise WebDAVError(f"上传请求失败: {exc}") from exc

    if resp.status_code not in (200, 201, 204):
        raise WebDAVError(f"上传失败（HTTP {resp.status_code}）: {remote_url}")
    return remote_url


async def test_connection(config: dict) -> str:
    """测试连接：上传一个小文件后删除（部分服务不支持 DELETE，删除失败不报错）。"""
    base_url = (config.get("url") or "").strip()
    if not base_url:
        raise WebDAVError("请先填写 WebDAV 地址")

    auth = _auth(
        (config.get("username") or "").strip(),
        config.get("password") or "",
    )
    root_dir = (config.get("remote_dir") or "").strip()
    test_name = "xtg-connection-test.txt"

    await ensure_remote_dirs(base_url, root_dir, [], auth)
    remote_url = _build_url(base_url, _split_path(root_dir) + [test_name])

    try:
        resp = await get_client().put(
            remote_url,
            content=b"X-TG Bot WebDAV connection test\n",
            auth=auth,
            headers={"Content-Type": "text/plain; charset=utf-8"},
            timeout=60,
        )
    except httpx.HTTPError as exc:
        raise WebDAVError(f"连接失败: {exc}") from exc

    if resp.status_code not in (200, 201, 204):
        raise WebDAVError(f"测试文件上传失败（HTTP {resp.status_code}）")

    try:
        await get_client().delete(remote_url, auth=auth, timeout=30)
    except httpx.HTTPError:
        pass
    return "WebDAV 连接正常，测试文件已上传"
