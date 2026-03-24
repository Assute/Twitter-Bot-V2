"""
每时更新处理器
管理每时自动更新的用户列表
"""
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from database import db
from sync import sync_queue, SyncTask
from handlers.start import subscription_required

logger = logging.getLogger(__name__)


@subscription_required
async def menu_daily_update(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """每时更新菜单"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    groups = db.get_groups(user_id)
    
    if not groups:
        await query.answer("请先添加群组", show_alert=True)
        return
    
    # 获取每时更新用户列表
    daily_users = db.get_daily_update_users(user_id)
    
    text = "🔄 **每时更新**\n\n"
    
    if daily_users:
        text += f"已添加 {len(daily_users)} 个用户\n"
        # 显示用户列表
        users = db.get_users(user_id)
        user_map = {u['username']: u.get('user_name', u['username']) for u in users}
        for username in daily_users[:5]:
            name = user_map.get(username, username)
            text += f"  • {name} (@{username})\n"
        if len(daily_users) > 5:
            text += f"  ... 还有 {len(daily_users) - 5} 个\n"
    else:
        text += "暂无用户\n"
    
    text += "\n管理每时自动更新的用户"
    
    keyboard = [
        [
            InlineKeyboardButton("➕ 添加用户", callback_data="daily_add_menu"),
            InlineKeyboardButton("❌ 移除用户", callback_data="daily_remove_menu")
        ],
        [InlineKeyboardButton("▶️ 立即执行更新", callback_data="daily_run_now")],
        [InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def daily_add_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """显示可添加的用户列表（多选模式）"""
    query = update.callback_query
    if query:
        await query.answer()
    
    user_id = update.effective_user.id
    all_users = db.get_users(user_id)
    daily_users = db.get_daily_update_users(user_id)
    
    # 筛选可添加的用户
    available_users = [u for u in all_users if u['username'] not in daily_users]
    
    # 初始化已选用户列表
    if 'daily_add_selected' not in context.user_data:
        context.user_data['daily_add_selected'] = []
    
    selected = context.user_data['daily_add_selected']
    
    text = "🔄 **添加用户到每时更新**\n\n"
    
    if not available_users:
        text += "所有用户都已添加\n"
    else:
        text += f"已选 {len(selected)}/{len(available_users)} 个用户\n"
        text += "点击用户切换选择状态"
    
    keyboard = []
    
    if available_users:
        # 全选/取消全选按钮
        all_selected = len(selected) == len(available_users) and len(available_users) > 0
        keyboard.append([InlineKeyboardButton(
            "☑️ 取消全选" if all_selected else "☐ 全选",
            callback_data="daily_add_toggle_all"
        )])
        
        # 用户按钮
        for user in available_users:
            is_selected = user['username'] in selected
            icon = "✅" if is_selected else "⬜"
            name = user.get('user_name') or user['username']
            keyboard.append([InlineKeyboardButton(
                f"{icon} {name[:15]}",
                callback_data=f"daily_add_toggle:{user['username']}"
            )])
        
        # 确认添加按钮
        keyboard.append([InlineKeyboardButton(
            f"✅ 确认添加 ({len(selected)})",
            callback_data="daily_add_confirm"
        )])
    
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="menu_daily_update")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    if query:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def daily_add_toggle_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """切换单个用户选择状态"""
    query = update.callback_query
    await query.answer()
    
    username = query.data.split(':')[1]
    
    if 'daily_add_selected' not in context.user_data:
        context.user_data['daily_add_selected'] = []
    
    selected = context.user_data['daily_add_selected']
    
    if username in selected:
        selected.remove(username)
    else:
        selected.append(username)
    
    await daily_add_menu(update, context)


async def daily_add_toggle_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """全选/取消全选"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    all_users = db.get_users(user_id)
    daily_users = db.get_daily_update_users(user_id)
    available_users = [u for u in all_users if u['username'] not in daily_users]
    
    if 'daily_add_selected' not in context.user_data:
        context.user_data['daily_add_selected'] = []
    
    selected = context.user_data['daily_add_selected']
    
    if len(selected) == len(available_users):
        # 取消全选
        context.user_data['daily_add_selected'] = []
    else:
        # 全选
        context.user_data['daily_add_selected'] = [u['username'] for u in available_users]
    
    await daily_add_menu(update, context)


async def daily_add_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """确认添加选中的用户"""
    query = update.callback_query
    await query.answer()
    
    selected = context.user_data.get('daily_add_selected', [])
    
    if not selected:
        await query.answer("请至少选择一个用户", show_alert=True)
        return
    
    user_id = update.effective_user.id
    daily_users = db.get_daily_update_users(user_id)
    
    # 添加用户
    added_count = 0
    for username in selected:
        if username not in daily_users:
            daily_users.append(username)
            added_count += 1
    
    if added_count > 0:
        db.save_daily_update_users(user_id, daily_users)
        await query.answer(f"✅ 已添加 {added_count} 个用户", show_alert=True)
    else:
        await query.answer("所有用户都已在列表中", show_alert=True)
    
    # 清理选择
    context.user_data['daily_add_selected'] = []
    
    # 返回每时更新菜单
    await menu_daily_update(update, context)


async def daily_remove_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """显示可移除的用户列表"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    all_users = db.get_users(user_id)
    daily_users = db.get_daily_update_users(user_id)
    
    # 筛选已添加的用户
    added_users = [u for u in all_users if u['username'] in daily_users]
    
    text = "🔄 **移除用户**\n\n"
    
    if not added_users:
        text += "暂无已添加用户\n"
    else:
        text += f"已添加 {len(added_users)} 个用户\n"
        text += "选择要移除的用户："
    
    keyboard = []
    for user in added_users:
        name = user.get('user_name') or user['username']
        keyboard.append([InlineKeyboardButton(
            f"🗑️ {name} (@{user['username']})",
            callback_data=f"daily_remove_confirm:{user['username']}"
        )])
    
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="menu_daily_update")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def daily_remove_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """确认移除用户"""
    query = update.callback_query
    await query.answer()
    
    username = query.data.split(':')[1]
    user_id = update.effective_user.id
    user = db.get_user_by_username(user_id, username)
    user_name = user.get('user_name', username) if user else username
    
    text = f"⚠️ **确认移除**\n\n"
    text += f"确定要从每时更新中移除 {user_name} (@{username}) 吗？"
    
    keyboard = [
        [
            InlineKeyboardButton("✅ 确认移除", callback_data=f"daily_remove:{username}"),
            InlineKeyboardButton("❌ 取消", callback_data="daily_remove_menu")
        ]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def daily_remove_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """从每时更新移除用户"""
    query = update.callback_query
    await query.answer()
    
    username = query.data.split(':')[1]
    user_id = update.effective_user.id
    
    daily_users = db.get_daily_update_users(user_id)
    
    if username in daily_users:
        daily_users.remove(username)
        db.save_daily_update_users(user_id, daily_users)
        await query.answer(f"✅ 已移除 @{username}", show_alert=True)
    else:
        await query.answer("该用户不在每时更新列表中", show_alert=True)
    
    await daily_remove_menu(update, context)


async def daily_run_now(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """立即执行每时更新"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    groups = db.get_groups(user_id)
    daily_users = db.get_daily_update_users(user_id)
    
    if not daily_users:
        await query.answer("请先添加用户到每时更新列表", show_alert=True)
        return
    
    if not groups:
        await query.answer("请先添加群组", show_alert=True)
        return
    
    # 如果只有一个群组，直接开始
    if len(groups) == 1:
        group = groups[0]
        await _start_daily_sync(update, context, group['group_id'], group['group_name'], daily_users)
        return
    
    # 多群组则选择
    text = "🔄 **选择群组**\n\n"
    text += f"要将 {len(daily_users)} 个用户的更新发送到哪个群组？"
    
    keyboard = []
    for group in groups:
        keyboard.append([InlineKeyboardButton(
            group['group_name'],
            callback_data=f"daily_run_group:{group['group_id']}"
        )])
    
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="menu_daily_update")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def daily_run_group_select(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """选择群组后开始每时更新"""
    query = update.callback_query
    await query.answer()
    
    group_id = query.data.split(':')[1]
    user_id = update.effective_user.id
    
    group = db.get_group_by_id(user_id, group_id)
    if not group:
        await query.answer("群组不存在", show_alert=True)
        return
    
    daily_users = db.get_daily_update_users(user_id)
    await _start_daily_sync(update, context, group_id, group['group_name'], daily_users)


async def _start_daily_sync(update: Update, context: ContextTypes.DEFAULT_TYPE, 
                            group_id: str, group_name: str, usernames: list):
    """开始每时同步任务（检查新推文）"""
    query = update.callback_query
    user_id = update.effective_user.id
    
    # 发送初始状态消息
    text = (
        f"⏳ **正在检查新推文...**\n\n"
        f"**群组**: {group_name}\n"
        f"**用户**: {len(usernames)} 个\n\n"
        f"🔄 正在检查..."
    )
    
    message = await query.edit_message_text(text, parse_mode="Markdown")
    
    # 在后台线程执行
    import threading
    import asyncio
    import time as time_module
    from concurrent.futures import ThreadPoolExecutor, as_completed
    
    loop = asyncio.get_event_loop()
    
    def run_check():
        try:
            from sync import TwitterAPI
            
            total_sent = 0
            results = []
            active_users = {}
            completed_count = 0
            lock = threading.Lock()
            
            def update_progress():
                """更新进度消息"""
                try:
                    prog_text = (
                        f"🔄 **每时更新进行中**\n\n"
                        f"**群组**: {group_name}\n"
                        f"**进度**: {completed_count}/{len(usernames)}\n\n"
                    )
                    if active_users:
                        prog_text += "**正在检查:**\n"
                        for u, s in list(active_users.items())[:3]:
                            prog_text += f"  • @{u}: {s}\n"
                    
                    if loop.is_closed():
                        return
                    asyncio.run_coroutine_threadsafe(
                        context.bot.edit_message_text(
                            prog_text,
                            chat_id=message.chat_id,
                            message_id=message.message_id,
                            parse_mode="Markdown"
                        ),
                        loop
                    )
                except:
                    pass
            
            def check_single_user(username):
                """检查单个用户"""
                nonlocal total_sent, completed_count
                try:
                    active_users[username] = "获取中..."
                    update_progress()
                    
                    api = TwitterAPI(user_id)
                    sent = api.check_new_tweets(
                        group_id=group_id,
                        username=username
                    )
                    
                    with lock:
                        results.append((username, sent))
                        total_sent += sent
                        completed_count += 1
                        if username in active_users:
                            del active_users[username]
                    
                    logger.info(f"@{username} 发送了 {sent} 条新推文")
                    return sent
                except Exception as e:
                    with lock:
                        results.append((username, -1))
                        completed_count += 1
                        if username in active_users:
                            del active_users[username]
                    logger.error(f"检查 @{username} 新推文失败: {e}")
                    return -1
            
            # 3线程并行执行
            usernames_iter = iter(usernames)
            with ThreadPoolExecutor(max_workers=3) as executor:
                # 先启动前3个
                pending = set()
                for _ in range(min(3, len(usernames))):
                    u = next(usernames_iter, None)
                    if u:
                        pending.add(executor.submit(check_single_user, u))
                
                # 当有任务完成时，启动下一个
                while pending:
                    done, pending = pending.copy(), set()
                    import concurrent.futures
                    done_set, pending = concurrent.futures.wait(
                        done, return_when=concurrent.futures.FIRST_COMPLETED
                    )
                    
                    for _ in done_set:
                        update_progress()
                        # 启动下一个
                        next_u = next(usernames_iter, None)
                        if next_u:
                            time_module.sleep(5)
                            pending.add(executor.submit(check_single_user, next_u))
            
            # 构建结果消息
            if total_sent > 0:
                result_text = (
                    f"✅ **检查完成**\n\n"
                    f"**群组**: {group_name}\n"
                    f"**发送**: {total_sent} 条新推文\n\n"
                    f"**详细:**"
                )
                for username, sent in results:
                    if sent > 0:
                        result_text += f"\n  • @{username}: {sent}条"
                    elif sent == 0:
                        result_text += f"\n  • @{username}: 无更新"
                    else:
                        result_text += f"\n  • @{username}: 失败"
            else:
                result_text = (
                    f"✅ **检查完成**\n\n"
                    f"**群组**: {group_name}\n\n"
                    f"所有用户均无新推文"
                )
            
            # 更新消息
            if not loop.is_closed():
                asyncio.run_coroutine_threadsafe(
                    context.bot.edit_message_text(
                        result_text,
                        chat_id=message.chat_id,
                        message_id=message.message_id,
                        parse_mode="Markdown"
                    ),
                    loop
                )
        except Exception as e:
            logger.error(f"每时更新失败: {e}")
            if not loop.is_closed():
                asyncio.run_coroutine_threadsafe(
                    context.bot.edit_message_text(
                        f"❌ **检查失败**\n\n错误: {str(e)[:100]}",
                        chat_id=message.chat_id,
                        message_id=message.message_id,
                        parse_mode="Markdown"
                    ),
                    loop
                )
    
    thread = threading.Thread(target=run_check, daemon=True)
    thread.start()
    logger.info(f"每时更新任务已开始")
