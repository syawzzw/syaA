# -*- coding: utf-8 -*-
"""B站 / 抖音下载 worker。

不依赖 Tk。在后台线程运行，状态文字经 app._post 交给界面线程更新。
"""
import asyncio
import os
import subprocess
import sys

from .tools import (DOUYIN_SCRIPT, TOOLS_DIR, bili_download_single, bili_download_user, parse_space_url,
                  parse_video_url)


def fmt_bili_log(msg):
    """把 [PROGRESS] 协议行转成可读中文，返回 None 表示丢弃"""
    if not isinstance(msg, str):
        return str(msg)
    if "[PROGRESS]" in msg:
        payload = msg.split("[PROGRESS]", 1)[-1].strip()
        parts = payload.split("|")
        tag = parts[0].strip() if parts else ""
        if tag == "ITEM" and len(parts) >= 3:
            return "下载中 {}/{}  {}".format(parts[1].strip(), "", parts[2].strip()).replace("/  ", "/ ")
        if tag == "ITEM_TOTAL" and len(parts) >= 3:
            return "共 {} 个视频（{}）".format(parts[1].strip(), parts[2].strip())
        if tag == "STEP":
            return "步骤：{}".format(parts[1].strip() if len(parts) > 1 else "")
        return payload
    if msg.startswith("[USER_INFO]"):
        return "UP主：{}".format(msg.split("]", 1)[-1].strip())
    return msg


def bili_worker(app, url, cfg):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def log_fn(msg):
        line = fmt_bili_log(msg)
        if line:
            app._log(line)

    try:
        mid = parse_space_url(url)
        bvid = parse_video_url(url)
        if mid:
            loop.run_until_complete(bili_download_user(mid, cfg, log_fn=log_fn))
            app._post(lambda: app.bili_status.configure(text="完成"))
        elif bvid:
            loop.run_until_complete(bili_download_single(bvid, cfg, log_fn=log_fn))
            app._post(lambda: app.bili_status.configure(text="完成"))
        else:
            app._log("无法识别链接格式（支持 视频 / UP主空间 / 合集）")
            app._post(lambda: app.bili_status.configure(text="链接无效"))
    except Exception as e:
        app._log("B站下载失败：{}".format(e))
        app._post(lambda: app.bili_status.configure(text="失败"))
    finally:
        try:
            loop.close()
        except Exception:
            pass


def douyin_worker(app, url, count, out_dir):
    try:
        os.makedirs(out_dir, exist_ok=True)
    except Exception as e:
        app._log("创建输出目录失败：{}".format(e))
        app._post(app._douyin_finish)
        return

    cmd = [sys.executable, DOUYIN_SCRIPT, url, str(count), "-o", out_dir]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=TOOLS_DIR,
            env=env,
            bufsize=1,
            creationflags=creationflags,
        )
        app._douyin_proc = proc

        for line in iter(proc.stdout.readline, ""):
            line = line.rstrip()
            if not line:
                continue
            # 进度是 \r 刷新的，取最后一段
            if "\r" in line:
                line = [seg for seg in line.split("\r") if seg.strip()][-1].strip()
            if line:
                app._log(line)

        proc.wait()
        rc = proc.returncode
        if rc == 0:
            app._log("抖音下载完成")
            app._post(lambda: app.douyin_status.configure(text="完成"))
        else:
            app._log("抖音下载结束，退出码 {}".format(rc))
            app._post(lambda: app.douyin_status.configure(text="异常退出 {}".format(rc)))
    except FileNotFoundError as e:
        app._log("启动失败，请先安装 selenium：pip install selenium -i https://mirrors.aliyun.com/pypi/simple/ （{}）".format(e))
        app._post(lambda: app.douyin_status.configure(text="缺少 selenium"))
    except Exception as e:
        app._log("抖音下载失败：{}".format(e))
        app._post(lambda: app.douyin_status.configure(text="失败"))
    finally:
        app._douyin_proc = None
        app._post(app._douyin_finish)
