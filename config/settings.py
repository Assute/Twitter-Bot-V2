# Twitter Bot V2 配置文件
"""
配置管理模块
支持环境变量和默认值
"""
import os
from pathlib import Path

# 基础路径
BASE_DIR = Path(__file__).parent.parent
DATA_DIR = BASE_DIR / "data"

# 确保数据目录存在
DATA_DIR.mkdir(exist_ok=True)

# Telegram Bot Token
BOT_TOKEN = '这里填token'
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"

# Local Bot API (用于上传大文件，超过50MB)
# 从数据库获取，没有配置则使用官方 API
LOCAL_TELEGRAM_API = None  # 默认值，实际使用时动态获取

def get_local_telegram_api():
    """从数据库获取 Local Telegram API，如果未配置则返回 None（使用官方API）"""
    try:
        from database import db
        local_api = db.get_config('local_bot_api')
        if local_api:
            return f"{local_api}/bot{BOT_TOKEN}"
    except:
        pass
    return None  # 返回 None 表示使用官方 API

# Twitter API 配置
TWITTER_BEARER_TOKEN = os.getenv('TWITTER_BEARER_TOKEN', 
    'AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA')

# 数据库配置
DATABASE_PATH = DATA_DIR / "bot.db"

# 管理后台配置
ADMIN_USERNAME = os.getenv('ADMIN_USERNAME', 'admin')
ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD', 'admin123')
ADMIN_PORT = int(os.getenv('ADMIN_PORT', '5000'))

# 同步配置
MAX_WORKERS_PER_USER = 1  # 每个用户最多同时运行的同步任务数
SYNC_PAGE_SIZE = 20  # 每页获取的推文数量
SYNC_DELAY = 1.0  # 每条推文发送后的延迟（秒）
