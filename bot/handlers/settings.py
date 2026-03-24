"""
设置相关处理器
包括 Cookies 设置和定时任务
"""
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, ConversationHandler

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from database import db
from handlers.start import send_main_menu

logger = logging.getLogger(__name__)

# 会话状态
WAITING_COOKIES = 10
WAITING_SCHEDULE_TIME = 11


async def menu_settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """设置主菜单"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    has_cookies = db.get_cookies(user_id) is not None
    
    text = "⚙️ **设置**\n"
    text += "━━━━━━━━━━━━━━━\n\n"
    
    if has_cookies:
        text += "🍪 Cookies: ✅ 已设置\n"
    else:
        text += "🍪 Cookies: ❌ 未设置\n"
    
    text += "\n选择要配置的选项："
    
    keyboard = [
        [InlineKeyboardButton("🍪 Cookie 设置", callback_data="menu_cookies")],
        [
            InlineKeyboardButton("📤 导出配置", callback_data="settings_export"),
            InlineKeyboardButton("📥 导入配置", callback_data="settings_import")
        ],
        [InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


# toggle_sensitive 和 toggle_retweets 已移除，不再过滤敏感内容和转发内容


async def menu_cookies(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Cookies 设置菜单"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    has_cookies = db.get_cookies(user_id) is not None
    
    text = "🍪 **Twitter Cookies 设置**\n\n"
    
    if has_cookies:
        text += "✅ 已设置 Cookies\n\n"
    else:
        text += "❌ 未设置 Cookies\n\n"
    
    text += "Cookies 用于访问 Twitter API，获取推文内容。\n\n"
    text += "获取方式：\n"
    text += "1. 在浏览器登录 Twitter\n"
    text += "2. 打开开发者工具 (F12)\n"
    text += "3. 在 Network 标签中找到任意请求\n"
    text += "4. 复制请求头中的 Cookie 值"
    
    keyboard = [
        [InlineKeyboardButton("📝 设置 Cookies", callback_data="set_cookies")],
    ]
    
    if has_cookies:
        keyboard.append([InlineKeyboardButton("🗑️ 清除 Cookies", callback_data="clear_cookies")])
    
    keyboard.append([InlineKeyboardButton("🔙 返回设置", callback_data="menu_settings")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def set_cookies_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """开始设置 Cookies"""
    query = update.callback_query
    await query.answer()
    
    text = "🍪 **设置 Cookies**\n\n"
    text += "请发送 Twitter Cookies 内容：\n\n"
    text += "格式示例：\n"
    text += "```\n"
    text += "auth_token:xxx\n"
    text += "ct0:xxx\n"
    text += "```"
    
    keyboard = [[InlineKeyboardButton("❌ 取消", callback_data="menu_cookies")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    
    context.user_data['waiting_for'] = 'cookies'
    return WAITING_COOKIES


async def set_cookies_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理 Cookies 输入"""
    if context.user_data.get('waiting_for') != 'cookies':
        return ConversationHandler.END
    
    cookies = update.message.text.strip()
    user_id = update.effective_user.id
    
    # 保存 Cookies
    if db.save_cookies(user_id, cookies):
        await update.message.reply_text("✅ Cookies 已保存！")
        # 自动返回主菜单
        await send_main_menu(context, update.effective_chat.id, update.effective_user.first_name)
    else:
        await update.message.reply_text("❌ 保存失败，请稍后重试。")
    
    context.user_data['waiting_for'] = None
    return ConversationHandler.END


async def clear_cookies(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """清除 Cookies"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    
    if db.save_cookies(user_id, None):
        await query.edit_message_text("✅ Cookies 已清除。")
        await send_main_menu(context, update.effective_chat.id, update.effective_user.first_name)
    else:
        await query.edit_message_text("❌ 清除失败。")


async def menu_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """定时更新菜单"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    schedule_times = db.get_schedule_times(user_id)
    daily_users = db.get_daily_update_users(user_id)
    
    text = "⏰ **定时更新设置**\n\n"
    
    if schedule_times:
        text += "**当前定时时间**：\n"
        for t in schedule_times:
            text += f"  • {t}\n"
        text += "\n"
    else:
        text += "未设置定时更新\n\n"
    
    if daily_users:
        text += f"**更新用户数**：{len(daily_users)} 个\n"
    else:
        text += "未选择更新用户\n"
    
    keyboard = [
        [InlineKeyboardButton("➕ 添加时间", callback_data="add_schedule_time")],
        [InlineKeyboardButton("👥 选择更新用户", callback_data="select_daily_users")],
    ]
    
    if schedule_times:
        keyboard.append([InlineKeyboardButton("🗑️ 清除所有定时", callback_data="clear_schedule")])
    
    keyboard.append([InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def add_schedule_time_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """添加定时时间"""
    query = update.callback_query
    await query.answer()
    
    text = "⏰ **添加定时时间**\n\n"
    text += "请输入时间（24小时制）：\n\n"
    text += "格式：`HH:MM`\n"
    text += "例如：`08:00` 或 `20:30`"
    
    keyboard = [[InlineKeyboardButton("❌ 取消", callback_data="menu_schedule")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    
    context.user_data['waiting_for'] = 'schedule_time'
    return WAITING_SCHEDULE_TIME


async def add_schedule_time_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理定时时间输入"""
    if context.user_data.get('waiting_for') != 'schedule_time':
        return ConversationHandler.END
    
    time_str = update.message.text.strip()
    user_id = update.effective_user.id
    
    # 验证时间格式
    import re
    if not re.match(r'^([01]?[0-9]|2[0-3]):[0-5][0-9]$', time_str):
        await update.message.reply_text(
            "❌ 时间格式不正确，请使用 HH:MM 格式。\n例如：08:00 或 20:30"
        )
        return WAITING_SCHEDULE_TIME
    
    # 标准化格式
    parts = time_str.split(':')
    time_str = f"{int(parts[0]):02d}:{parts[1]}"
    
    # 获取现有时间
    times = db.get_schedule_times(user_id)
    
    if time_str in times:
        await update.message.reply_text(f"❌ 时间 {time_str} 已存在。")
    else:
        times.append(time_str)
        times.sort()
        if db.save_schedule_times(user_id, times):
            await update.message.reply_text(f"✅ 已添加定时时间 {time_str}")
        else:
            await update.message.reply_text("❌ 添加失败，请稍后重试。")
    
    context.user_data['waiting_for'] = None
    return ConversationHandler.END


async def clear_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """清除所有定时"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    
    if db.save_schedule_times(user_id, []):
        await query.edit_message_text("✅ 已清除所有定时设置。")
    else:
        await query.edit_message_text("❌ 清除失败。")


async def select_daily_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """选择每日更新用户"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    users = db.get_users(user_id)
    daily_users = db.get_daily_update_users(user_id)
    
    if not users:
        text = "❌ 请先添加 Twitter 用户。"
        keyboard = [[InlineKeyboardButton("👥 添加用户", callback_data="add_user")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(text, reply_markup=reply_markup)
        return
    
    context.user_data['daily_selected'] = daily_users.copy()
    await _show_daily_user_selection(query, context, users)


async def _show_daily_user_selection(query, context, users):
    """显示每日更新用户选择"""
    selected = context.user_data.get('daily_selected', [])
    
    text = "⏰ **选择每日更新用户**\n\n"
    text += f"已选择 {len(selected)} 个用户"
    
    keyboard = []
    
    # 全选/取消
    all_usernames = [u['username'] for u in users]
    if set(selected) == set(all_usernames):
        keyboard.append([InlineKeyboardButton("☑️ 取消全选", callback_data="daily_toggle_all:off")])
    else:
        keyboard.append([InlineKeyboardButton("☐ 全选", callback_data="daily_toggle_all:on")])
    
    # 用户列表
    for user in users:
        username = user['username']
        name = user.get('user_name') or username
        is_selected = username in selected
        icon = "✅" if is_selected else "⬜"
        keyboard.append([
            InlineKeyboardButton(
                f"{icon} {name[:15]}",
                callback_data=f"daily_toggle:{username}"
            )
        ])
    
    keyboard.append([
        InlineKeyboardButton("💾 保存", callback_data="daily_save"),
        InlineKeyboardButton("🔙 返回", callback_data="menu_schedule")
    ])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def daily_toggle_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """切换每日更新用户"""
    query = update.callback_query
    await query.answer()
    
    data = query.data.split(":")
    if len(data) != 2:
        return
    
    username = data[1]
    selected = context.user_data.get('daily_selected', [])
    
    if username in selected:
        selected.remove(username)
    else:
        selected.append(username)
    
    context.user_data['daily_selected'] = selected
    
    user_id = update.effective_user.id
    users = db.get_users(user_id)
    await _show_daily_user_selection(query, context, users)


async def daily_toggle_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """全选/取消全选每日更新用户"""
    query = update.callback_query
    await query.answer()
    
    data = query.data.split(":")
    action = data[1] if len(data) > 1 else "on"
    
    user_id = update.effective_user.id
    users = db.get_users(user_id)
    
    if action == "on":
        context.user_data['daily_selected'] = [u['username'] for u in users]
    else:
        context.user_data['daily_selected'] = []
    
    await _show_daily_user_selection(query, context, users)


async def daily_save(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """保存每日更新用户"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    selected = context.user_data.get('daily_selected', [])
    
    if db.save_daily_update_users(user_id, selected):
        await query.edit_message_text(f"✅ 已保存，每日更新 {len(selected)} 个用户。")
    else:
        await query.edit_message_text("❌ 保存失败。")

# ========== 配置导入导出 ==========

WAITING_CONFIG_IMPORT = 12


async def settings_export(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """导出配置文件"""
    query = update.callback_query
    await query.answer()
    
    import json
    from datetime import datetime
    from io import BytesIO
    
    try:
        user_id = update.effective_user.id
        
        # 收集用户数据
        groups = db.get_groups(user_id)
        users = db.get_users(user_id)
        cookies = db.get_cookies(user_id)
        daily_users = db.get_daily_update_users(user_id)
        topics = db.get_all_topics(user_id)
        
        # 构建配置数据
        config_data = {
            'version': '2.0',
            'exported_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'groups': [{'group_id': g['group_id'], 'group_name': g['group_name']} for g in groups],
            'users': [{'username': u['username'], 'user_name': u['user_name']} for u in users],
            'cookies': cookies or '',
            'daily_update_users': daily_users,
            'topics': [
                {
                    'group_id': t['group_id'],
                    'username': t['username'],
                    'thread_id': t['thread_id'],
                    'user_name': t.get('user_name', ''),
                    'last_tweet_time': t.get('last_tweet_time', '')
                } for t in topics
            ]
        }
        
        # 生成 JSON
        config_json = json.dumps(config_data, ensure_ascii=False, indent=2)
        
        # 发送文件
        file_bytes = BytesIO(config_json.encode('utf-8'))
        file_bytes.name = 'twitter_bot_config.json'
        
        # 先快速回复，避免超时
        keyboard = [[InlineKeyboardButton("🔙 返回", callback_data="menu_settings")]]
        await query.edit_message_text(
            "⏳ 正在导出配置...",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        # 发送文件
        await context.bot.send_document(
            chat_id=update.effective_chat.id,
            document=file_bytes,
            caption="📤 **配置已导出**\n\n保存此文件以便后续导入恢复配置。",
            parse_mode='Markdown'
        )
        
        # 更新消息
        await query.edit_message_text(
            "✅ 配置导出成功！\n\n配置文件已发送，请查收。",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
    except Exception as e:
        logger.error(f"导出配置失败: {e}")
        keyboard = [[InlineKeyboardButton("🔙 返回", callback_data="menu_settings")]]
        try:
            await query.edit_message_text(
                f"❌ 导出失败: {str(e)[:100]}",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except:
            pass  # 忽略编辑失败


async def settings_import_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """开始导入配置"""
    query = update.callback_query
    await query.answer()
    
    text = "📥 **导入配置**\n\n"
    text += "请发送之前导出的配置文件 (twitter_bot_config.json)\n\n"
    text += "⚠️ **注意**: 导入将覆盖当前配置"
    
    keyboard = [[InlineKeyboardButton("❌ 取消", callback_data="menu_settings")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    
    context.user_data['waiting_for'] = 'config_import'
    return WAITING_CONFIG_IMPORT


async def settings_import_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理导入的配置文件"""
    if context.user_data.get('waiting_for') != 'config_import':
        return ConversationHandler.END
    
    import json
    
    if not update.message.document:
        await update.message.reply_text("❌ 请发送配置文件 (.json)")
        return WAITING_CONFIG_IMPORT
    
    try:
        # 下载文件
        file = await context.bot.get_file(update.message.document.file_id)
        file_bytes = await file.download_as_bytearray()
        
        # 解析 JSON
        config_data = json.loads(file_bytes.decode('utf-8'))
        
        # 验证格式
        if 'version' not in config_data:
            await update.message.reply_text("❌ 无效的配置文件格式")
            return WAITING_CONFIG_IMPORT
        
        user_id = update.effective_user.id
        
        # 导入数据
        # 导入群组
        for group in config_data.get('groups', []):
            db.add_group(user_id, group.get('group_id'), group.get('group_name', '未知'))
        
        # 导入用户
        for user in config_data.get('users', []):
            db.add_user(user_id, user.get('username'), user.get('user_name', ''))
        
        # 导入 Cookies
        if config_data.get('cookies'):
            db.save_cookies(user_id, config_data['cookies'])
        
        # 导入每时更新用户
        if config_data.get('daily_update_users'):
            db.save_daily_update_users(user_id, config_data['daily_update_users'])
        
        # 导入话题绑定
        topics_count = 0
        for topic in config_data.get('topics', []):
            group_id = topic.get('group_id')
            username = topic.get('username')
            thread_id = topic.get('thread_id')
            user_name = topic.get('user_name', '')
            if group_id and username and thread_id:
                db.save_topic(user_id, group_id, username, thread_id, user_name)
                # 恢复最后推文时间
                if topic.get('last_tweet_time'):
                    db.update_last_tweet_time(user_id, group_id, username, topic['last_tweet_time'])
                topics_count += 1
        
        cookie_status = "✅" if config_data.get('cookies') else "❌"
        await update.message.reply_text(
            "✅ **配置导入成功!**\n\n"
            f"群组: {len(config_data.get('groups', []))} 个\n"
            f"用户: {len(config_data.get('users', []))} 个\n"
            f"话题绑定: {topics_count} 个\n"
            f"每时更新: {len(config_data.get('daily_update_users', []))} 个\n"
            f"Cookie: {cookie_status}",
            parse_mode='Markdown'
        )
        
        context.user_data['waiting_for'] = None
        return ConversationHandler.END
        
    except json.JSONDecodeError:
        await update.message.reply_text("❌ JSON 格式错误，请检查文件")
        return WAITING_CONFIG_IMPORT
    except Exception as e:
        await update.message.reply_text(f"❌ 导入失败: {str(e)[:100]}")
        return WAITING_CONFIG_IMPORT
