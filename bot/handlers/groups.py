"""
群组管理处理器
"""
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, ConversationHandler

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from database import db
from handlers.start import send_main_menu, subscription_required

logger = logging.getLogger(__name__)

# 会话状态
WAITING_GROUP_ID = 1


@subscription_required
async def menu_groups(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """群组管理菜单"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    groups = db.get_groups(user_id)
    
    text = "📁 **群组管理**\n\n"
    
    if groups:
        text += "已添加的群组：\n"
        for i, group in enumerate(groups, 1):
            text += f"{i}. {group['group_name']} (`{group['group_id']}`)\n"
    else:
        text += "还没有添加任何群组\n"
    
    keyboard = [
        [InlineKeyboardButton("➕ 添加群组", callback_data="add_group")],
    ]
    
    # 如果有群组，添加一个删除按钮
    if groups:
        keyboard.append([InlineKeyboardButton("🗑️ 删除群组", callback_data="delete_group_menu")])
    
    keyboard.append([InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def add_group_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """开始添加群组"""
    query = update.callback_query
    await query.answer()
    
    text = "📁 **添加群组**\n\n"
    text += "请将机器人添加到目标群组，并设置为管理员。\n\n"
    text += "然后在群组中发送 `/getid` 命令获取群组 ID。\n\n"
    text += "现在请输入群组 ID（以 `-` 开头的数字）："
    
    keyboard = [[InlineKeyboardButton("❌ 取消", callback_data="menu_groups")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    
    context.user_data['waiting_for'] = 'group_id'
    return WAITING_GROUP_ID


async def add_group_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理群组ID输入"""
    if context.user_data.get('waiting_for') != 'group_id':
        return ConversationHandler.END
    
    group_id = update.message.text.strip()
    user_id = update.effective_user.id
    
    # 验证格式
    if not group_id.startswith('-') or not group_id[1:].isdigit():
        await update.message.reply_text(
            "❌ 群组 ID 格式不正确，应该是以 `-` 开头的数字。\n请重新输入："
        )
        return WAITING_GROUP_ID
    
    # 检查是否已存在
    existing = db.get_group_by_id(user_id, group_id)
    if existing:
        await update.message.reply_text(
            f"❌ 群组 `{group_id}` 已经添加过了。",
            parse_mode="Markdown"
        )
        context.user_data['waiting_for'] = None
        return ConversationHandler.END
    
    # 尝试获取群组信息
    try:
        chat = await context.bot.get_chat(int(group_id))
        group_name = chat.title or "未命名群组"
    except Exception as e:
        logger.error(f"获取群组信息失败: {e}")
        await update.message.reply_text(
            f"❌ 无法获取群组信息，请确保机器人已添加到该群组。\n错误: {e}"
        )
        context.user_data['waiting_for'] = None
        return ConversationHandler.END
    
    # 保存群组
    if db.add_group(user_id, group_id, group_name):
        await update.message.reply_text(
            f"✅ 群组添加成功！\n\n"
            f"**名称**: {group_name}\n"
            f"**ID**: `{group_id}`",
            parse_mode="Markdown"
        )
        # 自动返回主菜单
        await send_main_menu(context, update.effective_chat.id, update.effective_user.first_name)
    else:
        await update.message.reply_text("❌ 添加群组失败，请稍后重试。")
    
    context.user_data['waiting_for'] = None
    return ConversationHandler.END


async def delete_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """删除群组"""
    query = update.callback_query
    await query.answer()
    
    data = query.data.split(":")
    if len(data) != 2:
        return
    
    group_id = data[1]
    user_id = update.effective_user.id
    
    group = db.get_group_by_id(user_id, group_id)
    if not group:
        await query.edit_message_text("❌ 群组不存在。")
        return
    
    # 自动返回群组管理
    await menu_groups(update, context)


async def delete_group_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """显示删除群组选择菜单"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    groups = db.get_groups(user_id)
    
    if not groups:
        await query.answer("没有可删除的群组", show_alert=True)
        return
    
    text = "🗑️ **删除群组**\n\n选择要删除的群组："
    
    keyboard = []
    for group in groups:
        keyboard.append([
            InlineKeyboardButton(
                f"{group['group_name']}",
                callback_data=f"delete_group:{group['group_id']}"
            )
        ])
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="menu_groups")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def delete_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """删除群组 - 显示确认界面"""
    query = update.callback_query
    await query.answer()
    
    data = query.data.split(":")
    if len(data) != 2:
        return
    
    group_id = data[1]
    user_id = update.effective_user.id
    group = db.get_group_by_id(user_id, group_id)
    
    if not group:
        await query.answer("群组不存在", show_alert=True)
        return
    
    text = f"⚠️ **确认删除群组**\n\n"
    text += f"**名称**: {group['group_name']}\n"
    text += f"**ID**: `{group['group_id']}`\n\n"
    text += "删除后将无法恢复，确定要删除吗？"
    
    keyboard = [
        [
            InlineKeyboardButton("✅ 确认删除", callback_data=f"confirm_delete_group:{group_id}"),
            InlineKeyboardButton("❌ 取消", callback_data="menu_groups")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")


async def confirm_delete_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """确认删除群组"""
    query = update.callback_query
    await query.answer()
    
    data = query.data.split(":")
    if len(data) != 2:
        return
    
    group_id = data[1]
    user_id = update.effective_user.id
    
    if db.delete_group(user_id, group_id):
        await query.edit_message_text("✅ 群组已删除。")
        # 自动返回主菜单
        await send_main_menu(context, update.effective_chat.id, update.effective_user.first_name)
    else:
        await query.edit_message_text("❌ 删除失败。")
