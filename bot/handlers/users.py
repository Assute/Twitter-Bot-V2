"""
Twitter 用户管理处理器
"""
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, ConversationHandler

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from database import db
from sync import TwitterAPI
from handlers.start import send_main_menu, subscription_required

logger = logging.getLogger(__name__)

# 会话状态
WAITING_USERNAME = 2
WAITING_EDIT_USERNAME = 3


@subscription_required
async def menu_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """用户管理菜单"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    users = db.get_users(user_id)
    
    text = "👥 **Twitter 用户管理**\n\n"
    
    if users:
        text += "已关注的用户：\n"
        for i, user in enumerate(users, 1):
            name = user.get('user_name') or user['username']
            text += f"{i}. {name} (@{user['username']})\n"
    else:
        text += "还没有添加任何 Twitter 用户\n"
    
    keyboard = [
        [InlineKeyboardButton("➕ 添加用户", callback_data="add_user")],
    ]
    
    # 如果有用户，添加编辑和删除选项
    if users:
        keyboard.append([
            InlineKeyboardButton("✏️ 编辑用户", callback_data="select_edit_user"),
            InlineKeyboardButton("🗑️ 删除用户", callback_data="select_delete_user")
        ])
    
    keyboard.append([InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def add_user_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """开始添加用户"""
    query = update.callback_query
    await query.answer()
    
    text = "👥 **添加 Twitter 用户**\n\n"
    text += "请输入 Twitter 用户名：\n\n"
    text += "💡 支持批量添加，用空格或逗号分隔\n\n"
    text += "例如：`@elonmusk @jack` 或 `elonmusk, jack`"
    
    keyboard = [[InlineKeyboardButton("❌ 取消", callback_data="menu_users")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    
    context.user_data['waiting_for'] = 'twitter_username'
    return WAITING_USERNAME


async def add_user_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理用户名输入"""
    if context.user_data.get('waiting_for') != 'twitter_username':
        return ConversationHandler.END
    
    text = update.message.text.strip()
    user_id = update.effective_user.id
    
    # 解析用户名列表（支持 @ 分割）
    # 支持格式: "@user1 @user2" 或 "user1 @user2" 或 "user1, user2"
    usernames = []
    for part in text.replace(',', ' ').split():
        username = part.strip().lstrip('@')
        if username and username not in usernames:
            usernames.append(username)
    
    if not usernames:
        await update.message.reply_text("❌ 请输入有效的用户名")
        context.user_data['waiting_for'] = None
        return ConversationHandler.END
    
    # 检查是否设置了 Cookie
    has_cookies = db.get_cookies(user_id) is not None
    if not has_cookies:
        await update.message.reply_text(
            "❌ **请先设置 Twitter Cookie**\n\n"
            "添加用户需要 Cookie 来验证用户信息。\n\n"
            "请前往 **设置 → Cookie 设置** 添加你的 Twitter Cookie。",
            parse_mode="Markdown"
        )
        context.user_data['waiting_for'] = None
        return ConversationHandler.END
    
    # 批量添加用户
    wait_msg = await update.message.reply_text(f"⏳ 正在添加 {len(usernames)} 个用户...")
    
    success_list = []
    fail_list = []
    skip_list = []
    
    try:
        api = TwitterAPI(user_id)
        
        for username in usernames:
            # 检查是否已存在
            existing = db.get_user_by_username(user_id, username)
            if existing:
                skip_list.append(username)
                continue
            
            # 获取用户信息
            try:
                user_info = api.get_user_info(username)
                if user_info:
                    user_name = user_info.get('name', username)
                    if db.add_user(user_id, username, user_name):
                        success_list.append(f"{user_name} (@{username})")
                    else:
                        fail_list.append(username)
                else:
                    fail_list.append(username)
            except Exception as e:
                logger.error(f"获取 @{username} 信息失败: {e}")
                fail_list.append(username)
        
        # 构建结果消息
        result = "📥 **添加用户结果**\n━━━━━━━━━━━━━━━\n\n"
        
        if success_list:
            result += f"✅ **成功 ({len(success_list)})**:\n"
            for name in success_list[:10]:  # 最多显示10个
                result += f"  • {name}\n"
            if len(success_list) > 10:
                result += f"  ... 还有 {len(success_list) - 10} 个\n"
            result += "\n"
        
        if skip_list:
            result += f"⏭️ **已存在 ({len(skip_list)})**:\n"
            for name in skip_list[:5]:
                result += f"  • @{name}\n"
            result += "\n"
        
        if fail_list:
            result += f"❌ **失败 ({len(fail_list)})**:\n"
            for name in fail_list[:5]:
                result += f"  • @{name}\n"
        
        await wait_msg.edit_text(result, parse_mode="Markdown")
        
        if success_list:
            await send_main_menu(context, update.effective_chat.id, update.effective_user.first_name)
            
    except Exception as e:
        logger.error(f"批量添加用户失败: {e}")
        await wait_msg.edit_text(f"❌ 添加用户失败: {str(e)[:100]}")
    
    context.user_data['waiting_for'] = None
    return ConversationHandler.END


async def select_edit_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """选择要编辑的用户"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    users = db.get_users(user_id)
    
    if not users:
        await query.edit_message_text("❌ 没有可编辑的用户。")
        return
    
    text = "✏️ **选择要编辑的用户**"
    
    keyboard = []
    for user in users:
        name = user.get('user_name') or user['username']
        keyboard.append([
            InlineKeyboardButton(
                f"{name} (@{user['username']})",
                callback_data=f"edit_user:{user['username']}"
            )
        ])
    
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="menu_users")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def select_delete_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """选择要删除的用户"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    users = db.get_users(user_id)
    
    if not users:
        await query.edit_message_text("❌ 没有可删除的用户。")
        return
    
    text = "🗑️ **选择要删除的用户**"
    
    keyboard = []
    for user in users:
        name = user.get('user_name') or user['username']
        keyboard.append([
            InlineKeyboardButton(
                f"{name} (@{user['username']})",
                callback_data=f"delete_user:{user['username']}"
            )
        ])
    
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="menu_users")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def delete_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """删除用户确认"""
    query = update.callback_query
    await query.answer()
    
    data = query.data.split(":")
    if len(data) != 2:
        return
    
    username = data[1]
    user_id = update.effective_user.id
    
    user = db.get_user_by_username(user_id, username)
    if not user:
        await query.edit_message_text("❌ 用户不存在。")
        return
    
    user_name = user.get('user_name') or username
    
    text = f"⚠️ **确认删除用户**\n\n"
    text += f"**名称**: {user_name}\n"
    text += f"**用户名**: @{username}\n\n"
    text += "删除后将无法恢复，确定要删除吗？"
    
    keyboard = [
        [
            InlineKeyboardButton("✅ 确认删除", callback_data=f"confirm_delete_user:{username}"),
            InlineKeyboardButton("❌ 取消", callback_data="menu_users")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def confirm_delete_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """确认删除用户"""
    query = update.callback_query
    await query.answer()
    
    data = query.data.split(":")
    if len(data) != 2:
        return
    
    username = data[1]
    user_id = update.effective_user.id
    
    if db.delete_user(user_id, username):
        # 同时从每时更新列表中移除
        daily_users = db.get_daily_update_users(user_id)
        if username in daily_users:
            daily_users.remove(username)
            db.save_daily_update_users(user_id, daily_users)
        
        await query.edit_message_text(f"✅ 用户 @{username} 已删除。")
    else:
        await query.edit_message_text("❌ 删除失败。")


async def edit_user_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """开始编辑用户"""
    query = update.callback_query
    await query.answer()
    
    data = query.data.split(":")
    if len(data) != 2:
        return
    
    username = data[1]
    user_id = update.effective_user.id
    
    user = db.get_user_by_username(user_id, username)
    if not user:
        await query.edit_message_text("❌ 用户不存在。")
        return
    
    context.user_data['editing_user'] = username
    context.user_data['waiting_for'] = 'edit_username'
    
    text = f"✏️ **编辑用户**\n\n"
    text += f"当前用户名: @{username}\n\n"
    text += "请输入新的用户名（不需要 @）："
    
    keyboard = [[InlineKeyboardButton("❌ 取消", callback_data="menu_users")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    return WAITING_EDIT_USERNAME


async def edit_user_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理编辑用户名输入"""
    if context.user_data.get('waiting_for') != 'edit_username':
        return ConversationHandler.END
    
    new_username = update.message.text.strip().lstrip('@')
    old_username = context.user_data.get('editing_user')
    user_id = update.effective_user.id
    
    if not old_username:
        await update.message.reply_text("❌ 编辑会话已过期，请重新开始。")
        return ConversationHandler.END
    
    # 发送等待消息
    wait_msg = await update.message.reply_text("⏳ 正在获取用户信息...")
    
    # 获取新用户信息
    try:
        api = TwitterAPI(user_id)
        user_info = api.get_user_info(new_username)
        
        if not user_info:
            await wait_msg.edit_text(f"❌ 无法找到用户 @{new_username}。")
            context.user_data['waiting_for'] = None
            context.user_data['editing_user'] = None
            return ConversationHandler.END
        
        new_user_name = user_info.get('name', new_username)
        
        # 更新用户
        if db.update_user(user_id, old_username, new_username, new_user_name):
            await wait_msg.edit_text(
                f"✅ 用户已更新！\n\n"
                f"**旧用户名**: @{old_username}\n"
                f"**新用户名**: @{new_username}\n"
                f"**名称**: {new_user_name}",
                parse_mode="Markdown"
            )
        else:
            await wait_msg.edit_text("❌ 更新失败，请稍后重试。")
            
    except Exception as e:
        logger.error(f"更新用户失败: {e}")
        await wait_msg.edit_text(f"❌ 更新失败: {e}")
    
    context.user_data['waiting_for'] = None
    context.user_data['editing_user'] = None
    return ConversationHandler.END
