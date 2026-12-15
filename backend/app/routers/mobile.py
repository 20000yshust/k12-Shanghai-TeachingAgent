# 作者: Niles Yang，商用必究
"""手机传图：手机和电脑在同一个 Wi-Fi 下，手机扫/输网址拍照，照片落到电脑的“收件箱”。

安全边界：
- 应用可以监听局域网地址，但非本机来的请求只放行 /m/<口令> 页面和 /api/mobile/<口令>/upload；
  其余接口（档案、错题、密钥……）一律 403，见 lan_guard。
- 口令是随机的，存在 data/mobile_token，家长可以随时换一个。
- 手机传来的照片只进收件箱（data/mobile_inbox），电脑上的页面点“取一张”才进入原来的上传流程。
"""

from __future__ import annotations

import re
import secrets as pysecrets
import socket
import time
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, HTMLResponse

from app.container import get_container

mobile_router = APIRouter(tags=["mobile"])

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}
MAX_BYTES = 20 * 1024 * 1024
KEEP_SECONDS = 24 * 3600
EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
    "image/heif": "heif",
}
REMOTE_OK = re.compile(r"^/(m/[^/]+/?|api/mobile/[^/]+/upload)$")


def is_local(host: str | None) -> bool:
    return host in LOCAL_HOSTS


def allowed_from_remote(path: str) -> bool:
    """非本机的请求只能碰手机传图的两个地址。"""
    return REMOTE_OK.match(path) is not None and not path.startswith("/api/mobile/inbox")


def _inbox(request: Request) -> Path:
    path = Path(get_container(request).settings.data_dir) / "mobile_inbox"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _token_file(request: Request) -> Path:
    return Path(get_container(request).settings.data_dir) / "mobile_token"


def current_token(request: Request, *, renew: bool = False) -> str:
    file = _token_file(request)
    if not renew and file.is_file():
        token = file.read_text(encoding="utf-8").strip()
        if token:
            return token
    token = pysecrets.token_urlsafe(9)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(token, encoding="utf-8")
    return token


def _check(request: Request, token: str) -> None:
    if not pysecrets.compare_digest(token, current_token(request)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="链接已失效")


def lan_ip() -> str:
    """本机在局域网里的地址。不真的发包，只让系统挑出走哪块网卡。"""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


def _local_only(request: Request) -> None:
    host = request.client.host if request.client else None
    if not is_local(host):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只能在这台电脑上操作")


def _sweep(folder: Path) -> None:
    cutoff = time.time() - KEEP_SECONDS
    for item in folder.iterdir():
        try:
            if item.is_file() and item.stat().st_mtime < cutoff:
                item.unlink()
        except OSError:
            pass


@mobile_router.get("/api/mobile/info")
def info(request: Request) -> dict:
    """给电脑上的页面：手机该打开哪个网址。"""
    _local_only(request)
    port = request.url.port or 80
    token = current_token(request)
    host = lan_ip()
    return {"url": f"http://{host}:{port}/m/{token}", "lan": host != "127.0.0.1"}


@mobile_router.post("/api/mobile/renew")
def renew(request: Request) -> dict:
    """换一个口令：之前给过手机的网址立刻失效。"""
    _local_only(request)
    current_token(request, renew=True)
    return info(request)


@mobile_router.get("/api/mobile/inbox")
def inbox(request: Request) -> list[dict]:
    _local_only(request)
    folder = _inbox(request)
    _sweep(folder)
    rows = sorted(
        (item for item in folder.iterdir() if item.is_file()),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    return [
        {"name": item.name, "url": f"/api/mobile/inbox/{item.name}", "at": item.stat().st_mtime}
        for item in rows
    ]


def _inbox_file(request: Request, name: str) -> Path:
    if "/" in name or "\\" in name or name.startswith("."):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这张照片")
    path = _inbox(request) / name
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这张照片")
    return path


@mobile_router.get("/api/mobile/inbox/{name}")
def inbox_file(name: str, request: Request) -> FileResponse:
    _local_only(request)
    return FileResponse(_inbox_file(request, name))


@mobile_router.delete("/api/mobile/inbox/{name}", status_code=status.HTTP_204_NO_CONTENT)
def inbox_drop(name: str, request: Request) -> None:
    _local_only(request)
    _inbox_file(request, name).unlink(missing_ok=True)


@mobile_router.post("/api/mobile/{token}/upload")
def upload(token: str, request: Request, file: UploadFile = File()) -> dict:
    """手机传一张照片进收件箱。"""
    _check(request, token)
    ext = EXT.get((file.content_type or "").lower())
    if ext is None:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="只收照片")
    chunks, total = [], 0
    while True:
        chunk = file.file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="照片太大，换小一点的"
            )
        chunks.append(chunk)
    name = f"{int(time.time())}-{pysecrets.token_hex(3)}.{ext}"
    (_inbox(request) / name).write_bytes(b"".join(chunks))
    return {"name": name}


PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>手机传图</title>
<style>
body{font-family:-apple-system,"PingFang SC",sans-serif;margin:0;padding:24px;
background:#f5f7fb;color:#1c2333}
h1{font-size:20px;margin:0 0 8px}p{color:#667;line-height:1.5}
label.big{display:block;margin:20px 0;padding:28px 12px;text-align:center;background:#3b6ef5;
color:#fff;border-radius:16px;font-size:18px}
input{display:none}#log{margin-top:16px}.ok{color:#1a8a5a}.bad{color:#d33}
</style></head><body>
<h1>📷 拍照传到电脑</h1>
<p>拍好后会出现在电脑上的“从手机取照片”里。可以连着拍好几张。</p>
<label class="big">拍照或选照片
<input id="f" type="file" accept="image/*" capture="environment" multiple></label>
<div id="log"></div>
<script>
const log=document.getElementById('log');
document.getElementById('f').addEventListener('change',async e=>{
  for(const file of e.target.files){
    const row=document.createElement('p');row.textContent='上传中：'+file.name;log.prepend(row);
    const body=new FormData();body.append('file',file);
    try{
      const path=location.pathname.replace('/m/','/api/mobile/').replace(/\\/$/,'');
      const r=await fetch(path+'/upload',{method:'POST',body});
      if(!r.ok)throw new Error((await r.json()).detail||r.status);
      row.textContent='✓ 已传到电脑：'+file.name;row.className='ok';
    }catch(err){row.textContent='✗ 没传成：'+err.message;row.className='bad'}
  }
  e.target.value='';
});
</script></body></html>"""


@mobile_router.get("/m/{token}", response_class=HTMLResponse)
def page(token: str, request: Request) -> HTMLResponse:
    _check(request, token)
    return HTMLResponse(PAGE, headers={"Cache-Control": "no-store"})


ROUTERS = (mobile_router,)
