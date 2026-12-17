"""从 PyCharm 或命令行启动本地前后端服务。"""
import ctypes
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

AUTO_OPEN_BROWSER = False
ROOT = Path(__file__).resolve().parent
BACK = ROOT / "backend"
FRONT = ROOT / "frontend"
PYTHON = BACK / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ENV = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", NO_COLOR="1",
           BROWSERSLIST_IGNORE_OLD_DATA="1")
STOP = threading.Event()
OUTPUT = threading.Lock()


def log(message):
    with OUTPUT:
        print(message, flush=True)


def check(cmd, cwd, advice, timeout=30):
    try:
        result = subprocess.run(cmd, cwd=cwd, env=ENV, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding="utf-8", errors="replace",
                                creationflags=NO_WINDOW, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"{cmd[0]} 无法运行或超时。{advice}") from exc
    if result.returncode:
        raise RuntimeError(f"{cmd[0]} 返回 {result.returncode}。{advice}")
    return result.stdout.strip()


# PyCharm 启动脚本的解释器可能不同，依赖检查要在后端实际使用的虚拟环境中运行。
CHECK_REQUIREMENTS = r"""
import sys
if sys.version_info < (3, 10):
    sys.exit(1)
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path
try:
    from packaging.requirements import Requirement
except ImportError:
    from pip._vendor.packaging.requirements import Requirement
for line in Path('requirements.txt').read_text('utf-8').splitlines():
    line = line.split('#')[0].strip()
    if not line:
        continue
    req = Requirement(line)
    if req.marker and not req.marker.evaluate():
        continue
    try:
        if version(req.name) in req.specifier:
            continue
    except PackageNotFoundError:
        pass
    print(req.name)
"""


def prepare():
    if sys.version_info < (3, 10):
        raise RuntimeError("请在 PyCharm 中选择 Python 3.10+。")
    if not (BACK / ".env").exists():
        raise RuntimeError("找不到 backend/.env，请参照 .env.example 在本地完成配置。")
    node = shutil.which("node")
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    advice = "请安装 Node.js 20+（含 npm），加入 PATH 后重启 PyCharm。"
    if not node or not npm or int(check([node, "-p", "process.versions.node.split('.')[0]"], FRONT, advice)) < 20:
        raise RuntimeError(advice)
    check([npm, "--version"], FRONT, advice)
    if not PYTHON.is_file():
        if PYTHON.parents[1].exists():
            raise RuntimeError("backend/.venv 不完整，请在 PyCharm 修复该虚拟环境。")
        check([sys.executable, "-m", "venv", BACK / ".venv"], BACK, "请使用 Python 3.10+ 创建 backend/.venv。", 120)
    missing = check([PYTHON, "-c", CHECK_REQUIREMENTS], BACK, "请检查 backend/.venv 的 Python 3.10+、pip 和 requirements.txt。")
    if missing:
        log("[Backend] 安装缺失或版本不符的依赖 " + ", ".join(missing.splitlines()))
        check([PYTHON, "-m", "pip", "install", "-r", "requirements.txt"], BACK,
              r"请检查网络并在 backend 运行 .venv\Scripts\python.exe -m pip install -r requirements.txt。", 600)
    verify = [npm, "ls", "--depth=0", "--include=dev", "--json"]
    fix = "请在 frontend 运行 npm ls --depth=0 查看缺失项，再运行 npm install --include=dev。"
    try:
        check(verify, FRONT, fix)
    except RuntimeError:
        log("[Frontend] 正在补齐前端依赖…")
        check([npm, "install", "--include=dev", "--no-audit", "--no-fund", "--no-save"], FRONT, fix, 600)
        check(verify, FRONT, fix)
    return node


class WindowsJob:
    """父进程被强制停止时，Windows 会关闭它持有的作业句柄。"""
    def __init__(self):
        from ctypes import wintypes as wt
        size = ctypes.c_size_t

        class Limits(ctypes.Structure):
            _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wt.DWORD),
                        ("min_ws", size), ("max_ws", size), ("active", wt.DWORD),
                        ("affinity", size), ("priority", wt.DWORD), ("scheduling", wt.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Limits), ("io", ctypes.c_uint64 * 6), ("memory", size * 4)]

        api = self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.restype = wt.HANDLE
        api.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
        api.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
        api.CloseHandle.argtypes = [wt.HANDLE]
        self.handle = api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = Extended()
        info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise error

    def add(self, process):
        if not self.api.AssignProcessToJobObject(self.handle, int(process._handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        self.api.CloseHandle(self.handle)


# 两个子进程先等父进程发出启动信号，再加载应用或启动辅助进程。
VITE = r"""
import { createInterface } from 'node:readline'
const lines = createInterface({input:process.stdin})
let server
try {
  for await (const command of lines) {
    if (command === 'config') {
      const {createServer} = await import('vite')
      server = await createServer({server:{host:'127.0.0.1',strictPort:true}, logLevel:'warn'})
      const {port,proxy} = server.config.server
      const api = proxy?.['/api']
      const url = new URL(typeof api === 'string' ? api : api?.target)
      if (!['localhost','127.0.0.1'].includes(url.hostname) || url.protocol !== 'http:' || !url.port)
        throw Error('Expected a local HTTP /api proxy with an explicit port in vite.config.ts')
      console.log('HARNESS_PORTS ' + JSON.stringify([Number(url.port),port]))
    } else if (command === 'listen') {
      await server.listen()
    }
  }
} finally {
  await server?.close()
}
"""


def backend_worker(port):
    if sys.stdin.readline().strip() != "listen":
        return
    sys.path.insert(0, str(BACK))
    import uvicorn
    server = uvicorn.Server(uvicorn.Config("main:app", host="127.0.0.1", port=port,
                                         log_level="warning", access_log=False, use_colors=False,
                                         timeout_graceful_shutdown=4))

    def shutdown():
        sys.stdin.read()
        server.should_exit = True

    threading.Thread(target=shutdown, daemon=True).start()
    server.run()


def available(port):
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise RuntimeError("请在 frontend/vite.config.ts 中设置有效的固定端口。")
    for address in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((address, port), timeout=0.3):
                raise RuntimeError(f"端口 {port} 已有服务，请检查是否重复启动或在原窗口停止对应服务。")
        except OSError:
            pass
    with socket.socket() as sock:
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            raise RuntimeError(f"端口 {port} 不可用 ({exc})，请检查端口占用或系统保留端口。") from exc


HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch(url):
    with HTTP.open(url, timeout=2) as response:
        if response.status != 200 or response.url != url:
            raise ValueError("响应状态或地址不符")
        return response.read()


def open_browser(url):
    def launch():
        try:
            if webbrowser.open(url, new=2):
                return
        except (OSError, webbrowser.Error):
            pass
        log(f"无法打开默认浏览器，请点击 {url}")
    threading.Thread(target=launch, daemon=True).start()


def console(links):
    line = "━" * 34
    log(f"""
{line}

  HarnessPRD · AI 需求开发工作台

  ✓ FastAPI 后端启动成功
  ✓ React 前端启动成功
  ✓ 数据库初始化完成
  ✓ 服务健康检查通过

  🚀 点击下方链接进入项目
  {links['B']}

  📂 我的方案
  {links['L']}

  📖 API 接口文档
  {links['D']}

  快捷操作（输入字母后回车）
  [B] 打开项目主页
  [L] 打开方案列表
  [D] 打开接口文档
  [Q] 安全关闭全部服务

{line}""")
    if AUTO_OPEN_BROWSER:
        open_browser(links["B"])

    def read_keys():
        for value in sys.stdin:
            key = value.strip().upper()
            if key == "Q":
                STOP.set()
                return
            if key in links:
                open_browser(links[key])

    threading.Thread(target=read_keys, daemon=True).start()


class Services:
    def __init__(self):
        self.children = {}
        self.ports = queue.Queue()
        self.job = WindowsJob() if os.name == "nt" else None

    def start(self, name, cmd, cwd):
        proc = subprocess.Popen(cmd, cwd=cwd, env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                creationflags=NO_WINDOW, start_new_session=os.name != "nt")
        self.children[name] = proc
        if self.job:
            self.job.add(proc)

        def relay():
            for line in proc.stdout:
                if name == "Frontend" and line.startswith("HARNESS_PORTS "):
                    self.ports.put(line.split(" ", 1)[1])
                elif line.strip():
                    log(f"[{name}] {line.rstrip()}")

        threading.Thread(target=relay, daemon=True).start()
        return proc

    def alive(self):
        for name, proc in self.children.items():
            if proc.poll() is not None:
                hint = "检查 backend/.env、数据库权限与 Python 依赖" if name == "Backend" else "检查 Vite 配置和 npm 依赖"
                raise RuntimeError(f"[{name}] 服务退出（代码 {proc.returncode}），请{hint}，查看上方日志。")

    def wait_for(self, probe, hint, timeout=60):
        end = time.monotonic() + timeout
        while not STOP.is_set():
            self.alive()
            try:
                return probe()
            except (OSError, ValueError, queue.Empty) as exc:
                if time.monotonic() >= end:
                    raise RuntimeError(f"{hint}，请检查上方日志。{exc}") from exc
                STOP.wait(.3)
        raise KeyboardInterrupt

    @staticmethod
    def send(proc, command):
        proc.stdin.write(command + "\n")
        proc.stdin.flush()

    def run(self, node):
        front = self.start("Frontend", [node, "--dns-result-order=ipv4first", "--input-type=module", "-e", VITE], FRONT)
        self.send(front, "config")
        api_port, web_port = json.loads(self.wait_for(self.ports.get_nowait, "加载 Vite 配置超时", 20))
        if api_port == web_port:
            raise RuntimeError("前后端端口相同，请检查 vite.config.ts 的 port 和 /api 代理。")
        for port in (api_port, web_port):
            available(port)
        api = f"http://localhost:{api_port}"
        web = f"http://localhost:{web_port}"
        links = {"B": web + "/v2", "L": web + "/v2/list", "D": api + "/docs"}
        back = self.start("Backend", [PYTHON, "-u", __file__, "--backend", str(api_port)], BACK)
        log(f"[Backend] 启动 FastAPI（{api_port}）并初始化数据库…")
        self.send(back, "listen")
        log(f"[Frontend] 启动 Vite（{web_port}）并检查代理…")
        self.send(front, "listen")

        def health():
            if json.loads(fetch(api + "/health")) != {"status": "healthy"}:
                raise ValueError("健康检查返回异常")

        self.wait_for(health, f"后端 {api_port} 健康检查超时")

        def ready():
            if b"SwaggerUIBundle" not in fetch(links["D"]):
                raise ValueError("API 文档不可用")
            if "/api/trace/{sid}" not in json.loads(fetch(api + "/openapi.json"))["paths"]:
                raise ValueError("后端未加载需求追踪路由，请检查 RTM 升级")
            for key in ("B", "L"):
                html = fetch(links[key])
                if b'/src/main.tsx' not in html or b'/@vite/client' not in html:
                    raise ValueError(f"{links[key]} 未返回项目入口")
            # Vite 回退到首页也会返回 200，还要请求 TSX 入口检查编译结果。
            for module in ("main", "AppV2", "components/SessionList", "components/trace/TracePanel"):
                if b"import " not in fetch(f"{web}/src/{module}.tsx"):
                    raise ValueError(f"Vite 无法加载 {module}.tsx")
            # 通过 Vite 代理访问方案接口，同时检查后端路由和数据库是否可用。
            result = json.loads(fetch(web + "/api/session/list"))
            if not isinstance(result, dict) or not isinstance(result.get("items"), list):
                raise ValueError("方案列表响应异常")

        self.wait_for(ready, "前端、数据库或 API 文档未就绪，请检查 /api 代理和数据库权限", 25)
        self.alive()
        console(links)
        while not STOP.wait(.3):
            self.alive()

    def close(self):
        try:
            for proc in self.children.values():
                try:
                    proc.stdin.close()  # EOF asks Vite and Uvicorn to shut down gracefully.
                except OSError:
                    pass
            deadline = time.monotonic() + 7
            for proc in self.children.values():
                try:
                    proc.wait(timeout=max(0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    if not self.job:
                        os.killpg(proc.pid, signal.SIGKILL)
        finally:
            if self.job:
                self.job.close()
            for proc in self.children.values():
                proc.wait(timeout=5)


def main():
    import tempfile
    import hashlib
    # 端口检查和实际监听之间有时间差，用系统锁避免两个启动脚本同时通过检查。
    key = hashlib.sha256(os.fsencode(os.path.normcase(ROOT))).hexdigest()[:20]
    with (Path(tempfile.gettempdir()) / f"harnessprd-{key}.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("此项目已在启动或运行，请回到原控制台输入 Q 关闭。") from exc
        log("正在检查 HarnessPRD 环境与依赖…")
        node = prepare()
        services = Services()
        try:
            services.run(node)
        finally:
            services.close()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--backend"]:
        backend_worker(int(sys.argv[2]))
    else:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        signal.signal(signal.SIGTERM, lambda *_: STOP.set())
        try:
            main()
        except KeyboardInterrupt:
            log("已停止启动器。")
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
            log(f"启动或运行失败：{error}")
            sys.exit(1)
        else:
            log("已关闭本次启动的服务。")

