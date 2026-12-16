"""Per-task process supervision for trusted plugins; not an OS sandbox."""
import asyncio
import json
import multiprocessing
import time


async def supervise(target, args, timeout=660):
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=target, args=(sender, *args), daemon=True)
    started = False
    try:
        process.start()
        started = True
        sender.close()
        deadline = time.monotonic() + timeout
        while True:
            try:
                available = receiver.poll()
            except OSError:
                raise RuntimeError("Worker pipe closed; task was not retried") from None
            if available:
                try:
                    payload = json.loads(receiver.recv_bytes(2_000_000))
                except (EOFError, OSError, ValueError):
                    raise RuntimeError("Worker response unavailable") from None
                if "error" in payload:
                    raise RuntimeError("Worker failed; task was not retried")
                return payload["result"]
            if not process.is_alive():
                raise RuntimeError("Worker exited; task was not retried")
            if time.monotonic() >= deadline:
                raise TimeoutError("Worker deadline exceeded; task was not retried")
            await asyncio.sleep(0.02)
    finally:
        if started:
            if process.is_alive():
                process.terminate()
            process.join(2)
            if process.is_alive():
                process.kill()
                process.join(2)
            process.close()
        receiver.close()
        sender.close()


class ProcessFeature:
    def __init__(self, feature, options, factory):
        self._factory = factory
        self._feature, self._options = feature, options
        self.descriptor, self.actions = feature.descriptor, feature.actions

    def __getattr__(self, name):
        return getattr(self._feature, name)

    async def run(self, run_id):
        try:
            from .rpc import execute
            return await execute(self._feature,run_id)
        except asyncio.CancelledError:
            reason = "cancelled"
        except TimeoutError:
            reason = "timeout"
        except Exception:
            reason = "crashed"
        result = self._feature.worker_stopped(run_id, reason)
        result = dict(result)
        if result["status"] == "completed":
            return result
        if result["status"] == "needs_review":
            result["answer"] = "任务已中断，有工具操作结果尚未确认。已保存内容保留，请先核对作品与操作结果；本任务未自动重试。"
        else:
            label = {"cancelled":"已停止任务", "timeout":"任务达到时间上限", "crashed":"任务进程异常退出"}[reason]
            result["answer"] = label + "。已保存成果保留，可查看工作台后发送新指令继续；本任务未自动重试。"
        return result
