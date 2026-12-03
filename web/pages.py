"""Distinct document addresses and metadata, sharing the browser application shell."""
from html import escape
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

PAGES = {
    "/": ("home", "片语 Pianyu · 视频内容工作台", "从视频链接和本地音视频提取文稿、保留时间轴，导出文字、字幕与视频。"),
    "/features": ("features", "产品能力 · 片语", "了解片语的文案提取、批量队列、字幕导出与视频下载能力。"),
    "/workflow": ("workflow", "使用流程 · 片语", "从导入、确认、处理到导出，了解片语完整的音视频内容整理流程。"),
    "/help": ("help", "使用帮助 · 片语", "片语的素材支持范围、操作说明、任务恢复与常见问题。"),
    "/privacy": ("privacy", "隐私与数据 · 片语", "了解片语如何保存、隔离和清理你的任务与文件。"),
    "/workspace": ("extract", "文案提取 · 片语", "批量导入视频链接、本地音视频与文件夹，提取简体文稿和时间轴字幕。"),
    "/downloads": ("download", "视频下载 · 片语", "批量保存抖音、B 站和 YouTube 的视频、音频与平台字幕。"),
    "/tasks": ("queue", "任务队列 · 片语", "管理等待与运行任务，修改配置、取消、启动或重试。"),
    "/history": ("history", "任务记录 · 片语", "查看历史任务，打开文稿、时间轴与视频结果，下载导出文件。"),
    "/settings": ("settings", "设置 · 片语", "设置默认模型、格式、处理偏好，管理模型与个人临时空间。"),
}


def document(path: Path, title: str, description: str, page: str):
    html = path.read_text(encoding="utf-8-sig")
    html = html.replace("<title>片语 Pianyu · 视频内容工作台</title>", f"<title>{escape(title)}</title>")
    html = html.replace('content="片语视频内容工作台"', f'content="{escape(description, quote=True)}"')
    mode = "marketing" if page in {"home", "features", "workflow", "help", "privacy", "notfound"} else "console"
    html = html.replace('<body class="marketing">', f'<body class="{mode}" data-page="{escape(page)}">')
    return html


def register_pages(application, static: Path):
    def page(request: Request):
        key, title, description = PAGES[request.url.path]
        return HTMLResponse(document(static / "index.html", title, description, key), headers={"Cache-Control": "no-cache"})

    for path in PAGES:
        application.add_api_route(path, page, methods=["GET", "HEAD"], include_in_schema=False)

    @application.api_route("/results/{job_id:int}", methods=["GET", "HEAD"], include_in_schema=False)
    def result(job_id: int):
        if job_id <= 0:
            raise HTTPException(404, "没有找到这个页面。")
        return HTMLResponse(document(static / "index.html", "任务结果 · 片语", "查看任务文稿、时间轴与视频，下载导出文件。", f"result/{job_id}"), headers={"Cache-Control": "no-store"})

    @application.get("/{missing:path}", include_in_schema=False)
    def missing_page(missing: str):
        if missing.endswith("/") and ("/" + missing.rstrip("/")) in PAGES:
            return RedirectResponse("/" + missing.rstrip("/"), status_code=308)
        if missing.startswith("api/") or "." in missing:
            raise HTTPException(404, "没有找到这个地址。")
        return HTMLResponse(document(static / "index.html", "页面不存在 · 片语", "当前页面不存在，可以返回片语首页或工作台。", "notfound"), status_code=404)
