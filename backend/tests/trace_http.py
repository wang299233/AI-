"""临时启动本地 HTTP 服务，让前端测试通过真实接口验证追踪和修订流程。"""
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"backend"))


def main():
    from db import database
    from services import llm_factory, token_estimator
    from services.document_service import DocumentService
    from tests.test_trace import MockModel

    class TestModel(MockModel):
        async def ainvoke(self,messages):
            await asyncio.sleep(.15)
            return await super().ainvoke(messages)

    async def replace(*args):
        yield dict(type="chunk",content="仅管理员可导出")
        yield dict(type="done")

    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        database.DB_DIR = Path(tmp)
        database.DB_PATH = Path(tmp)/"integration.db"
        llm_factory.get_llm = lambda **kw: TestModel()
        token_estimator._get_encoding = lambda *args: None
        DocumentService.optimize_document_stream = replace
        from fastapi import FastAPI
        from api import jobs, session, trace
        database.init_db()
        app = FastAPI()
        for module in (jobs, session, trace):
            app.include_router(module.router)
        sock.bind(("127.0.0.1",0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app,log_level="error",access_log=False))
        thread = threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            subprocess.run(["node","tests/trace.integration.mjs"],cwd=ROOT/"frontend",check=True,timeout=60,
                env={**os.environ,"TRACE_TEST_URL":f"http://127.0.0.1:{port}"})
        finally:
            server.should_exit = True
            thread.join(timeout=5)


if __name__=="__main__":
    main()
