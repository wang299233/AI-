"""每条 SSE 连接独立订阅任务事件，队列只在当前进程内共享。"""

import asyncio
from typing import Dict, List

live_drafts: Dict[str, str] = {}
_subscribers: Dict[str, List[asyncio.Queue]] = {}


def subscribe(job_id: str) -> asyncio.Queue:
    queue: asyncio.Queue = asyncio.Queue(maxsize=128)
    _subscribers.setdefault(job_id, []).append(queue)
    return queue


def unsubscribe(job_id: str, queue: asyncio.Queue) -> None:
    queues = _subscribers.get(job_id)
    if not queues:
        return
    try:
        queues.remove(queue)
    except ValueError:
        return
    if not queues:
        _subscribers.pop(job_id, None)


async def publish(job_id: str, event: dict) -> None:
    for queue in list(_subscribers.get(job_id, [])):
        if queue.full():
            # 慢消费者用完整快照重新同步，不阻塞其他订阅者。
            drain(queue)
            queue.put_nowait({"type": "resync"})
        else:
            queue.put_nowait(event)


def drain(queue: asyncio.Queue) -> None:
    while not queue.empty():
        queue.get_nowait()
