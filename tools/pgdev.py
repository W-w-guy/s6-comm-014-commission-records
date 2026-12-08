# -*- coding: utf-8 -*-
"""本地开发库：**绕开 pgserver 的 pg_ctl -w 探测**，直接用 postgres.exe 起固定端口。

为什么需要它（都是踩过的）：
  1) `pg_ctl start -w` 在本机永不返回；pgserver 内部用 subprocess.run(timeout=10) 去等它，
     于是报 TimeoutExpired 且日志无新增 —— 而 PG 其实可能已经起来了。
  2) 上一轮被强杀留下的 postmaster.pid 会让 pgserver 判断「已就绪」，此后每次
     get_server() 都等不到 ready。
  3) 变异 13 轮 + 注入 12 轮如果每轮都 initdb + 灌 5 万条，总量近 2 小时。

做法：initdb 一次 → 直接 Popen(postgres.exe, -D ... -p 55434) → 轮询端口 LISTENING
→ 之后所有工具读 tools/.pgdsn 复用同一个库。停下用 stop()。

★ 买家侧不需要它：买家第一次跑 pytest 时 pgserver 能正常 initdb，
  这条只是本机反复跑自检时的加速与避坑路径。
"""
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PGDIR = os.path.join(HERE, "_pgdata2354")
DSNFILE = os.path.join(HERE, "tools", ".pgdsn")
PORT = int(os.environ.get("COMMISSION_PG_PORT", "55434"))
# ★ 2026-12-08 修（用户反馈「一直频繁弹窗」）：
#   原来写的是 NO_WINDOW | DETACHED_PROCESS(0x00000008)。DETACHED 会让父进程
#   **没有控制台**，而 postgres 在 Windows 上 fork 子进程（--forkaux/--forkbackend）
#   时每个子进程都会自己去 new 一个 conhost —— 实测 7 个 postgres 子进程对应
#   7 个 conhost，屏幕上就是不停闪黑窗。
#   正确做法（板上既有结论）：顶层只用 CREATE_NO_WINDOW(0x08000000)，
#   它给进程一个**隐藏的**控制台，子进程继承它，不会再各自新建。
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
DETACHED = 0          # 保留常量名便于阅读，但**不要用**（见上）


def _bin():
    import pgserver
    return os.path.join(os.path.dirname(pgserver.__file__), "pginstall", "bin")


def _listening(port, host="127.0.0.1"):
    s = socket.socket()
    s.settimeout(0.6)
    try:
        return s.connect_ex((host, port)) == 0
    finally:
        s.close()


def _initdb():
    exe = os.path.join(_bin(), "initdb.exe")
    os.makedirs(PGDIR, exist_ok=True)
    r = subprocess.run([exe, "-D", PGDIR, "-U", "postgres", "-A", "trust",
                        "-E", "UTF8", "--locale=C"],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NO_WINDOW, timeout=180)
    if r.returncode != 0:
        raise RuntimeError("initdb 失败：%s" % ((r.stderr or r.stdout or "")[-500:]))


def _clear_stale():
    pidf = os.path.join(PGDIR, "postmaster.pid")
    if not os.path.exists(pidf):
        return
    try:
        pid = int(open(pidf).readline().strip())
    except Exception:
        os.remove(pidf)
        return
    alive = False
    try:
        os.kill(pid, 0)
        alive = True
    except Exception:            # Windows 上抛 SystemError，不是 OSError
        alive = False
    if not alive:
        os.remove(pidf)


def dsn():
    return "postgresql://postgres:@127.0.0.1:%d/postgres" % PORT


def ensure(rows=None):
    """确保有一个跑着的本地 PG，返回 DSN。已跑着就直接返回。"""
    if _listening(PORT):
        return dsn()
    if not os.path.isdir(os.path.join(PGDIR, "base")):
        _initdb()
    _clear_stale()
    exe = os.path.join(_bin(), "postgres.exe")
    logp = os.path.join(PGDIR, "pg-dev.log")
    log = open(logp, "ab")
    # ★ 必须 detached 起主进程，不要 wait：pg_ctl -w 那条路永不返回。
    subprocess.Popen([exe, "-D", PGDIR, "-h", "127.0.0.1", "-p", str(PORT)],
                     stdout=log, stderr=log, creationflags=NO_WINDOW,
                     close_fds=True)
    t0 = time.time()
    while time.time() - t0 < 90:
        if _listening(PORT):
            break
        time.sleep(0.6)
    else:
        raise RuntimeError("PG 90 秒内没起来，日志见 %s" % logp)
    os.makedirs(os.path.dirname(DSNFILE), exist_ok=True)
    open(DSNFILE, "w", encoding="utf-8", newline="\n").write(dsn() + "\n")
    return dsn()


def stop():
    pidf = os.path.join(PGDIR, "postmaster.pid")
    if not os.path.exists(pidf):
        return False
    try:
        pid = int(open(pidf).readline().strip())
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       capture_output=True, creationflags=NO_WINDOW)
        return True
    except Exception:
        return False


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "stop":
        print("stopped" if stop() else "not running")
    else:
        print(ensure())
