"""Normalize engine facts without confusing downloaded files with playable media."""

from datetime import datetime, timezone

LABELS = {
    "unknown": "状态未知",
    "removed": "引擎中已移除",
    "monitoring": "持续监控",
    "unmonitored": "未监控",
    "on_disk": "已入库",
    "missing": "等待资源",
    "upcoming": "尚未播出",
    "downloading": "下载中",
    "queued": "排队中",
    "paused": "已暂停",
    "importing": "等待或正在入库",
    "attention": "需要处理",
}


def status(state, message="", progress=None):
    return {
        "state": state,
        "label": LABELS[state],
        "message": message,
        "progress": progress,
    }


def queue_status(item):
    tracked = item.get("trackedDownloadState")
    raw = item.get("status")
    progress = None
    size, left = item.get("size"), item.get("sizeleft")
    if isinstance(size, (float, int)) and size > 0 and isinstance(left, (float, int)):
        progress = max(0, min(1, 1 - left / size))
    # Do not expose upstream free-text errors: they may contain paths, URLs and credentials.
    if tracked == "importBlocked":
        return status(
            "attention",
            "导入受阻，请在引擎检查文件识别、目录权限或质量规则。",
            progress,
        )
    if tracked in ("failed", "failedPending") or raw == "failed":
        return status("attention", "下载失败，请在引擎检查下载客户端及来源。", progress)
    if item.get("trackedDownloadStatus") in ("warning", "error") or raw in (
        "warning",
        "downloadClientUnavailable",
    ):
        return status(
            "attention", "引擎报告异常，请检查下载客户端和导入队列。", progress
        )
    if tracked in ("importPending", "importing", "imported") or raw == "completed":
        return status("importing", "下载队列已完成；以引擎文件记录确认入库。", progress)
    if raw == "paused":
        return status("paused", progress=progress)
    if raw in ("queued", "delay"):
        return status("queued", progress=progress)
    if raw == "downloading" or tracked == "downloading":
        return status("downloading", progress=progress)
    return status("unknown", "引擎返回了尚未识别的队列状态。", progress)


def select_queue(items):
    values = [queue_status(x) for x in items]
    rank = {
        "attention": 0,
        "importing": 1,
        "downloading": 2,
        "paused": 3,
        "queued": 4,
        "unknown": 5,
    }
    return min(values, key=lambda x: rank.get(x["state"], 9)) if values else None


def episode_status(episode, queue, queue_error=None, now=None):
    # Existing files remain known even when the queue service is unavailable.
    if episode.get("hasFile"):
        return status("on_disk", "引擎已有文件；播放可用性以媒体库为准。")
    if queue:
        return select_queue(queue)
    if not episode.get("monitored"):
        return status("unmonitored")
    if queue_error:
        return status("unknown", queue_error)
    air = episode.get("airDateUtc")
    if not air:
        return status("unknown", "尚无播出时间，不能确定是否缺集。")
    try:
        aired = datetime.fromisoformat(air.replace("Z", "+00:00"))
        if aired.tzinfo is None:
            raise ValueError("timezone required")
        if aired > (now or datetime.now(timezone.utc)):
            return status("upcoming")
    except (ValueError, TypeError):
        return status("unknown", "播出时间不可识别。")
    return status("missing", "已播出且未入库；是否有符合规则的资源由引擎判断。")
