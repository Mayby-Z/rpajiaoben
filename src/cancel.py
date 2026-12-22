"""全局“停止”信号：GUI 停止按钮发出，所有阻塞等待与流程步骤协作中断。"""

from __future__ import annotations

import threading


class RunCancelled(BaseException):
    """用户主动停止流程（继承 BaseException，避免被通用 except Exception 吞掉）。"""


_STOP = threading.Event()


def request_stop() -> None:
    """请求停止当前流程（立即生效，等待中的循环下一轮感知）。"""
    _STOP.set()


def clear_stop() -> None:
    """在开始新的作业前清除停止信号。"""
    _STOP.clear()


def is_stop_requested() -> bool:
    return _STOP.is_set()


def check_stop(message: str = "用户已停止流程") -> None:
    """检测到停止信号立即抛出 RunCancelled。"""
    if _STOP.is_set():
        raise RunCancelled(message)