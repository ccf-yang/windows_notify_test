#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DeskReminder - Windows 后台桌面提醒软件

功能:
  - 从 config.json 读取多个提醒配置(list)
  - 每个配置支持: 开始时间(年-月-日 时:分:秒), 间隔(分钟), 内容, 背景色, 限定周几
  - 到点后在屏幕右上角弹出彩色置顶小窗, 可点叉关闭
  - 多个弹窗纵向排列不重叠, 互不影响
  - 单实例运行, 崩溃隔离, 日志记录, 适合长期后台运行
"""
import argparse
import json
import logging
import os
import queue
import socket
import sys
import threading
from datetime import datetime, timedelta

import tkinter as tk
from logging.handlers import RotatingFileHandler

APP_NAME = "DeskReminder"
VERSION = "1.1.0"
SINGLETON_PORT = 48888

WIN_W = 280
WIN_H = 120
MARGIN = 16
GAP = 10
POLL_MS = 300
FONT = "Microsoft YaHei"
DEFAULT_COLOR = "#FFE082"
TEXT_COLOR_DARK = "#111111"
TEXT_COLOR_LIGHT = "#FFFFFF"

WEEKDAY_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


# ---------------------------------------------------------------------------
# 调度时间计算(纯函数, 便于单元测试)
# ---------------------------------------------------------------------------

def _day_ok(day, weekdays):
    """day: datetime.date, weekdays: set/None, None 表示每天都允许"""
    return weekdays is None or day.weekday() in weekdays


def _phase_after(now, start, interval, weekdays):
    """返回 start 相位序列(start + k*interval, 时间部分对齐 start)中
    第一个 > now 且满足 weekdays 的时间点。weekdays 为空集合表示不限制。"""
    if not weekdays:
        # 无周几限制, 直接在相位序列中取下一个
        delta_s = (now - start).total_seconds()
        if delta_s < 0:
            return start
        if interval > 0:
            k = int(delta_s // (interval * 60)) + 1
            return start + timedelta(minutes=k * interval)
        return None
    hms = start.time()
    for off in range(0, 8):
        day = (now + timedelta(days=off)).date()
        if not _day_ok(day, weekdays):
            continue
        base = datetime.combine(day, hms)
        if interval <= 0:
            if base > now:
                return base
            continue
        delta_s = (now - base).total_seconds()
        if delta_s < 0:
            cand = base
        else:
            k = int(delta_s // (interval * 60)) + 1
            cand = base + timedelta(minutes=k * interval)
        if cand > now:
            return cand
    return None


def next_first(now, start, interval, weekdays):
    """计算首次触发时间。start 在未来则从 start 开始;
    start 已过去则对齐相位, 返回 now 之后最近的触发点。"""
    if now < start:
        if not weekdays or start.weekday() in weekdays:
            return start
        return _phase_after(start, start, interval, weekdays)
    return _phase_after(now, start, interval, weekdays)


def next_after_fire(last_fire, start, interval, weekdays):
    """根据上次触发时间计算下一次触发时间。"""
    if interval > 0:
        cand = last_fire + timedelta(minutes=interval)
        if weekdays and cand.weekday() not in weekdays:
            return _phase_after(cand, start, interval, weekdays)
        return cand
    # 单次且限定周几: 等下一个匹配的星期
    return _phase_after(last_fire, start, 0, weekdays)


def parse_color(color):
    """校验并规范颜色值, 非法则返回 None"""
    if not isinstance(color, str):
        return None
    c = color.strip()
    if c.startswith("#"):
        c = c[1:]
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return None
    try:
        int(c, 16)
    except ValueError:
        return None
    return "#" + c.upper()


def contrast_text(bg):
    """根据背景色亮度选择深/浅文字色"""
    c = bg.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    return TEXT_COLOR_LIGHT if lum < 140 else TEXT_COLOR_DARK


# ---------------------------------------------------------------------------
# 配置校验
# ---------------------------------------------------------------------------

def validate_config(raw):
    """校验配置列表, 返回 (有效配置列表, 错误信息列表)"""
    ok, errors = [], []
    if not isinstance(raw, list):
        return ok, ["config 根节点必须是 JSON 数组(list)"]
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            errors.append("配置项[%d] 必须是 JSON 对象" % i)
            continue
        err = []
        content = item.get("content")
        if not content or not str(content).strip():
            err.append("缺少 content(提醒内容)")
        start_str = item.get("start")
        try:
            start = datetime.strptime(str(start_str), "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            err.append("start 必须是 'YYYY-MM-DD HH:MM:SS' 格式")
            start = None
        try:
            interval = int(item.get("interval_minutes", 0))
            if interval < 0:
                err.append("interval_minutes 不能为负数")
        except (TypeError, ValueError):
            err.append("interval_minutes 必须是整数(分钟)")
            interval = 0
        weekdays = item.get("weekdays", [])
        if weekdays is not None:
            if isinstance(weekdays, list):
                wd = set()
                for v in weekdays:
                    if not isinstance(v, int) or not 0 <= v <= 6:
                        err.append("weekdays 只允许 0(周一)~6(周日) 的整数")
                        break
                    wd.add(v)
                else:
                    weekdays = wd if wd else None
            else:
                err.append("weekdays 必须是整数数组")
                weekdays = None
        color = parse_color(item.get("color", DEFAULT_COLOR))
        if color is None:
            err.append("color 必须是十六进制颜色(如 #FFE082)")
        try:
            auto_close = int(item.get("auto_close_seconds", 0))
            if auto_close < 0:
                err.append("auto_close_seconds 不能为负数")
        except (TypeError, ValueError):
            err.append("auto_close_seconds 必须是整数(秒)")
            auto_close = 0
        name = str(item.get("name", "提醒")).strip() or "提醒"
        if err:
            errors.append("配置项[%d] %s" % (i, "; ".join(err)))
            continue
        if start is None or not content:
            continue
        ok.append({
            "name": name,
            "content": str(content).strip(),
            "start": start,
            "interval_minutes": interval,
            "weekdays": weekdays,
            "color": color or DEFAULT_COLOR,
            "auto_close_seconds": auto_close,
        })
    return ok, errors


# ---------------------------------------------------------------------------
# 调度线程(每个配置一个)
# ---------------------------------------------------------------------------

class ReminderWorker(threading.Thread):
    def __init__(self, cfg, msg_queue, stop_event):
        super().__init__(daemon=True, name="worker-" + cfg["name"])
        self.cfg = cfg
        self.msg_queue = msg_queue
        self.stop_event = stop_event

    def run(self):
        logger = logging.getLogger(APP_NAME)
        try:
            self._loop(logger)
        except Exception:
            logger.exception("提醒计划[%s] 调度线程异常, 该计划停止", self.cfg["name"])

    def _loop(self, logger):
        cfg = self.cfg
        start = cfg["start"]
        interval = cfg["interval_minutes"]
        weekdays = cfg["weekdays"]
        last_fire = None
        while not self.stop_event.is_set():
            now = datetime.now()
            if last_fire is None:
                nxt = next_first(now, start, interval, weekdays)
            else:
                nxt = next_after_fire(last_fire, start, interval, weekdays)
            if nxt is None:
                logger.info("提醒计划[%s] 已无后续触发时间, 线程结束", cfg["name"])
                break
            wait = (nxt - now).total_seconds()
            if wait > 0:
                if self.stop_event.wait(wait):
                    break
            if self.stop_event.is_set():
                break
            if datetime.now() >= nxt:
                self.msg_queue.put({
                    "name": cfg["name"],
                    "content": cfg["content"],
                    "color": cfg["color"],
                    "time": nxt,
                    "auto_close_seconds": cfg["auto_close_seconds"],
                })
                logger.info("提醒[%s] 触发: %s", cfg["name"], nxt.strftime("%Y-%m-%d %H:%M:%S"))
                last_fire = nxt
                if interval <= 0 and not weekdays:
                    logger.info("提醒计划[%s] 单次提醒已完成, 线程结束", cfg["name"])
                    break


# ---------------------------------------------------------------------------
# 弹窗管理
# ---------------------------------------------------------------------------

class PopupManager:
    def __init__(self, root):
        self.root = root
        self.spots = []  # [(y, widget), ...]

    def _allocate(self, height):
        step = height + GAP
        occ = sorted((y, y + step) for y, _ in self.spots)
        y = MARGIN
        for ys, ye in occ:
            if y < ye:
                if y + step <= ys:
                    return y
                y = ye + GAP
        return y

    def _release(self, widget):
        self.spots = [(y, w) for (y, w) in self.spots if w is not widget]

    def show(self, msg):
        root = self.root
        try:
            top = tk.Toplevel(root)
        except tk.TclError:
            return
        color = msg["color"]
        fg = contrast_text(color)
        auto_close = int(msg.get("auto_close_seconds", 0) or 0)
        try:
            top.overrideredirect(True)
            top.attributes("-topmost", True)
        except tk.TclError:
            pass
        top.configure(bg=color)
        x = root.winfo_screenwidth() - WIN_W - MARGIN
        y = self._allocate(WIN_H)
        top.geometry("%dx%d+%d+%d" % (WIN_W, WIN_H, x, y))

        frame = tk.Frame(top, bg=color, bd=0, highlightthickness=0)
        frame.pack(fill="both", expand=True)
        head = tk.Frame(frame, bg=color, bd=0)
        head.pack(fill="x")
        title = tk.Label(head, text=msg["name"], bg=color, fg=fg,
                         font=(FONT, 9, "bold"), anchor="w")
        title.pack(side="left", padx=8, pady=4)
        close = tk.Label(head, text="\u2715", bg=color, fg=fg,
                         font=(FONT, 12, "bold"), cursor="hand2")
        close.pack(side="right", padx=6)
        body = tk.Label(frame, text=msg["content"], bg=color, fg=fg,
                        font=(FONT, 11), justify="left", anchor="nw",
                        wraplength=WIN_W - 24)
        body.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        def on_close(_e=None):
            if getattr(top, "_closed", False):
                return
            top._closed = True
            self._release(top)
            try:
                top.destroy()
            except tk.TclError:
                pass

        close.bind("<Button-1>", on_close)
        top.bind("<Escape>", on_close)
        if auto_close > 0:
            top.after(int(auto_close * 1000), on_close)
        self.spots.append((y, top))


# ---------------------------------------------------------------------------
# 单实例锁
# ---------------------------------------------------------------------------

def acquire_singleton(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", port))
        s.listen(1)
        return s
    except OSError:
        return None


class ShutdownServer(threading.Thread):
    """在单实例锁端口上等待外部停止信号(连接即关闭)。"""

    def __init__(self, sock, stop_event):
        super().__init__(daemon=True, name="shutdown-server")
        self.sock = sock
        self.stop_event = stop_event

    def run(self):
        try:
            while not self.stop_event.is_set():
                conn, _ = self.sock.accept()
                conn.close()
                self.stop_event.set()
                break
        except OSError:
            pass


# ---------------------------------------------------------------------------
# 日志与路径
# ---------------------------------------------------------------------------

def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def setup_logging(path):
    logger = logging.getLogger(APP_NAME)
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = RotatingFileHandler(path, maxBytes=2 * 1024 * 1024, backupCount=3,
                             encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    return logger


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------

def run_selfcheck():
    passed = []

    def check(name, fn):
        try:
            fn()
            passed.append((name, True, ""))
        except AssertionError as exc:
            passed.append((name, False, str(exc)))

    def cfg(**overrides):
        base = {
            "name": "T", "start": "2026-08-14 13:59:00", "interval_minutes": 0,
            "content": "c", "color": "#FFE082", "weekdays": None,
        }
        base.update(overrides)
        return base

    def _expect_plan(result):
        ok, errors = result
        assert len(ok) == 1, "expected 1 valid plan, errors=%s" % errors
        return ok[0]

    def _expect_rejected(result):
        ok, errors = result
        assert ok == [] and errors, "expected rejected plan, got ok=%s" % ok

    def _minimal_defaults():
        plan = _expect_plan(validate_config([
            {"content": "hi", "start": "2026-08-14 13:59:00"}
        ]))
        assert plan["name"] == "提醒"
        assert plan["interval_minutes"] == 0
        assert plan["weekdays"] is None
        assert plan["color"] == DEFAULT_COLOR
        assert plan["auto_close_seconds"] == 0

    def _auto_close_kept():
        plan = _expect_plan(validate_config([cfg(auto_close_seconds=10)]))
        assert plan["auto_close_seconds"] == 10

    def _short_color_normalized():
        plan = _expect_plan(validate_config([cfg(color="#fe0")]))
        assert plan["color"] == "#FFEE00"

    def _mixed_load():
        ok, errors = validate_config([
            cfg(name="good"),
            cfg(name="bad", interval_minutes=-1),
            {"content": "x", "start": "2026-08-14 13:59:00", "weekdays": [9]},
        ])
        assert len(ok) == 1 and len(errors) == 2

    def _empty_list():
        ok, errors = validate_config([])
        assert ok == [] and errors == []

    def _nf_future():
        now = datetime(2026, 8, 14, 12, 0, 0)
        start = datetime(2026, 8, 14, 13, 59, 0)
        assert next_first(now, start, 0, {1, 2, 3, 4, 5, 0}) == start

    def _nf_past_phase():
        now = datetime(2026, 8, 14, 14, 0, 0)
        start = datetime(2026, 8, 14, 13, 59, 0)
        nf = next_first(now, start, 90, None)
        assert nf == datetime(2026, 8, 14, 15, 29, 0), nf

    def _interval_fire():
        start = datetime(2026, 8, 14, 13, 59, 0)
        nf = next_after_fire(start, start, 90, None)
        assert nf == datetime(2026, 8, 14, 15, 29, 0), nf

    def _weekly_and_oneshot():
        start = datetime(2026, 8, 14, 13, 59, 0)
        nf = next_after_fire(start, start, 0, {1, 2, 3, 4, 5, 0})
        assert nf == datetime(2026, 8, 15, 13, 59, 0), nf
        assert next_after_fire(start, start, 0, None) is None

    check("full valid config parses", lambda: _expect_plan(validate_config([cfg()])))
    check("minimal config uses defaults", _minimal_defaults)
    check("root must be a list", lambda: _expect_rejected(validate_config({"plans": []})))
    check("bad start format rejected", lambda: _expect_rejected(validate_config([cfg(start="14-08-2026 13:59")])))
    check("negative interval rejected", lambda: _expect_rejected(validate_config([cfg(interval_minutes=-5)])))
    check("non-numeric interval rejected", lambda: _expect_rejected(validate_config([cfg(interval_minutes="abc")])))
    check("weekday out of range rejected", lambda: _expect_rejected(validate_config([cfg(weekdays=[0, 7])])))
    check("weekdays not a list rejected", lambda: _expect_rejected(validate_config([cfg(weekdays="1,2,3")])))
    check("negative auto_close rejected", lambda: _expect_rejected(validate_config([cfg(auto_close_seconds=-1)])))
    check("non-numeric auto_close rejected", lambda: _expect_rejected(validate_config([cfg(auto_close_seconds="abc")])))
    check("positive auto_close kept", _auto_close_kept)
    check("short color normalized", _short_color_normalized)
    check("invalid color rejected", lambda: _expect_rejected(validate_config([cfg(color="yellow")])))
    check("invalid plans dropped, valid kept", _mixed_load)
    check("empty config yields no plans", _empty_list)
    check("next_first returns future start", _nf_future)
    check("next_first aligns to phase after start", _nf_past_phase)
    check("interval plan fires after interval", _interval_fire)
    check("weekly cycle and one-shot semantics", _weekly_and_oneshot)

    total = len(passed)
    failed = [p for p in passed if not p[1]]
    for i, (name, ok, err) in enumerate(passed, 1):
        if ok:
            print("[%d/%d] PASS  %s" % (i, total, name))
        else:
            print("[%d/%d] FAIL  %s  (%s)" % (i, total, name, err))
    print("%d/%d passed" % (total - len(failed), total))
    return 0 if not failed else 1


# ---------------------------------------------------------------------------
# 主程序
# ---------------------------------------------------------------------------

def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(prog=APP_NAME,
                                     description="后台桌面提醒软件")
    parser.add_argument("--config", default=None,
                        help="配置文件路径(默认: 程序目录/config.json)")
    parser.add_argument("--port", type=int, default=SINGLETON_PORT,
                        help="单实例锁端口(默认: %d)" % SINGLETON_PORT)
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--selfcheck", action="store_true",
                        help="运行内部自检并退出")
    args = parser.parse_args(argv)

    if args.selfcheck:
        return run_selfcheck()

    base = app_dir()
    cfg_path = args.config or os.path.join(base, "config.json")
    log_path = os.path.join(base, "reminder.log")
    logger = setup_logging(log_path)

    lock = acquire_singleton(args.port)
    if lock is None:
        logger.error("已有 %s 实例在运行(端口 %d 被占用), 本次启动退出",
                     APP_NAME, args.port)
        return 1

    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception as e:
        logger.error("读取配置文件失败: %s (%s)", cfg_path, e)
        return 1

    configs, errors = validate_config(raw)
    for e in errors:
        logger.warning("配置错误: %s", e)
    if not configs:
        logger.error("没有可用的提醒配置, 程序退出")
        return 1

    try:
        root = tk.Tk()
    except tk.TclError as e:
        logger.error("无法创建图形窗口(需要桌面环境): %s", e)
        return 1
    root.withdraw()

    msg_queue = queue.Queue()
    stop_event = threading.Event()
    popup = PopupManager(root)
    workers = [ReminderWorker(c, msg_queue, stop_event) for c in configs]
    for w in workers:
        w.start()
    ShutdownServer(lock, stop_event).start()

    def poll():
        if not root.winfo_exists():
            return
        if stop_event.is_set():
            logger.info("收到停止信号, 程序退出")
            root.destroy()
            return
        try:
            while True:
                msg = msg_queue.get_nowait()
                popup.show(msg)
        except queue.Empty:
            pass
        if any(w.is_alive() for w in workers) or popup.spots:
            root.after(POLL_MS, poll)
        else:
            logger.info("所有提醒计划已结束, 程序退出")
            root.destroy()

    logger.info("%s v%s 启动, 加载 %d 个提醒计划, 配置文件: %s",
                APP_NAME, VERSION, len(configs), cfg_path)
    root.after(POLL_MS, poll)
    try:
        root.mainloop()
    finally:
        stop_event.set()
        for w in workers:
            w.join(timeout=2)
        try:
            lock.close()
        except Exception:
            pass
        logger.info("%s 已退出", APP_NAME)
    return 0


if __name__ == "__main__":
    sys.exit(main())
