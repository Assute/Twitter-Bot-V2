"""
同步任务队列管理器
核心功能：后台线程处理同步任务，不阻塞主线程
每个用户有独立的任务队列和工作线程
"""
import threading
import queue
import uuid
import time
import logging
from typing import Dict, List, Callable, Optional
from dataclasses import dataclass, field
from enum import Enum
from datetime import datetime

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database import db

logger = logging.getLogger(__name__)


class TaskStatus(Enum):
    """任务状态"""
    PENDING = "pending"      # 等待中
    RUNNING = "running"      # 执行中
    COMPLETED = "completed"  # 已完成
    FAILED = "failed"        # 失败
    CANCELLED = "cancelled"  # 已取消


@dataclass
class SyncTask:
    """同步任务"""
    telegram_user_id: int
    group_id: str
    group_name: str
    usernames: List[str]
    content_type: str = "all"  # all, video_only
    max_tweets: int = None
    
    # 回调函数
    progress_callback: Callable = None  # 进度回调
    complete_callback: Callable = None  # 完成回调
    
    # 内部状态
    task_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    status: TaskStatus = TaskStatus.PENDING
    progress: int = 0
    total: int = 0
    current_user: str = ""
    error: str = None
    cancel_flag: threading.Event = field(default_factory=threading.Event)
    
    def cancel(self):
        """取消任务"""
        self.cancel_flag.set()
    
    @property
    def is_cancelled(self) -> bool:
        return self.cancel_flag.is_set()


class SyncWorker(threading.Thread):
    """
    同步工作线程
    每个用户一个工作线程，从队列获取任务执行
    """
    
    def __init__(self, user_id: int, task_queue: queue.Queue):
        super().__init__(daemon=True)
        self.user_id = user_id
        self.task_queue = task_queue
        self.running = True
        self.current_task: Optional[SyncTask] = None
        self._twitter_api = None
    
    @property
    def twitter_api(self):
        """延迟加载 Twitter API"""
        if self._twitter_api is None:
            from .twitter_api import TwitterAPI
            self._twitter_api = TwitterAPI(self.user_id)
        return self._twitter_api
    
    def run(self):
        """工作线程主循环"""
        logger.info(f"[Worker-{self.user_id}] 工作线程已启动")
        
        while self.running:
            try:
                # 从队列获取任务，超时1秒
                task = self.task_queue.get(timeout=1)
                self.current_task = task
                
                try:
                    self._execute_task(task)
                except Exception as e:
                    logger.error(f"[Worker-{self.user_id}] 任务执行失败: {e}")
                    task.status = TaskStatus.FAILED
                    task.error = str(e)
                    db.update_sync_task(task.task_id, status="failed", error=str(e))
                    if task.complete_callback:
                        try:
                            task.complete_callback(task)
                        except:
                            pass
                finally:
                    self.current_task = None
                    self.task_queue.task_done()
                    
            except queue.Empty:
                continue
            except Exception as e:
                logger.error(f"[Worker-{self.user_id}] 工作线程异常: {e}")
        
        logger.info(f"[Worker-{self.user_id}] 工作线程已停止")
    
    def _execute_task(self, task: SyncTask):
        """执行同步任务"""
        logger.info(f"[Worker-{self.user_id}] 开始执行任务 {task.task_id}")
        
        task.status = TaskStatus.RUNNING
        task.total = len(task.usernames)
        db.update_sync_task(task.task_id, status="running", total=task.total)
        
        total_sent = 0
        
        for i, username in enumerate(task.usernames):
            if task.is_cancelled:
                task.status = TaskStatus.CANCELLED
                db.update_sync_task(task.task_id, status="cancelled")
                logger.info(f"[Worker-{self.user_id}] 任务 {task.task_id} 已取消")
                break
            
            task.current_user = username
            task.progress = i
            db.update_sync_task(task.task_id, progress=i)
            
            # 报告进度
            if task.progress_callback:
                try:
                    task.progress_callback(task)
                except Exception as e:
                    logger.error(f"进度回调失败: {e}")
            
            # 执行同步
            try:
                sent_count = self.twitter_api.fetch_and_send_tweets(
                    group_id=task.group_id,
                    username=username,
                    max_tweets=task.max_tweets,
                    video_only=(task.content_type == "video_only"),
                    cancel_flag=task.cancel_flag,
                    progress_callback=lambda page, sent, status, **kwargs: self._user_progress_callback(task, username, page, sent, status)
                )
                total_sent += sent_count
            except Exception as e:
                logger.error(f"[Worker-{self.user_id}] 同步用户 {username} 失败: {e}")
        
        if not task.is_cancelled:
            task.status = TaskStatus.COMPLETED
            task.progress = task.total
            db.update_sync_task(task.task_id, status="completed", progress=task.total)
            logger.info(f"[Worker-{self.user_id}] 任务 {task.task_id} 完成，共发送 {total_sent} 条推文")
        
        # 完成回调
        if task.complete_callback:
            try:
                task.complete_callback(task)
            except Exception as e:
                logger.error(f"完成回调失败: {e}")
    
    def _user_progress_callback(self, task: SyncTask, username: str, page: int, sent: int, status: str):
        """单个用户的进度回调"""
        # 可以用于更新更详细的进度信息
        pass
    
    def stop(self):
        """停止工作线程"""
        self.running = False
        if self.current_task:
            self.current_task.cancel()


class SyncQueueManager:
    """
    同步任务队列管理器
    - 每个用户有独立的任务队列和工作线程
    - 支持任务提交、取消、查询
    - 用户之间完全隔离
    """
    
    def __init__(self):
        self._user_queues: Dict[int, queue.Queue] = {}  # 用户ID -> 任务队列
        self._user_workers: Dict[int, SyncWorker] = {}  # 用户ID -> 工作线程
        self._tasks: Dict[str, SyncTask] = {}  # 任务ID -> 任务
        self._lock = threading.Lock()
    
    def _ensure_worker(self, user_id: int):
        """确保用户有对应的工作线程"""
        with self._lock:
            if user_id not in self._user_queues:
                self._user_queues[user_id] = queue.Queue()
                worker = SyncWorker(user_id, self._user_queues[user_id])
                worker.start()
                self._user_workers[user_id] = worker
                logger.info(f"为用户 {user_id} 创建了工作线程")
    
    def submit_task(self, task: SyncTask) -> str:
        """
        提交同步任务
        立即返回任务ID，任务在后台执行
        """
        user_id = task.telegram_user_id
        self._ensure_worker(user_id)
        
        # 保存任务到数据库
        db.create_sync_task(
            task_id=task.task_id,
            telegram_user_id=user_id,
            group_id=task.group_id,
            usernames=task.usernames
        )
        
        # 添加到队列
        self._tasks[task.task_id] = task
        self._user_queues[user_id].put(task)
        
        logger.info(f"任务 {task.task_id} 已提交到用户 {user_id} 的队列")
        return task.task_id
    
    def cancel_task(self, task_id: str) -> bool:
        """取消任务"""
        task = self._tasks.get(task_id)
        if task:
            task.cancel()
            return True
        return False
    
    def get_task(self, task_id: str) -> Optional[SyncTask]:
        """获取任务"""
        return self._tasks.get(task_id)
    
    def get_user_tasks(self, user_id: int) -> List[SyncTask]:
        """获取用户的所有任务"""
        return [t for t in self._tasks.values() if t.telegram_user_id == user_id]
    
    def get_user_active_task(self, user_id: int) -> Optional[SyncTask]:
        """获取用户当前正在执行的任务"""
        worker = self._user_workers.get(user_id)
        if worker:
            return worker.current_task
        return None
    
    def get_queue_size(self, user_id: int) -> int:
        """获取用户队列中等待的任务数"""
        q = self._user_queues.get(user_id)
        return q.qsize() if q else 0
    
    def stop_all(self):
        """停止所有工作线程"""
        for worker in self._user_workers.values():
            worker.stop()


# 全局队列管理器实例
sync_queue = SyncQueueManager()
