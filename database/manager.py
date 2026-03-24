"""
SQLite 数据库管理模块
支持多用户数据隔离，线程安全
"""
import sqlite3
import os
import json
import threading
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from contextlib import contextmanager

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import DATABASE_PATH, DATA_DIR


class Database:
    """
    SQLite 数据库管理器
    使用线程本地存储确保线程安全
    """
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        # 确保数据目录存在
        DATA_DIR.mkdir(exist_ok=True)
        
        # 线程本地存储，每个线程有独立的连接
        self._local = threading.local()
        
        # 初始化数据库表
        self._init_db()
        self._initialized = True
    
    def _get_connection(self) -> sqlite3.Connection:
        """获取当前线程的数据库连接"""
        if not hasattr(self._local, 'connection') or self._local.connection is None:
            self._local.connection = sqlite3.connect(
                str(DATABASE_PATH),
                check_same_thread=False
            )
            self._local.connection.row_factory = sqlite3.Row
        return self._local.connection
    
    @contextmanager
    def get_connection(self):
        """获取数据库连接（上下文管理器）"""
        conn = self._get_connection()
        try:
            yield conn
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise e
    
    def _init_db(self):
        """初始化数据库表"""
        conn = sqlite3.connect(str(DATABASE_PATH))
        cursor = conn.cursor()
        
        # Telegram 用户表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS telegram_users (
                telegram_user_id INTEGER PRIMARY KEY,
                username TEXT,
                subscription_expires DATETIME,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # 群组表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_user_id INTEGER NOT NULL,
                group_id TEXT NOT NULL,
                group_name TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(telegram_user_id, group_id),
                FOREIGN KEY (telegram_user_id) REFERENCES telegram_users(telegram_user_id)
            )
        ''')
        
        # Twitter 用户表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS twitter_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_user_id INTEGER NOT NULL,
                username TEXT NOT NULL,
                user_name TEXT,
                twitter_user_id TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(telegram_user_id, username),
                FOREIGN KEY (telegram_user_id) REFERENCES telegram_users(telegram_user_id)
            )
        ''')
        
        # 话题映射表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS topics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_user_id INTEGER NOT NULL,
                group_id TEXT NOT NULL,
                username TEXT NOT NULL,
                thread_id INTEGER NOT NULL,
                user_name TEXT,
                last_tweet_time TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(telegram_user_id, group_id, username),
                FOREIGN KEY (telegram_user_id) REFERENCES telegram_users(telegram_user_id)
            )
        ''')
        
        # 用户配置表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS user_config (
                telegram_user_id INTEGER PRIMARY KEY,
                cookies TEXT,
                schedule_times TEXT,
                daily_update_users TEXT,
                FOREIGN KEY (telegram_user_id) REFERENCES telegram_users(telegram_user_id)
            )
        ''')
        
        # 同步任务表（新增：用于追踪后台任务）
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS sync_tasks (
                id TEXT PRIMARY KEY,
                telegram_user_id INTEGER NOT NULL,
                group_id TEXT NOT NULL,
                usernames TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                progress INTEGER DEFAULT 0,
                total INTEGER DEFAULT 0,
                error TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (telegram_user_id) REFERENCES telegram_users(telegram_user_id)
            )
        ''')

        # 失败推文重试记录表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS failed_sync_tweets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id TEXT NOT NULL,
                telegram_user_id INTEGER NOT NULL,
                group_id TEXT NOT NULL,
                username TEXT NOT NULL,
                user_name TEXT,
                tweet_id TEXT NOT NULL,
                tweet_json TEXT NOT NULL,
                retry_count INTEGER DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(batch_id, username, tweet_id),
                FOREIGN KEY (telegram_user_id) REFERENCES telegram_users(telegram_user_id)
            )
        ''')
        
        # 系统配置表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS system_config (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        ''')
        
        # 支付订单表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS payment_orders (
                order_id TEXT PRIMARY KEY,
                telegram_user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                days INTEGER NOT NULL,
                status TEXT DEFAULT 'pending',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                completed_at DATETIME,
                FOREIGN KEY (telegram_user_id) REFERENCES telegram_users(telegram_user_id)
            )
        ''')
        
        # 用户个人设置表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS user_settings (
                telegram_user_id INTEGER NOT NULL,
                key TEXT NOT NULL,
                value TEXT,
                PRIMARY KEY (telegram_user_id, key),
                FOREIGN KEY (telegram_user_id) REFERENCES telegram_users(telegram_user_id)
            )
        ''')
        
        # 套餐表（支持多时长价格）
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS subscription_plans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                traffic_quota INTEGER NOT NULL,
                price_1m REAL DEFAULT 0,
                price_3m REAL DEFAULT 0,
                price_6m REAL DEFAULT 0,
                price_12m REAL DEFAULT 0,
                reset_price REAL DEFAULT 0,
                sort_order INTEGER DEFAULT 0,
                enabled INTEGER DEFAULT 1,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # 添加新字段到现有套餐表（如果缺少）
        for col in ['price_1m', 'price_3m', 'price_6m', 'price_12m', 'reset_price']:
            try:
                cursor.execute(f'ALTER TABLE subscription_plans ADD COLUMN {col} REAL DEFAULT 0')
            except:
                pass
        
        # 删除旧的days和price字段 - 不需要，SQLite不支持删除列
        
        # 流量重置价格配置（默认空）
        cursor.execute('''
            INSERT OR IGNORE INTO system_config (key, value) VALUES ('traffic_reset_price', '')
        ''')
        
        # 添加用户表的流量字段（如果不存在）
        try:
            cursor.execute('ALTER TABLE telegram_users ADD COLUMN traffic_quota INTEGER DEFAULT 0')
        except:
            pass  # 字段已存在
        try:
            cursor.execute('ALTER TABLE telegram_users ADD COLUMN traffic_used INTEGER DEFAULT 0')
        except:
            pass
        try:
            cursor.execute('ALTER TABLE telegram_users ADD COLUMN traffic_reset_date TEXT')
        except:
            pass
        
        # 添加支付订单表的套餐ID字段
        try:
            cursor.execute('ALTER TABLE payment_orders ADD COLUMN plan_id INTEGER')
        except:
            pass
        try:
            cursor.execute('ALTER TABLE payment_orders ADD COLUMN order_type TEXT DEFAULT "subscription"')
        except:
            pass
        
        # 添加 topics 表的继续同步字段
        try:
            cursor.execute('ALTER TABLE topics ADD COLUMN last_sync_oldest_time TEXT')
        except:
            pass
        
        conn.commit()
        conn.close()
    
    # ========== Telegram 用户相关 ==========
    
    def get_or_create_user(self, telegram_user_id: int, username: str = None) -> dict:
        """获取或创建 Telegram 用户"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT * FROM telegram_users WHERE telegram_user_id = ?',
                (telegram_user_id,)
            )
            row = cursor.fetchone()
            
            if row:
                return dict(row)
            
            # 创建新用户
            cursor.execute(
                'INSERT INTO telegram_users (telegram_user_id, username) VALUES (?, ?)',
                (telegram_user_id, username)
            )
            return {
                'telegram_user_id': telegram_user_id,
                'username': username,
                'subscription_expires': None
            }
    
    # ========== 群组相关 ==========
    
    def get_groups(self, telegram_user_id: int) -> List[dict]:
        """获取用户的所有群组"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT * FROM groups WHERE telegram_user_id = ?',
                (telegram_user_id,)
            )
            return [dict(row) for row in cursor.fetchall()]
    
    def add_group(self, telegram_user_id: int, group_id: str, group_name: str) -> bool:
        """添加群组"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    'INSERT OR REPLACE INTO groups (telegram_user_id, group_id, group_name) VALUES (?, ?, ?)',
                    (telegram_user_id, group_id, group_name)
                )
            return True
        except Exception:
            return False
    
    def get_group_by_id(self, telegram_user_id: int, group_id: str) -> Optional[dict]:
        """根据 ID 获取群组"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT * FROM groups WHERE telegram_user_id = ? AND group_id = ?',
                (telegram_user_id, group_id)
            )
            row = cursor.fetchone()
            return dict(row) if row else None
    
    def delete_group(self, telegram_user_id: int, group_id: str) -> bool:
        """删除群组"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'DELETE FROM groups WHERE telegram_user_id = ? AND group_id = ?',
                (telegram_user_id, group_id)
            )
            return cursor.rowcount > 0
    
    # ========== Twitter 用户相关 ==========
    
    def get_users(self, telegram_user_id: int) -> List[dict]:
        """获取用户关注的所有 Twitter 用户（按添加时间倒序）"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT * FROM twitter_users WHERE telegram_user_id = ? ORDER BY created_at DESC',
                (telegram_user_id,)
            )
            return [dict(row) for row in cursor.fetchall()]
    
    def add_user(self, telegram_user_id: int, username: str, user_name: str) -> bool:
        """添加 Twitter 用户"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    'INSERT OR REPLACE INTO twitter_users (telegram_user_id, username, user_name) VALUES (?, ?, ?)',
                    (telegram_user_id, username, user_name)
                )
            return True
        except Exception:
            return False
    
    def get_user_by_username(self, telegram_user_id: int, username: str) -> Optional[dict]:
        """根据用户名获取 Twitter 用户"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT * FROM twitter_users WHERE telegram_user_id = ? AND username = ?',
                (telegram_user_id, username)
            )
            row = cursor.fetchone()
            return dict(row) if row else None
    
    def delete_user(self, telegram_user_id: int, username: str) -> bool:
        """删除 Twitter 用户及其相关话题绑定"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            # 删除话题绑定
            cursor.execute(
                'DELETE FROM topics WHERE telegram_user_id = ? AND username = ?',
                (telegram_user_id, username)
            )
            # 删除用户
            cursor.execute(
                'DELETE FROM twitter_users WHERE telegram_user_id = ? AND username = ?',
                (telegram_user_id, username)
            )
            return cursor.rowcount > 0
    
    def update_user(self, telegram_user_id: int, old_username: str, 
                    new_username: str, new_user_name: str) -> bool:
        """更新 Twitter 用户信息"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                '''UPDATE twitter_users 
                   SET username = ?, user_name = ? 
                   WHERE telegram_user_id = ? AND username = ?''',
                (new_username, new_user_name, telegram_user_id, old_username)
            )
            return cursor.rowcount > 0
    
    # ========== 话题相关 ==========
    
    def get_topic(self, telegram_user_id: int, group_id: str, username: str) -> Optional[int]:
        """获取话题 ID"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT thread_id FROM topics WHERE telegram_user_id = ? AND group_id = ? AND username = ?',
                (telegram_user_id, group_id, username)
            )
            row = cursor.fetchone()
            return row['thread_id'] if row else None
    
    def save_topic(self, telegram_user_id: int, group_id: str, username: str, 
                   thread_id: int, user_name: str) -> bool:
        """保存话题映射"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    '''INSERT OR REPLACE INTO topics 
                       (telegram_user_id, group_id, username, thread_id, user_name) 
                       VALUES (?, ?, ?, ?, ?)''',
                    (telegram_user_id, group_id, username, thread_id, user_name)
                )
            return True
        except Exception:
            return False
    
    def delete_topic(self, telegram_user_id: int, group_id: str, username: str) -> bool:
        """删除话题记录"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    'DELETE FROM topics WHERE telegram_user_id = ? AND group_id = ? AND username = ?',
                    (telegram_user_id, group_id, username)
                )
            return True
        except Exception:
            return False
    
    def get_all_topics(self, telegram_user_id: int) -> List[dict]:
        """获取用户的所有话题绑定"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT * FROM topics WHERE telegram_user_id = ?',
                (telegram_user_id,)
            )
            return [dict(row) for row in cursor.fetchall()]
    
    def get_last_tweet_time(self, telegram_user_id: int, group_id: str, username: str) -> Optional[str]:
        """获取最新推文时间"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT last_tweet_time FROM topics WHERE telegram_user_id = ? AND group_id = ? AND username = ?',
                (telegram_user_id, group_id, username)
            )
            row = cursor.fetchone()
            return row['last_tweet_time'] if row else None
    
    def update_last_tweet_time(self, telegram_user_id: int, group_id: str, 
                                username: str, tweet_time: str) -> bool:
        """更新最新推文时间"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                '''UPDATE topics SET last_tweet_time = ? 
                   WHERE telegram_user_id = ? AND group_id = ? AND username = ?''',
                (tweet_time, telegram_user_id, group_id, username)
            )
            return cursor.rowcount > 0
    
    def get_sync_position(self, telegram_user_id: int, group_id: str, username: str) -> Optional[str]:
        """获取继续同步的起始位置（最老推文时间）"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT last_sync_oldest_time FROM topics WHERE telegram_user_id = ? AND group_id = ? AND username = ?',
                (telegram_user_id, group_id, username)
            )
            row = cursor.fetchone()
            return row['last_sync_oldest_time'] if row else None
    
    def update_sync_position(self, telegram_user_id: int, group_id: str, 
                             username: str, oldest_time: str) -> bool:
        """更新继续同步的起始位置"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                '''UPDATE topics SET last_sync_oldest_time = ? 
                   WHERE telegram_user_id = ? AND group_id = ? AND username = ?''',
                (oldest_time, telegram_user_id, group_id, username)
            )
            return cursor.rowcount > 0
    
    # ========== 用户配置相关 ==========
    
    def get_cookies(self, telegram_user_id: int) -> Optional[str]:
        """获取用户的 Twitter cookies"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT cookies FROM user_config WHERE telegram_user_id = ?',
                (telegram_user_id,)
            )
            row = cursor.fetchone()
            return row['cookies'] if row else None
    
    def save_cookies(self, telegram_user_id: int, cookies: str) -> bool:
        """保存用户的 Twitter cookies"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    '''INSERT OR REPLACE INTO user_config 
                       (telegram_user_id, cookies) VALUES (?, ?)
                       ON CONFLICT(telegram_user_id) DO UPDATE SET cookies = ?''',
                    (telegram_user_id, cookies, cookies)
                )
            return True
        except Exception:
            return False
    
    def get_schedule_times(self, telegram_user_id: int) -> List[str]:
        """获取用户的定时更新时间列表"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT schedule_times FROM user_config WHERE telegram_user_id = ?',
                (telegram_user_id,)
            )
            row = cursor.fetchone()
            if row and row['schedule_times']:
                try:
                    return json.loads(row['schedule_times'])
                except:
                    return []
            return []
    
    def save_schedule_times(self, telegram_user_id: int, times: List[str]) -> bool:
        """保存用户的定时更新时间列表"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                times_json = json.dumps(times)
                cursor.execute(
                    '''INSERT INTO user_config (telegram_user_id, schedule_times) VALUES (?, ?)
                       ON CONFLICT(telegram_user_id) DO UPDATE SET schedule_times = ?''',
                    (telegram_user_id, times_json, times_json)
                )
            return True
        except Exception:
            return False
    
    def get_daily_update_users(self, telegram_user_id: int) -> List[str]:
        """获取用户的每日更新用户列表"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT daily_update_users FROM user_config WHERE telegram_user_id = ?',
                (telegram_user_id,)
            )
            row = cursor.fetchone()
            if row and row['daily_update_users']:
                try:
                    return json.loads(row['daily_update_users'])
                except:
                    return []
            return []
    
    def save_daily_update_users(self, telegram_user_id: int, users: List[str]) -> bool:
        """保存用户的每日更新用户列表"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                users_json = json.dumps(users)
                cursor.execute(
                    '''INSERT INTO user_config (telegram_user_id, daily_update_users) VALUES (?, ?)
                       ON CONFLICT(telegram_user_id) DO UPDATE SET daily_update_users = ?''',
                    (telegram_user_id, users_json, users_json)
                )
            return True
        except Exception:
            return False
    
    def get_all_users_with_daily_update(self) -> List[dict]:
        """获取所有设置了每时更新的用户（用于自动更新任务）"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                '''SELECT telegram_user_id, daily_update_users 
                   FROM user_config 
                   WHERE daily_update_users IS NOT NULL AND daily_update_users != '[]' '''
            )
            results = []
            for row in cursor.fetchall():
                try:
                    daily_users = json.loads(row['daily_update_users'])
                    if daily_users:
                        results.append({
                            'telegram_user_id': row['telegram_user_id'],
                            'daily_users': daily_users
                        })
                except:
                    pass
            return results
    
    # ========== 同步任务相关（新增） ==========
    
    def create_sync_task(self, task_id: str, telegram_user_id: int, 
                         group_id: str, usernames: List[str]) -> bool:
        """创建同步任务记录"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    '''INSERT INTO sync_tasks (id, telegram_user_id, group_id, usernames)
                       VALUES (?, ?, ?, ?)''',
                    (task_id, telegram_user_id, group_id, json.dumps(usernames))
                )
            return True
        except Exception:
            return False
    
    def update_sync_task(self, task_id: str, status: str = None, 
                         progress: int = None, total: int = None, 
                         error: str = None) -> bool:
        """更新同步任务状态"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                updates = []
                params = []
                
                if status is not None:
                    updates.append('status = ?')
                    params.append(status)
                if progress is not None:
                    updates.append('progress = ?')
                    params.append(progress)
                if total is not None:
                    updates.append('total = ?')
                    params.append(total)
                if error is not None:
                    updates.append('error = ?')
                    params.append(error)
                
                updates.append('updated_at = CURRENT_TIMESTAMP')
                params.append(task_id)
                
                cursor.execute(
                    f'UPDATE sync_tasks SET {", ".join(updates)} WHERE id = ?',
                    params
                )
            return True
        except Exception:
            return False
    
    def get_sync_task(self, task_id: str) -> Optional[dict]:
        """获取同步任务"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM sync_tasks WHERE id = ?', (task_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
    
    def get_user_active_tasks(self, telegram_user_id: int) -> List[dict]:
        """获取用户的活跃任务"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                '''SELECT * FROM sync_tasks 
                   WHERE telegram_user_id = ? AND status IN ('pending', 'running')
                   ORDER BY created_at DESC''',
                (telegram_user_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def save_failed_sync_tweet(self, batch_id: str, telegram_user_id: int, group_id: str,
                               username: str, user_name: str, tweet: dict) -> bool:
        """保存发送失败的推文，供稍后重试。"""
        tweet_id = str(tweet.get('id') or '')
        if not tweet_id:
            return False

        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    '''INSERT OR REPLACE INTO failed_sync_tweets
                       (batch_id, telegram_user_id, group_id, username, user_name, tweet_id, tweet_json, retry_count)
                       VALUES (?, ?, ?, ?, ?, ?, ?, COALESCE(
                           (SELECT retry_count FROM failed_sync_tweets WHERE batch_id = ? AND username = ? AND tweet_id = ?), 0
                       ))''',
                    (
                        batch_id,
                        telegram_user_id,
                        group_id,
                        username,
                        user_name,
                        tweet_id,
                        json.dumps(tweet, ensure_ascii=False),
                        batch_id,
                        username,
                        tweet_id,
                    )
                )
            return True
        except Exception:
            return False

    def get_failed_sync_tweets(self, batch_id: str, telegram_user_id: int) -> List[dict]:
        """获取某次同步失败的推文列表。"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                '''SELECT * FROM failed_sync_tweets
                   WHERE batch_id = ? AND telegram_user_id = ?
                   ORDER BY id''',
                (batch_id, telegram_user_id)
            )
            rows = []
            for row in cursor.fetchall():
                item = dict(row)
                try:
                    item['tweet'] = json.loads(item['tweet_json'])
                except Exception:
                    item['tweet'] = None
                rows.append(item)
            return rows

    def count_failed_sync_tweets(self, batch_id: str, telegram_user_id: int) -> int:
        """统计某次同步尚未处理的失败推文数量。"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                '''SELECT COUNT(*) AS count FROM failed_sync_tweets
                   WHERE batch_id = ? AND telegram_user_id = ?''',
                (batch_id, telegram_user_id)
            )
            row = cursor.fetchone()
            return row['count'] if row else 0

    def delete_failed_sync_tweet(self, record_id: int) -> bool:
        """删除一条失败推文记录。"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('DELETE FROM failed_sync_tweets WHERE id = ?', (record_id,))
            return True
        except Exception:
            return False

    def increment_failed_sync_retry(self, record_id: int) -> bool:
        """增加失败推文重试次数。"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    '''UPDATE failed_sync_tweets
                       SET retry_count = retry_count + 1
                       WHERE id = ?''',
                    (record_id,)
                )
            return True
        except Exception:
            return False
    
    # ========== 订阅相关 ==========
    
    def check_subscription(self, telegram_user_id: int) -> bool:
        """检查用户订阅是否有效"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT subscription_expires FROM telegram_users WHERE telegram_user_id = ?',
                (telegram_user_id,)
            )
            row = cursor.fetchone()
            if row and row['subscription_expires']:
                expires = datetime.fromisoformat(row['subscription_expires'])
                return expires > datetime.now()
            return False
    
    def extend_subscription(self, telegram_user_id: int, days: int):
        """延长用户订阅，返回新的过期时间"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT subscription_expires FROM telegram_users WHERE telegram_user_id = ?',
                (telegram_user_id,)
            )
            row = cursor.fetchone()
            
            current_expires = None
            if row and row['subscription_expires']:
                current_expires = datetime.fromisoformat(row['subscription_expires'])
            
            if current_expires and current_expires > datetime.now():
                new_expires = current_expires + timedelta(days=days)
            else:
                new_expires = datetime.now() + timedelta(days=days)
            
            cursor.execute(
                'UPDATE telegram_users SET subscription_expires = ? WHERE telegram_user_id = ?',
                (new_expires.isoformat(), telegram_user_id)
            )
            return new_expires  # 返回新的过期时间
    
    def clear_subscription(self, telegram_user_id: int) -> bool:
        """清除用户订阅"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'UPDATE telegram_users SET subscription_expires = NULL WHERE telegram_user_id = ?',
                (telegram_user_id,)
            )
            return cursor.rowcount > 0
    
    def set_subscription_expiry(self, telegram_user_id: int, expiry: datetime) -> bool:
        """设置用户订阅过期时间"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'UPDATE telegram_users SET subscription_expires = ? WHERE telegram_user_id = ?',
                (expiry.isoformat(), telegram_user_id)
            )
            return cursor.rowcount > 0
    
    # ========== 系统配置相关 ==========
    
    def get_config(self, key: str) -> Optional[str]:
        """获取系统配置"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT value FROM system_config WHERE key = ?', (key,))
            row = cursor.fetchone()
            return row['value'] if row else None
    
    def set_config(self, key: str, value: str) -> bool:
        """设置系统配置"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    'INSERT OR REPLACE INTO system_config (key, value) VALUES (?, ?)',
                    (key, value)
                )
            return True
        except Exception:
            return False
    
    def get_user_setting(self, telegram_user_id: int, key: str, default: str = '') -> str:
        """获取用户个人设置"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT value FROM user_settings WHERE telegram_user_id = ? AND key = ?',
                (telegram_user_id, key)
            )
            row = cursor.fetchone()
            return row['value'] if row else default
    
    def set_user_setting(self, telegram_user_id: int, key: str, value: str) -> bool:
        """设置用户个人设置"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    'INSERT OR REPLACE INTO user_settings (telegram_user_id, key, value) VALUES (?, ?, ?)',
                    (telegram_user_id, key, value)
                )
            return True
        except Exception:
            return False
    
    # ========== 后台管理相关 ==========
    
    def get_all_telegram_users(self) -> List[dict]:
        """获取所有 Telegram 用户（用于后台管理）"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM telegram_users ORDER BY created_at DESC')
            return [dict(row) for row in cursor.fetchall()]
    
    def get_user_stats(self) -> dict:
        """获取用户统计数据"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            # 总用户数
            cursor.execute('SELECT COUNT(*) as count FROM telegram_users')
            total_users = cursor.fetchone()['count']
            
            # 活跃订阅用户数
            cursor.execute(
                '''SELECT COUNT(*) as count FROM telegram_users 
                   WHERE subscription_expires > datetime('now')'''
            )
            active_subscribers = cursor.fetchone()['count']
            
            # 今日收入
            cursor.execute(
                '''SELECT COALESCE(SUM(amount), 0) as total FROM payment_orders 
                   WHERE status = 'paid' AND date(completed_at) = date('now')'''
            )
            today_revenue = cursor.fetchone()['total']
            
            # 本月收入
            cursor.execute(
                '''SELECT COALESCE(SUM(amount), 0) as total FROM payment_orders 
                   WHERE status = 'paid' AND strftime('%Y-%m', completed_at) = strftime('%Y-%m', 'now')'''
            )
            month_revenue = cursor.fetchone()['total']
            
            return {
                'total_users': total_users,
                'active_subscribers': active_subscribers,
                'today_revenue': today_revenue,
                'month_revenue': month_revenue
            }
    
    # ========== 支付相关 ==========
    
    def create_payment_order(self, order_id: str, telegram_user_id: int, amount: float, days: int = 30, traffic_quota: int = None) -> bool:
        """创建支付订单"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                # 检查是否有 traffic_quota 字段
                try:
                    cursor.execute('ALTER TABLE payment_orders ADD COLUMN traffic_quota INTEGER')
                except:
                    pass
                
                cursor.execute(
                    '''INSERT INTO payment_orders (order_id, telegram_user_id, amount, days, traffic_quota)
                       VALUES (?, ?, ?, ?, ?)''',
                    (order_id, telegram_user_id, amount, days, traffic_quota)
                )
            return True
        except Exception:
            return False
    
    def get_payment_order(self, order_id: str) -> Optional[dict]:
        """获取支付订单"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM payment_orders WHERE order_id = ?', (order_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
    
    def complete_payment_order(self, order_id: str) -> bool:
        """完成支付订单"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    '''UPDATE payment_orders 
                       SET status = 'paid', completed_at = CURRENT_TIMESTAMP
                       WHERE order_id = ?''',
                    (order_id,)
                )
            return True
        except Exception:
            return False
    
    def get_subscription_info(self, telegram_user_id: int) -> dict:
        """获取用户订阅信息"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            plan_id = None
            plan_name = None
            try:
                cursor.execute(
                    'SELECT subscription_expires, plan_id FROM telegram_users WHERE telegram_user_id = ?',
                    (telegram_user_id,)
                )
            except sqlite3.OperationalError:
                cursor.execute(
                    'SELECT subscription_expires FROM telegram_users WHERE telegram_user_id = ?',
                    (telegram_user_id,)
                )
            row = cursor.fetchone()

            if row and 'plan_id' in row.keys():
                plan_id = row['plan_id']

            if plan_id:
                cursor.execute('SELECT name FROM subscription_plans WHERE id = ?', (plan_id,))
                plan_row = cursor.fetchone()
                plan_name = plan_row['name'] if plan_row else None
            
            if row and row['subscription_expires']:
                expires = datetime.fromisoformat(row['subscription_expires'])
                is_active = expires > datetime.now()
                return {
                    'is_active': is_active,
                    'expires': expires,
                    'expires_str': expires.strftime('%Y-%m-%d %H:%M'),
                    'plan_id': plan_id,
                    'plan_name': plan_name,
                }
            
            return {
                'is_active': False,
                'expires': None,
                'expires_str': None,
                'plan_id': plan_id,
                'plan_name': plan_name,
            }
    
    # ========== 套餐管理相关 ==========
    
    def get_all_plans(self, enabled_only: bool = False) -> List[dict]:
        """获取所有套餐"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if enabled_only:
                cursor.execute('SELECT * FROM subscription_plans WHERE enabled = 1 ORDER BY sort_order, id')
            else:
                cursor.execute('SELECT * FROM subscription_plans ORDER BY sort_order, id')
            return [dict(row) for row in cursor.fetchall()]
    
    def get_plan(self, plan_id: int) -> Optional[dict]:
        """获取单个套餐"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM subscription_plans WHERE id = ?', (plan_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
    
    def add_plan(self, name: str, days: int, traffic_quota: int, price: float, sort_order: int = 0) -> int:
        """添加套餐，返回新套餐ID（旧版本兼容）"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                '''INSERT INTO subscription_plans (name, traffic_quota, price_1m, sort_order) 
                   VALUES (?, ?, ?, ?)''',
                (name, traffic_quota, price, sort_order)
            )
            return cursor.lastrowid
    
    def add_plan_multi(self, name: str, traffic_quota: int, price_1m: float, price_3m: float, 
                       price_6m: float, price_12m: float, reset_price: float, sort_order: int = 0) -> int:
        """添加套餐（多时长价格），返回新套餐ID"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                '''INSERT INTO subscription_plans 
                   (name, traffic_quota, price_1m, price_3m, price_6m, price_12m, reset_price, sort_order) 
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                (name, traffic_quota, price_1m, price_3m, price_6m, price_12m, reset_price, sort_order)
            )
            return cursor.lastrowid
    
    def update_plan(self, plan_id: int, name: str, days: int, traffic_quota: int, 
                    price: float, sort_order: int, enabled: int) -> bool:
        """更新套餐（旧版本兼容）"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    '''UPDATE subscription_plans 
                       SET name = ?, traffic_quota = ?, price_1m = ?, sort_order = ?, enabled = ?
                       WHERE id = ?''',
                    (name, traffic_quota, price, sort_order, enabled, plan_id)
                )
            return True
        except Exception:
            return False
    
    def update_plan_multi(self, plan_id: int, name: str, traffic_quota: int, price_1m: float,
                          price_3m: float, price_6m: float, price_12m: float, reset_price: float,
                          sort_order: int, enabled: int) -> bool:
        """更新套餐（多时长价格）"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    '''UPDATE subscription_plans 
                       SET name = ?, traffic_quota = ?, price_1m = ?, price_3m = ?, price_6m = ?, 
                           price_12m = ?, reset_price = ?, sort_order = ?, enabled = ?
                       WHERE id = ?''',
                    (name, traffic_quota, price_1m, price_3m, price_6m, price_12m, reset_price, sort_order, enabled, plan_id)
                )
            return True
        except Exception:
            return False
    
    def delete_plan(self, plan_id: int) -> bool:
        """删除套餐"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('DELETE FROM subscription_plans WHERE id = ?', (plan_id,))
            return cursor.rowcount > 0
        except Exception:
            return False
    
    def get_plan_user_counts(self) -> dict:
        """获取每个套餐的用户数量"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            # 确保 plan_id 字段存在
            try:
                cursor.execute('SELECT plan_id FROM telegram_users LIMIT 1')
            except:
                return {}
            # 统计每个套餐的用户数
            cursor.execute('''
                SELECT plan_id, COUNT(*) as user_count 
                FROM telegram_users 
                WHERE plan_id IS NOT NULL 
                GROUP BY plan_id
            ''')
            return {row['plan_id']: row['user_count'] for row in cursor.fetchall()}
    
    # ========== 流量统计相关 ==========
    
    def get_traffic_info(self, telegram_user_id: int) -> dict:
        """获取用户流量信息"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                '''SELECT traffic_quota, traffic_used, traffic_reset_date 
                   FROM telegram_users WHERE telegram_user_id = ?''',
                (telegram_user_id,)
            )
            row = cursor.fetchone()
            
            if row:
                quota = row['traffic_quota'] or 0
                used = row['traffic_used'] or 0
                remaining = max(0, quota - used)
                return {
                    'quota': quota,
                    'used': used,
                    'remaining': remaining,
                    'reset_date': row['traffic_reset_date']
                }
            
            return {
                'quota': 0,
                'used': 0,
                'remaining': 0,
                'reset_date': None
            }
    
    def add_traffic_used(self, telegram_user_id: int, bytes_count: int) -> bool:
        """增加已使用流量"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    '''UPDATE telegram_users 
                       SET traffic_used = COALESCE(traffic_used, 0) + ?
                       WHERE telegram_user_id = ?''',
                    (bytes_count, telegram_user_id)
                )
            return True
        except Exception:
            return False
    
    def check_traffic_available(self, telegram_user_id: int) -> bool:
        """检查是否有剩余流量"""
        info = self.get_traffic_info(telegram_user_id)
        return info['remaining'] > 0
    
    def reset_traffic(self, telegram_user_id: int, quota: int = None) -> bool:
        """重置用户流量"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                if quota is not None:
                    cursor.execute(
                        '''UPDATE telegram_users 
                           SET traffic_used = 0, traffic_quota = ?, traffic_reset_date = ?
                           WHERE telegram_user_id = ?''',
                        (quota, datetime.now().isoformat(), telegram_user_id)
                    )
                else:
                    cursor.execute(
                        '''UPDATE telegram_users 
                           SET traffic_used = 0, traffic_reset_date = ?
                           WHERE telegram_user_id = ?''',
                        (datetime.now().isoformat(), telegram_user_id)
                    )
            return True
        except Exception:
            return False
    
    def set_traffic_quota(self, telegram_user_id: int, quota: int) -> bool:
        """设置用户流量配额"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    '''UPDATE telegram_users 
                       SET traffic_quota = ?, traffic_used = 0, traffic_reset_date = ?
                       WHERE telegram_user_id = ?''',
                    (quota, datetime.now().isoformat(), telegram_user_id)
                )
            return True
        except Exception:
            return False
    
    def set_user_plan(self, telegram_user_id: int, plan_id: int) -> bool:
        """设置用户套餐"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                # 先检查是否有 plan_id 字段，如果没有则添加
                try:
                    cursor.execute('ALTER TABLE telegram_users ADD COLUMN plan_id INTEGER')
                except:
                    pass
                
                cursor.execute(
                    '''UPDATE telegram_users 
                       SET plan_id = ?
                       WHERE telegram_user_id = ?''',
                    (plan_id, telegram_user_id)
                )
            return True
        except Exception:
            return False


# 全局数据库实例
db = Database()
