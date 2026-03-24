"""
全量同步处理器 - 改进版
参考旧版逻辑优化：
1. 点击全量同步直接进入选择流程
2. 单群组自动跳过选择
3. 实时显示同步进度
4. 同步时显示停止按钮
5. 使用后台线程不阻塞机器人
"""
import logging
import asyncio
import threading
import uuid
from datetime import timezone, timedelta
from email.utils import parsedate_to_datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from database import db
from sync import TwitterAPI
from handlers.start import subscription_required

logger = logging.getLogger(__name__)

# 全局存储：用户正在进行的同步任务
active_syncs = {}  # user_id -> {"stop_flag": threading.Event, "message": Message, "status": dict}


def _format_bytes(size):
    """格式化字节数为可读格式"""
    for unit in ['B', 'KB', 'MB', 'GB']:
        if abs(size) < 1024.0:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"


def _format_progress_time(twitter_time):
    """将推文时间格式化为北京时间，便于在进度里显示"""
    if not twitter_time:
        return ""

    try:
        dt = parsedate_to_datetime(twitter_time)
        beijing_tz = timezone(timedelta(hours=8))
        return dt.astimezone(beijing_tz).strftime("%m-%d %H:%M")
    except Exception:
        return twitter_time


def _build_progress_time_range(info):
    """构建当前页推文时间范围文案"""
    latest_time = _format_progress_time(info.get("fetch_latest_time"))
    oldest_time = _format_progress_time(info.get("fetch_oldest_time"))

    if latest_time and oldest_time and latest_time != oldest_time:
        return f"{latest_time} ~ {oldest_time}"
    return latest_time or oldest_time


def _build_running_sync_keyboard(include_main_menu=False):
    keyboard = [[InlineKeyboardButton("⏹️ 结束同步", callback_data="sync_stop")]]
    if include_main_menu:
        keyboard.append([InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")])
    return InlineKeyboardMarkup(keyboard)


def _build_initial_sync_text(group_name, usernames):
    return (
        f"📥 **同步进行中**\n"
        f"━━━━━━━━\n"
        f"📌 群组: {group_name}\n"
        f"👤 用户: 0/{len(usernames)}\n"
        f"━━━━━━━━\n\n"
        f"⏳ 准备开始..."
    )


async def _launch_sync_worker(context, user_id, group_id, group_name, usernames, content_type,
                              max_tweets, message, sync_mode='full', failed_batch_id=None,
                              max_tweets_map=None):
    stop_flag = threading.Event()
    batch_id = failed_batch_id or uuid.uuid4().hex

    active_syncs[user_id] = {
        "stop_flag": stop_flag,
        "message": message,
        "status": {"text": "准备中...", "progress": 0, "total": len(usernames)},
        "control_action": None,
        "resume_data": {
            "group_id": group_id,
            "group_name": group_name,
            "usernames": list(usernames),
            "content_type": content_type,
            "max_tweets": max_tweets,
            "max_tweets_map": dict(max_tweets_map or {}),
            "failed_batch_id": batch_id,
        }
    }

    loop = asyncio.get_running_loop()

    def run_sync():
        print("[DEBUG] 准备启动后台线程...", flush=True)
        try:
            logger.info("后台线程函数启动...")
            _execute_sync_blocking(
                context.bot, loop, user_id, group_id, group_name, usernames,
                content_type, max_tweets, message, stop_flag, sync_mode,
                failed_batch_id=batch_id,
                max_tweets_map=max_tweets_map,
            )
        except Exception as e:
            print(f"[DEBUG] 后台线程异常: {e}", flush=True)
            logger.error(f"后台线程异常: {e}")
            import traceback
            logger.error(traceback.format_exc())

    thread = threading.Thread(target=run_sync, daemon=True)
    thread.start()
    print(f"[DEBUG] 线程已启动: {thread.name}, alive={thread.is_alive()}", flush=True)


@subscription_required
async def menu_sync(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """同步菜单 - 显示全量同步和继续同步选项"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    
    # 检查是否有正在进行的同步
    if user_id in active_syncs:
        sync_info = active_syncs[user_id]
        text = (
            "🔄 **同步进行中**\n\n"
            f"📊 状态: {sync_info.get('status', {}).get('text', '同步中...')}\n\n"
            "点击下方按钮结束同步"
        )
        reply_markup = _build_running_sync_keyboard(include_main_menu=True)
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
        return
    
    # 检查群组
    groups = db.get_groups(user_id)
    
    if not groups:
        text = "❌ 请先添加群组再进行同步。"
        keyboard = [[InlineKeyboardButton("📁 添加群组", callback_data="add_group")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(text, reply_markup=reply_markup)
        return
    
    # 检查用户
    users = db.get_users(user_id)
    if not users:
        text = "❌ 请先添加 Twitter 用户再进行同步。"
        keyboard = [[InlineKeyboardButton("👥 添加用户", callback_data="add_user")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(text, reply_markup=reply_markup)
        return
    
    # 显示同步类型选择
    text = (
        "📥 **同步菜单**\n"
        "━━━━━━━━━━━━━━━\n\n"
        "📥 **全量同步** - 从最新推文开始同步\n"
        "⏩ **继续同步** - 从上次中断处继续\n"
    )
    
    keyboard = [
        [InlineKeyboardButton("📥 全量同步", callback_data="sync_type:full")],
        [InlineKeyboardButton("⏩ 继续同步", callback_data="sync_type:continue")],
        [InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def select_sync_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """选择同步类型后进入群组选择"""
    query = update.callback_query
    await query.answer()
    
    sync_type = query.data.split(':')[1]  # full 或 continue
    context.user_data['sync_mode'] = sync_type  # 保存同步模式
    
    user_id = update.effective_user.id
    groups = db.get_groups(user_id)
    users = db.get_users(user_id)
    
    # 单群组：自动选择，直接进入用户选择
    if len(groups) == 1:
        context.user_data['sync_group_id'] = groups[0]['group_id']
        context.user_data['sync_group_name'] = groups[0]['group_name']
        context.user_data['sync_selected_users'] = []
        await _show_user_selection(query, context, users, groups[0]['group_name'])
        return
    
    # 多群组：显示选择界面
    sync_name = "全量同步" if sync_type == 'full' else "继续同步"
    text = f"📥 **{sync_name}**\n\n选择目标群组："
    keyboard = []
    for group in groups:
        keyboard.append([InlineKeyboardButton(
            group['group_name'],
            callback_data=f"sync_group:{group['group_id']}"
        )])
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="menu_sync")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def select_sync_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """选择同步群组后进入用户选择"""
    query = update.callback_query
    await query.answer()
    
    group_id = query.data.split(':')[1]
    user_id = update.effective_user.id
    
    group = db.get_group_by_id(user_id, group_id)
    if not group:
        await query.answer("群组不存在", show_alert=True)
        return
    
    context.user_data['sync_group_id'] = group_id
    context.user_data['sync_group_name'] = group['group_name']
    context.user_data['sync_selected_users'] = []
    
    users = db.get_users(user_id)
    await _show_user_selection(query, context, users, group['group_name'])


async def _show_user_selection(query, context, users, group_name):
    """显示用户选择界面"""
    selected = context.user_data.get('sync_selected_users', [])
    
    text = (
        f"📥 **全量同步**\n"
        f"━━━━━━━━━━━━━━━\n"
        f"📍 群组: {group_name}\n"
        f"━━━━━━━━━━━━━━━\n\n"
        f"选择用户 (已选 {len(selected)}/{len(users)})\n"
        f"点击切换选择状态"
    )
    
    keyboard = []
    
    # 全选/取消全选
    all_usernames = [u['username'] for u in users]
    all_selected = set(selected) == set(all_usernames)
    keyboard.append([InlineKeyboardButton(
        "☑️ 取消全选" if all_selected else "✅ 全选",
        callback_data="sync_toggle_all"
    )])
    
    # 用户按钮 - 两列布局
    row = []
    for user in users:
        is_selected = user['username'] in selected
        btn_text = f"{'✅' if is_selected else '⬜'} {user['user_name'][:12] if user.get('user_name') else user['username'][:12]}"
        row.append(InlineKeyboardButton(btn_text, callback_data=f"sync_toggle:{user['username']}"))
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
    
    # 确认按钮（始终显示）
    keyboard.append([InlineKeyboardButton(
        f"▶️ 开始同步 ({len(selected)}个用户)",
        callback_data="sync_confirm_users"
    )])
    keyboard.append([InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def sync_toggle_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """切换用户选择"""
    query = update.callback_query
    await query.answer()
    
    username = query.data.split(':')[1]
    selected = context.user_data.get('sync_selected_users', [])
    
    if username in selected:
        selected.remove(username)
    else:
        selected.append(username)
    
    context.user_data['sync_selected_users'] = selected
    
    user_id = update.effective_user.id
    users = db.get_users(user_id)
    group_name = context.user_data.get('sync_group_name', '')
    await _show_user_selection(query, context, users, group_name)


async def sync_toggle_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """全选/取消全选"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    users = db.get_users(user_id)
    selected = context.user_data.get('sync_selected_users', [])
    
    if len(selected) == len(users):
        context.user_data['sync_selected_users'] = []
    else:
        context.user_data['sync_selected_users'] = [u['username'] for u in users]
    
    group_name = context.user_data.get('sync_group_name', '')
    await _show_user_selection(query, context, users, group_name)


async def sync_confirm_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """确认用户选择，进入内容类型选择"""
    query = update.callback_query
    await query.answer()
    
    selected = context.user_data.get('sync_selected_users', [])
    if not selected:
        await query.answer("请至少选择一个用户", show_alert=True)
        return
    
    user_id = update.effective_user.id
    group_id = context.user_data.get('sync_group_id', '')
    group_name = context.user_data.get('sync_group_name', '')
    sync_mode = context.user_data.get('sync_mode', 'full')
    
    # 继续同步模式：检查用户是否有同步记录
    if sync_mode == 'continue':
        no_record_users = []
        for username in selected:
            position = db.get_sync_position(user_id, group_id, username)
            if not position:
                no_record_users.append(username)
        
        if no_record_users:
            # 有未同步的用户
            user_list = ", ".join([f"@{u}" for u in no_record_users[:5]])
            if len(no_record_users) > 5:
                user_list += f" 等{len(no_record_users)}人"
            
            text = (
                "⚠️ **无法继续同步**\n\n"
                f"以下用户尚未进行过全量同步：\n{user_list}\n\n"
                "请先使用 **全量同步** 为这些用户同步历史推文。"
            )
            keyboard = [
                [InlineKeyboardButton("📥 返回全量同步", callback_data="sync_type:full")],
                [InlineKeyboardButton("🔙 返回选择用户", callback_data="sync_back_users")]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
            return
    
    # 构建用户列表
    user_list = ""
    for username in selected[:5]:
        user_list += f"\n  • @{username}"
    if len(selected) > 5:
        user_list += f"\n  _... 还有 {len(selected) - 5} 个_"
    
    sync_name = "继续同步" if sync_mode == 'continue' else "全量同步"
    text = (
        f"📥 **{sync_name}**\n"
        f"━━━━━━━━━━━━━━━\n"
        f"📍 群组: {group_name}\n"
        f"👥 用户: {len(selected)} 个{user_list}\n"
        f"━━━━━━━━━━━━━━━\n\n"
        f"📋 **选择内容类型**\n\n"
        f"📄 所有内容 - 同步图片和视频\n"
        f"🎬 仅视频 - 只同步视频推文"
    )
    
    keyboard = [
        [
            InlineKeyboardButton("📄 所有内容", callback_data="sync_content:all"),
            InlineKeyboardButton("🎬 仅视频", callback_data="sync_content:video")
        ],
        [InlineKeyboardButton("🔙 返回选择用户", callback_data="sync_back_users")]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def sync_back_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """返回用户选择"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    users = db.get_users(user_id)
    group_name = context.user_data.get('sync_group_name', '')
    await _show_user_selection(query, context, users, group_name)


async def select_sync_content(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """选择内容类型后，选择数量"""
    query = update.callback_query
    await query.answer()
    
    content_type = query.data.split(':')[1]
    context.user_data['sync_content_type'] = content_type
    
    group_name = context.user_data.get('sync_group_name', '')
    selected = context.user_data.get('sync_selected_users', [])
    content_text = '📄 所有内容' if content_type == 'all' else '🎬 仅视频'
    
    text = (
        f"📥 **全量同步**\n"
        f"━━━━━━━━━━━━━━━\n"
        f"📍 群组: {group_name}\n"
        f"👥 用户: {len(selected)} 个\n"
        f"📋 类型: {content_text}\n"
        f"━━━━━━━━━━━━━━━\n\n"
        f"🔢 **选择同步数量**\n\n"
        f"📥 全部 - 同步所有历史推文\n"
        f"📝 自定义 - 输入具体数量 (1-3200)"
    )
    
    keyboard = [
        [
            InlineKeyboardButton("📥 全部", callback_data="sync_count:all"),
            InlineKeyboardButton("📝 自定义", callback_data="sync_count:custom")
        ],
        [InlineKeyboardButton("🔙 返回", callback_data="sync_confirm_users")]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def select_sync_count(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """选择数量后开始同步"""
    query = update.callback_query
    await query.answer()
    
    count_type = query.data.split(':')[1]
    
    if count_type == "custom":
        text = (
            "📝 **自定义数量**\n\n"
            "请输入要同步的推文数量 (1-3200)："
        )
        keyboard = [[InlineKeyboardButton("❌ 取消", callback_data="main_menu")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
        context.user_data['waiting_for'] = 'sync_count'
        return
    
    max_tweets = None  # 全部
    await start_sync_task(update, context, max_tweets)


async def sync_count_custom_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理自定义数量输入"""
    if context.user_data.get('waiting_for') != 'sync_count':
        return
    
    try:
        count = int(update.message.text.strip())
        if count < 1 or count > 3200:
            await update.message.reply_text("❌ 数量必须在 1-3200 之间")
            return
    except ValueError:
        await update.message.reply_text("❌ 请输入有效的数字")
        return
    
    context.user_data['waiting_for'] = None
    
    user_id = update.effective_user.id
    group_id = context.user_data.get('sync_group_id')
    group_name = context.user_data.get('sync_group_name', '')
    usernames = context.user_data.get('sync_selected_users', [])
    content_type = context.user_data.get('sync_content_type', 'all')
    sync_mode = context.user_data.get('sync_mode', 'full')  # 获取同步模式
    
    if not group_id or not usernames:
        await update.message.reply_text("❌ 同步参数不完整，请重新选择。")
        return
    
    progress_text = _build_initial_sync_text(group_name, usernames)
    reply_markup = _build_running_sync_keyboard()
    
    message = await update.message.reply_text(progress_text, reply_markup=reply_markup, parse_mode="Markdown")
    
    # 清理用户数据
    context.user_data['sync_selected_users'] = []
    context.user_data['sync_group_id'] = None
    
    await _launch_sync_worker(
        context, user_id, group_id, group_name, usernames,
        content_type, count, message, sync_mode=sync_mode
    )
    
    logger.info(f"同步任务已启动: 用户={user_id}, 群组={group_name}, 用户数={len(usernames)}, 数量={count}, 模式={sync_mode}")


async def start_sync_task(update: Update, context: ContextTypes.DEFAULT_TYPE, max_tweets):
    """开始同步任务 - 后台线程执行"""
    query = update.callback_query
    if hasattr(query, 'answer'):
        await query.answer()
    
    user_id = update.effective_user.id
    group_id = context.user_data.get('sync_group_id')
    group_name = context.user_data.get('sync_group_name', '')
    usernames = context.user_data.get('sync_selected_users', [])
    content_type = context.user_data.get('sync_content_type', 'all')
    
    if not group_id or not usernames:
        if hasattr(query, 'edit_message_text'):
            await query.edit_message_text("❌ 同步参数不完整，请重新选择。")
        else:
            await query.message.reply_text("❌ 同步参数不完整，请重新选择。")
        return
    
    # 发送初始进度消息（带停止按钮）
    progress_text = _build_initial_sync_text(group_name, usernames)
    reply_markup = _build_running_sync_keyboard()
    
    if hasattr(query, 'edit_message_text'):
        message = await query.edit_message_text(progress_text, reply_markup=reply_markup, parse_mode="Markdown")
    else:
        message = await query.message.reply_text(progress_text, reply_markup=reply_markup, parse_mode="Markdown")
    
    # 清理用户数据
    context.user_data['sync_selected_users'] = []
    context.user_data['sync_group_id'] = None
    sync_mode = context.user_data.get('sync_mode', 'full')
    await _launch_sync_worker(
        context, user_id, group_id, group_name, usernames,
        content_type, max_tweets, message, sync_mode=sync_mode
    )
    
    logger.info(f"同步任务已启动: 用户={user_id}, 群组={group_name}, 用户数={len(usernames)}")


def _execute_sync_blocking(bot, loop, user_id, group_id, group_name, usernames, content_type,
                           max_tweets, message, stop_flag, sync_mode='full',
                           failed_batch_id=None, max_tweets_map=None):
    """执行同步任务（同步函数，在后台线程中运行）- 支持3线程并行"""
    logger.info(f"后台线程开始: user_id={user_id}, group_id={group_id}, usernames={usernames}, mode={sync_mode}")
    total = len(usernames)
    video_only = content_type == 'video'
    failed_batch_id = failed_batch_id or uuid.uuid4().hex
    
    from concurrent.futures import ThreadPoolExecutor, as_completed
    import time
    
    # 记录同步前的流量
    initial_traffic = db.get_traffic_info(user_id)
    initial_used = initial_traffic.get('used', 0)
    
    try:
        completed_users = []  # 已完成的用户: [(username, sent_count, failed_count), ...]
        total_sent = 0
        active_users = {}  # 正在同步的用户: {username: progress dict}
        user_statuses = {
            username: {
                "state": "pending",
                "status_text": "等待开始",
                "fetch_latest_time": "",
                "fetch_oldest_time": "",
                "current_tweet_time": "",
                "page_current": 0,
                "page_total": 0,
                "send_current": 0,
                "send_total": 0,
                "download_current": 0,
                "download_total": 0,
                "success": 0,
                "failed": 0,
            }
            for username in usernames
        }
        completed_count = 0
        lock = threading.Lock()  # 线程锁
        
        def get_traffic_used():
            """获取本次同步使用的流量"""
            current = db.get_traffic_info(user_id)
            return current.get('used', 0) - initial_used

        def record_failed_tweet(username, user_name, tweet):
            db.save_failed_sync_tweet(
                failed_batch_id,
                user_id,
                group_id,
                username,
                user_name,
                tweet,
            )
        
        def sync_single_user(username):
            """同步单个用户（在线程池中运行）"""
            nonlocal total_sent, completed_count
            user_max_tweets = max_tweets_map.get(username, max_tweets) if max_tweets_map else max_tweets
            
            if stop_flag.is_set():
                return (username, 0, True)
            
            try:
                api = TwitterAPI(user_id)
                active_users[username] = {
                    "page_current": 0,
                    "page_total": 0,
                    "send_current": 0,
                    "send_total": 0,
                    "download_current": 0,
                    "download_total": 0,
                    "success": 0,
                    "failed": 0,
                    "status_text": "准备获取推文",
                    "fetch_latest_time": "",
                    "fetch_oldest_time": "",
                    "current_tweet_time": "",
                }
                user_statuses[username] = {
                    "state": "running",
                    "status_text": "准备获取推文",
                    "fetch_latest_time": "",
                    "fetch_oldest_time": "",
                    "current_tweet_time": "",
                    "page_current": 0,
                    "page_total": 0,
                    "send_current": 0,
                    "send_total": 0,
                    "download_current": 0,
                    "download_total": 0,
                    "success": 0,
                    "failed": 0,
                }
                
                def on_progress(page, sent, status, fetched=0, current=0, total_in_page=0, failed=0,
                                page_total=0, fetch_latest_time="", fetch_oldest_time="", current_tweet_time=""):
                    progress_info = active_users.setdefault(username, {
                        "page_current": 0,
                        "page_total": 0,
                        "send_current": 0,
                        "send_total": 0,
                        "download_current": 0,
                        "download_total": 0,
                        "success": 0,
                        "failed": 0,
                        "status_text": "准备获取推文",
                        "fetch_latest_time": "",
                        "fetch_oldest_time": "",
                        "current_tweet_time": "",
                    })
                    progress_info["page_current"] = page
                    progress_info["page_total"] = page_total
                    if status == "fetching":
                        progress_info["send_current"] = 0
                        progress_info["send_total"] = 0
                        progress_info["download_current"] = 0
                        progress_info["download_total"] = 0
                        progress_info["current_tweet_time"] = ""
                        progress_info["fetch_latest_time"] = ""
                        progress_info["fetch_oldest_time"] = ""
                        progress_info["status_text"] = "正在获取"
                    elif status == "fetched":
                        progress_info["fetch_latest_time"] = fetch_latest_time or ""
                        progress_info["fetch_oldest_time"] = fetch_oldest_time or ""
                        progress_info["status_text"] = "正在获取"
                    elif status == "downloading":
                        progress_info["download_current"] = current
                        progress_info["download_total"] = total_in_page
                        progress_info["status_text"] = "正在发送"
                    elif status == "sending":
                        progress_info["send_current"] = current
                        progress_info["send_total"] = total_in_page
                        progress_info["current_tweet_time"] = current_tweet_time or ""
                        progress_info["status_text"] = "正在发送"
                    elif status == "sent":
                        progress_info["success"] = sent
                        progress_info["status_text"] = "正在发送"
                    elif status == "failed":
                        progress_info["failed"] = failed
                        progress_info["current_tweet_time"] = current_tweet_time or progress_info.get("current_tweet_time", "")
                        progress_info["status_text"] = "正在发送"

                    if user_id in active_syncs:
                        active_syncs[user_id]["status"] = {
                            "text": f"@{username} {progress_info.get('status_text', '同步中...')}",
                            "progress": completed_count,
                            "total": total
                        }
                    user_statuses[username] = {
                        "state": "running",
                        "status_text": progress_info.get("status_text", "同步中..."),
                        "fetch_latest_time": progress_info.get("fetch_latest_time", ""),
                        "fetch_oldest_time": progress_info.get("fetch_oldest_time", ""),
                        "current_tweet_time": progress_info.get("current_tweet_time", ""),
                        "page_current": progress_info.get("page_current", 0),
                        "page_total": progress_info.get("page_total", 0),
                        "send_current": progress_info.get("send_current", 0),
                        "send_total": progress_info.get("send_total", 0),
                        "download_current": progress_info.get("download_current", 0),
                        "download_total": progress_info.get("download_total", 0),
                        "success": progress_info.get("success", 0),
                        "failed": progress_info.get("failed", 0),
                    }
                    
                    # 更新消息
                    _update_message_parallel(bot, loop, message, group_name,
                                           completed_count, total, active_users,
                                           completed_users, total_sent, traffic_used=get_traffic_used(),
                                           user_statuses=user_statuses)
                
                # 继续同步模式下获取 until_time
                until_time = None
                logger.info(f"同步模式: {sync_mode}, 用户: @{username}")
                if sync_mode == 'continue':
                    until_time = db.get_sync_position(user_id, group_id, username)
                    logger.info(f"获取到的同步位置: {until_time}")
                    if until_time:
                        logger.info(f"继续同步 @{username}，从 {until_time} 往前获取")
                    else:
                        logger.warning(f"@{username} 没有保存的同步位置")
                
                result = api.fetch_and_send_tweets(
                    group_id=group_id,
                    username=username,
                    max_tweets=user_max_tweets,
                    video_only=video_only,
                    cancel_flag=stop_flag,
                    progress_callback=on_progress,
                    until_time=until_time,
                    failed_tweet_recorder=record_failed_tweet,
                )
                
                # 处理返回的元组 (sent_count, oldest_tweet_time)
                if isinstance(result, tuple):
                    sent, oldest_time = result
                else:
                    sent, oldest_time = result, None
                
                # 保存同步位置用于继续同步
                if oldest_time:
                    db.update_sync_position(user_id, group_id, username, oldest_time)
                
                with lock:
                    failed_count = active_users.get(username, {}).get("failed", 0)
                    page_current = active_users.get(username, {}).get("page_current", 0)
                    page_total = active_users.get(username, {}).get("page_total", 0)
                    completed_users.append((username, sent, failed_count, page_current, page_total))
                    total_sent += sent
                    completed_count += 1
                    if username in active_users:
                        del active_users[username]
                if sent >= 0:
                    status_text = f"已完成，发送 {sent} 条"
                    if failed_count > 0:
                        status_text += f"，失败 {failed_count} 条"
                    user_statuses[username] = {
                        "state": "completed",
                        "status_text": status_text,
                        "fetch_latest_time": "",
                        "fetch_oldest_time": "",
                        "current_tweet_time": "",
                        "page_current": page_current,
                        "page_total": page_total,
                        "send_current": sent if sent >= 0 else 0,
                        "send_total": user_max_tweets or sent if sent >= 0 else 0,
                        "download_current": 0,
                        "download_total": 0,
                        "success": sent if sent >= 0 else 0,
                        "failed": failed_count,
                    }
                
                logger.info(f"同步 @{username} 完成，发送 {sent} 条")
                return (username, sent, False)
                
            except Exception as e:
                with lock:
                    failed_count = active_users.get(username, {}).get("failed", 0) or 1
                    page_current = active_users.get(username, {}).get("page_current", 0)
                    page_total = active_users.get(username, {}).get("page_total", 0)
                    completed_users.append((username, -1, failed_count, page_current, page_total))
                    completed_count += 1
                    if username in active_users:
                        del active_users[username]
                user_statuses[username] = {
                    "state": "failed",
                    "status_text": "同步失败",
                    "fetch_latest_time": "",
                    "fetch_oldest_time": "",
                    "current_tweet_time": "",
                    "page_current": page_current,
                    "page_total": page_total,
                    "send_current": 0,
                    "send_total": user_max_tweets or 0,
                    "download_current": 0,
                    "download_total": 0,
                    "success": 0,
                    "failed": failed_count,
                }
                logger.error(f"同步 @{username} 失败: {e}")
                return (username, -1, False)
        
        # 使用3线程并行执行
        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = {executor.submit(sync_single_user, u): u for u in usernames}
            
            for future in as_completed(futures):
                if stop_flag.is_set():
                    executor.shutdown(wait=False, cancel_futures=True)
                    break
                
                # 更新进度
                _update_message_parallel(bot, loop, message, group_name,
                                       completed_count, total, active_users,
                                       completed_users, total_sent, traffic_used=get_traffic_used(),
                                       user_statuses=user_statuses)
        
        if not stop_flag.is_set():
            # 同步完成
            failed_retry_count = db.count_failed_sync_tweets(failed_batch_id, user_id)
            _update_message_parallel(bot, loop, message, group_name,
                                   total, total, {}, completed_users, total_sent,
                                   completed=True,
                                   traffic_used=get_traffic_used(),
                                   failed_batch_id=failed_batch_id if failed_retry_count > 0 else None,
                                   failed_retry_count=failed_retry_count,
                                   user_statuses=user_statuses)
        else:
            failed_retry_count = db.count_failed_sync_tweets(failed_batch_id, user_id)
            _update_message_parallel(bot, loop, message, group_name,
                                   completed_count, total, {}, completed_users, total_sent,
                                   stopped=True,
                                   traffic_used=get_traffic_used(),
                                   failed_batch_id=failed_batch_id if failed_retry_count > 0 else None,
                                   failed_retry_count=failed_retry_count,
                                   user_statuses=user_statuses)
    
    except Exception as e:
        logger.error(f"同步任务失败: {e}")
        _update_message_sync(bot, loop, message, group_name, 0, total, f"❌ 失败: {str(e)[:50]}", stopped=True)
    
    finally:
        # 清理活动同步
        if user_id in active_syncs:
            del active_syncs[user_id]


def _update_message_parallel(bot, loop, message, group_name, progress, total, active_users, completed_users, total_sent,
                             stopped=False, completed=False, traffic_used=0,
                             failed_batch_id=None, failed_retry_count=0, user_statuses=None):
    """更新并行同步的进度消息"""
    try:
        if completed:
            title = "✅ 同步完成"
        elif stopped:
            title = "⏹️ 同步已结束"
        else:
            title = "🔄 同步进行中"

        active_status_lines = []

        status_source = user_statuses if user_statuses is not None else active_users
        status_items = list(status_source.items())

        for username, info in status_items:
            state = info.get("state", "running")
            status_text = info.get("status_text")
            if state == "completed":
                prefix = "✅"
            elif state == "failed":
                prefix = "❌"
            elif state == "pending":
                prefix = "⏳"
            else:
                prefix = "•"

            page_info = info.get("page_current", 0)
            send_current_info = info.get("send_current", 0)
            send_total_info = info.get("send_total", 0)
            download_current_info = info.get("download_current", 0)
            download_total_info = info.get("download_total", 0)
            success_info = info.get("success", 0)
            failed_info = info.get("failed", 0)

            active_status_lines.append(f"{prefix} @{username}｜{status_text or '同步中...'}")
            active_status_lines.append(
                f"  当前页数: {page_info}｜发送: {send_current_info}/{send_total_info}｜下载: {download_current_info}/{download_total_info}"
            )

            active_status_lines.append(f"  成功: {success_info}｜失败: {failed_info}")
            active_status_lines.append("")
        
        text = f"📥 **{title}**\n"
        text += f"━━━━━━━━━━━━━━━\n"
        text += f"📍 群组: {group_name}\n"
        text += f"👥 用户数: {total}\n"
        if active_status_lines:
            text += "用户进度:\n" + "\n".join(active_status_lines).rstrip() + "\n"
        if failed_retry_count > 0:
            text += f"待重试: {failed_retry_count}\n"
        if traffic_used > 0:
            text += f"📶 已用流量: {_format_bytes(traffic_used)}\n"
        text += f"━━━━━━━━━━━━━━━\n"
        
        if stopped or completed:
            keyboard = []
            if failed_batch_id and failed_retry_count > 0:
                keyboard.append([InlineKeyboardButton("🔁 重试失败推文", callback_data=f"retry_failed_sync:{failed_batch_id}")])
            keyboard.append([InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")])
        else:
            keyboard = [[InlineKeyboardButton("⏹️ 结束同步", callback_data="sync_stop")]]
        
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        # 确保事件循环仍在运行
        if loop.is_closed():
            return
        
        try:
            future = asyncio.run_coroutine_threadsafe(
                message.edit_text(text, reply_markup=reply_markup, parse_mode="Markdown"),
                loop
            )
            future.result(timeout=5)
        except Exception as e:
            pass  # 忽略消息更新失败
    except Exception as e:
        pass  # 忽略所有错误


def _update_message_sync(bot, loop, message, group_name, progress, total, status_text, stopped=False, completed=False):
    """从后台线程更新消息（同步函数）"""
    try:
        text = (
            f"📥 **{'同步完成' if completed else '同步已结束' if stopped else '同步进行中'}**\n"
            f"━━━━━━━━━━━━━━━\n"
            f"📍 群组: {group_name}\n"
            f"📊 进度: {progress}/{total}\n"
            f"━━━━━━━━━━━━━━━\n\n"
            f"{status_text}"
        )
        
        if stopped or completed:
            keyboard = [[InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")]]
        else:
            keyboard = [[InlineKeyboardButton("⏹️ 结束同步", callback_data="sync_stop")]]
        
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        # 使用 run_coroutine_threadsafe 安全地调用异步方法
        future = asyncio.run_coroutine_threadsafe(
            bot.edit_message_text(
                text,
                chat_id=message.chat_id,
                message_id=message.message_id,
                reply_markup=reply_markup,
                parse_mode="Markdown"
            ),
            loop
        )
        # 等待完成（最多5秒）
        future.result(timeout=5)
    except Exception as e:
        logger.error(f"更新进度消息失败: {e}")


def _update_message_detailed(bot, loop, message, group_name, progress, total, status_text, 
                             completed_users, total_sent, current_user=None, stopped=False, completed=False):
    """从后台线程更新消息（详细版本）"""
    try:
        title = '同步完成' if completed else '同步已结束' if stopped else '同步进行中'
        
        text = (
            f"📥 **{title}**\n"
            f"━━━━━━━━━━━━━━━\n"
            f"📍 群组: {group_name}\n"
            f"📊 进度: {progress}/{total} 用户\n"
            f"📨 已发送: {total_sent} 条推文\n"
            f"━━━━━━━━━━━━━━━\n\n"
            f"{status_text}"
        )
        
        # 添加已完成用户列表
        if completed_users:
            text += "\n\n✅ **已完成:**"
            for username, sent, failed, _, _ in completed_users[-5:]:  # 只显示最近5个
                if sent >= 0:
                    if failed > 0:
                        text += f"\n  • @{username}: {sent}条，失败{failed}条"
                    else:
                        text += f"\n  • @{username}: {sent}条"
                else:
                    text += f"\n  • @{username}: 失败"
            if len(completed_users) > 5:
                text += f"\n  _... 还有 {len(completed_users) - 5} 个_"
        
        if stopped or completed:
            keyboard = [[InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")]]
        else:
            keyboard = [[InlineKeyboardButton("⏹️ 结束同步", callback_data="sync_stop")]]
        
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        # 使用 run_coroutine_threadsafe 安全地调用异步方法
        future = asyncio.run_coroutine_threadsafe(
            bot.edit_message_text(
                text,
                chat_id=message.chat_id,
                message_id=message.message_id,
                reply_markup=reply_markup,
                parse_mode="Markdown"
            ),
            loop
        )
        future.result(timeout=5)
    except Exception as e:
        logger.error(f"更新详细进度消息失败: {e}")


def _update_retry_failed_message(bot, loop, message, group_name, progress, total,
                                 success_count, failed_count, current_username="",
                                 completed=False, stopped=False, batch_id=None, remaining_count=0):
    """更新失败推文重试进度消息。"""
    try:
        if completed:
            title = "失败推文重试完成"
        elif stopped:
            title = "失败推文重试已结束"
        else:
            title = "失败推文重试中"

        text = f"📥 **{title}**\n"
        text += "━━━━━━━━━━━━━━━\n"
        text += f"📍 群组: {group_name}\n"
        text += f"📊 进度: {progress}/{total}\n"
        text += f"成功: {success_count}\n"
        text += f"失败: {failed_count}\n"
        if current_username and not completed and not stopped:
            text += f"当前用户: @{current_username}\n"
        if completed or stopped:
            text += f"剩余待重试: {remaining_count}\n"
        text += "━━━━━━━━━━━━━━━\n"

        keyboard = []
        if (completed or stopped) and batch_id and remaining_count > 0:
            keyboard.append([InlineKeyboardButton("🔁 重试失败推文", callback_data=f"retry_failed_sync:{batch_id}")])
        if completed or stopped:
            keyboard.append([InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")])
        else:
            keyboard.append([InlineKeyboardButton("⏹️ 结束同步", callback_data="sync_stop")])

        reply_markup = InlineKeyboardMarkup(keyboard)
        if loop.is_closed():
            return

        future = asyncio.run_coroutine_threadsafe(
            message.edit_text(text, reply_markup=reply_markup, parse_mode="Markdown"),
            loop
        )
        future.result(timeout=5)
    except Exception as e:
        logger.error(f"更新失败重试进度消息失败: {e}")


def _retry_failed_tweets_blocking(bot, loop, user_id, group_id, group_name, batch_id, message, stop_flag):
    """后台重试发送失败的推文。"""
    try:
        failed_items = db.get_failed_sync_tweets(batch_id, user_id)
        total = len(failed_items)
        success_count = 0
        failed_count = 0
        api = TwitterAPI(user_id)

        for index, item in enumerate(failed_items, start=1):
            if stop_flag.is_set():
                break

            tweet = item.get("tweet")
            username = item.get("username", "")
            user_name = item.get("user_name", "") or username

            _update_retry_failed_message(
                bot, loop, message, group_name,
                index - 1, total, success_count, failed_count,
                current_username=username,
            )

            if not tweet:
                failed_count += 1
                db.increment_failed_sync_retry(item["id"])
                continue

            thread_id = api._get_or_create_topic(group_id, username, user_name)
            if thread_id is None:
                failed_count += 1
                db.increment_failed_sync_retry(item["id"])
                continue

            if api._send_tweet_with_retry(group_id, thread_id, tweet, max_attempts=3):
                success_count += 1
                db.delete_failed_sync_tweet(item["id"])
            else:
                failed_count += 1
                db.increment_failed_sync_retry(item["id"])

            _update_retry_failed_message(
                bot, loop, message, group_name,
                index, total, success_count, failed_count,
                current_username=username,
            )

        remaining_count = db.count_failed_sync_tweets(batch_id, user_id)
        _update_retry_failed_message(
            bot, loop, message, group_name,
            success_count + failed_count, total, success_count, failed_count,
            completed=not stop_flag.is_set(),
            stopped=stop_flag.is_set(),
            batch_id=batch_id,
            remaining_count=remaining_count,
        )
    finally:
        if user_id in active_syncs:
            del active_syncs[user_id]


async def retry_failed_sync(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """重试某次同步中发送失败的推文。"""
    query = update.callback_query

    user_id = update.effective_user.id
    if user_id in active_syncs:
        await query.answer("当前已有同步任务正在运行", show_alert=True)
        return

    batch_id = query.data.split(':', 1)[1]
    failed_items = db.get_failed_sync_tweets(batch_id, user_id)
    if not failed_items:
        await query.answer("没有待重试的失败推文", show_alert=True)
        return

    await query.answer("开始重试失败推文")

    group_id = failed_items[0]["group_id"]
    group = db.get_group_by_id(user_id, group_id)
    group_name = group["group_name"] if group else group_id

    text = (
        "📥 **失败推文重试中**\n"
        "━━━━━━━━━━━━━━━\n"
        f"📍 群组: {group_name}\n"
        f"📊 进度: 0/{len(failed_items)}\n"
        "成功: 0\n"
        "失败: 0\n"
        "━━━━━━━━━━━━━━━\n"
    )
    reply_markup = InlineKeyboardMarkup(
        [[InlineKeyboardButton("⏹️ 结束同步", callback_data="sync_stop")]]
    )
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")

    stop_flag = threading.Event()
    active_syncs[user_id] = {
        "stop_flag": stop_flag,
        "message": query.message,
        "status": {"text": "失败推文重试中", "progress": 0, "total": len(failed_items)}
    }

    loop = asyncio.get_running_loop()

    def run_retry():
        try:
            _retry_failed_tweets_blocking(
                context.bot,
                loop,
                user_id,
                group_id,
                group_name,
                batch_id,
                query.message,
                stop_flag,
            )
        except Exception as e:
            logger.error(f"重试失败推文后台线程异常: {e}")

    thread = threading.Thread(target=run_retry, daemon=True)
    thread.start()


async def sync_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """结束同步"""
    query = update.callback_query
    await query.answer("正在结束...")
    
    user_id = update.effective_user.id
    
    if user_id in active_syncs:
        active_syncs[user_id]['stop_flag'].set()
        
        # 立即更新消息显示已停止
        try:
            await query.edit_message_text(
                "📥 **同步已结束**\n"
                "━━━━━━━━━━━━━━━\n\n"
                "⏹️ 用户已手动结束同步",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")]
                ]),
                parse_mode="Markdown"
            )
        except:
            pass
    else:
        await query.answer("没有正在进行的同步", show_alert=True)
