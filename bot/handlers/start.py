"""
启动命令和主菜单处理器
"""
import logging
from functools import wraps
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from database import db

logger = logging.getLogger(__name__)


def format_bytes(size):
    """格式化字节数为可读格式"""
    if size <= 0:
        return "0 B"
    elif size < 1024:
        return f"{size} B"
    elif size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    elif size < 1024 * 1024 * 1024:
        return f"{size / 1024 / 1024:.1f} MB"
    elif size < 1024 * 1024 * 1024 * 1024:
        return f"{size / 1024 / 1024 / 1024:.2f} GB"
    else:
        return f"{size / 1024 / 1024 / 1024 / 1024:.2f} TB"


def _parse_price(value):
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_non_negative_price(value):
    price = _parse_price(value)
    if price is None:
        return None
    if price < 0:
        return None
    return price


def subscription_required(func):
    """订阅检查装饰器"""
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        
        # 检查订阅状态
        if not db.check_subscription(user_id):
            # 未订阅，显示订阅提示
            text = "❌ <b>需要订阅</b>\n"
            text += "━━━━━━━━━━━━━━━\n\n"
            text += "您需要订阅后才能使用此功能\n\n"
            text += "💰 <b>选择订阅套餐</b>:\n"
            
            keyboard = []
            
            # 从套餐表获取套餐列表
            plans = db.get_all_plans(enabled_only=True)
            
            if plans:
                for plan in plans:
                    # 获取最低价格用于显示（留空不显示，填 0 表示免费）
                    raw_prices = [
                        plan.get('price_1m'),
                        plan.get('price_3m'),
                        plan.get('price_6m'),
                        plan.get('price_12m'),
                    ]
                    prices = []
                    for raw in raw_prices:
                        price = _parse_non_negative_price(raw)
                        if price is None:
                            continue
                        prices.append(price)

                    if not prices:
                        continue

                    min_price = min(prices)
                    price_text = "免费" if min_price == 0 else f"¥{min_price:g}起"
                    keyboard.append([InlineKeyboardButton(
                        f"💳 {plan['name']} ({price_text})",
                        callback_data=f"plan_{plan['id']}"
                    )])
            else:
                # 如果没有套餐，使用旧的配置方式
                prices = [
                    ('1m', '1个月', db.get_config('price_1m')),
                    ('3m', '3个月', db.get_config('price_3m')),
                    ('6m', '6个月', db.get_config('price_6m')),
                    ('12m', '1年', db.get_config('price_12m'))
                ]
                
                for key, label, price in prices:
                    if price:  # 只显示设置了价格的
                        keyboard.append([InlineKeyboardButton(f"💳 {label} ¥{price}", callback_data=f"subscribe_{key}")])
            
            keyboard.append([InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")])
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            if update.callback_query:
                await update.callback_query.answer()
                await update.callback_query.edit_message_text(text, reply_markup=reply_markup, parse_mode="HTML")
            else:
                await update.message.reply_text(text, reply_markup=reply_markup, parse_mode="HTML")
            return
        
        return await func(update, context)
    return wrapper


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """启动命令"""
    user = update.effective_user
    
    # 确保用户存在
    db.get_or_create_user(user.id, user.username)
    
    await show_main_menu(update, context)


async def get_chat_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """获取当前聊天的ID"""
    chat = update.effective_chat
    await update.message.reply_text(
        f"📍 <b>当前聊天信息</b>\n\n"
        f"名称: {chat.title or chat.first_name or '私聊'}\n"
        f"ID: <code>{chat.id}</code>\n\n"
        f"复制上方ID用于添加群组",
        parse_mode='HTML'
    )


async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """显示主菜单"""
    user = update.effective_user
    user_id = user.id
    
    # 获取订阅信息和流量信息
    subscription = db.get_subscription_info(user_id)
    traffic = db.get_traffic_info(user_id)
    
    text = f"👋 你好，{user.first_name}！\n\n"
    text += "🤖 **Twitter to Telegram Bot V2**\n\n"
    text += "这是将 Twitter 推文同步到 Telegram 群组的Bot\n\n"
    
    # 显示订阅状态
    if subscription['is_active']:
        if subscription.get('plan_name'):
            text += f"📦 当前套餐: {subscription['plan_name']}\n"
        text += f"✅ 订阅有效至: {subscription['expires_str']}\n"
        # 显示流量信息
        if traffic['quota'] > 0:
            text += f"📊 剩余流量: {format_bytes(traffic['remaining'])} / {format_bytes(traffic['quota'])}\n"
    else:
        text += "❌ 未订阅\n\n"
    
    text += "\n请选择功能："
    
    keyboard = [
        [
            InlineKeyboardButton("📁 群组管理", callback_data="menu_groups"),
            InlineKeyboardButton("👥 用户管理", callback_data="menu_users")
        ],
        [
            InlineKeyboardButton("🔄 全量同步", callback_data="menu_sync"),
            InlineKeyboardButton("⏰ 每时更新", callback_data="menu_daily_update")
        ],
        [
            InlineKeyboardButton("📊 订阅信息", callback_data="my_status"),
            InlineKeyboardButton("⚙️ 设置", callback_data="menu_settings")
        ]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    if update.callback_query:
        await update.callback_query.edit_message_text(
            text, 
            reply_markup=reply_markup,
            parse_mode="Markdown"
        )
    else:
        await update.message.reply_text(
            text, 
            reply_markup=reply_markup,
            parse_mode="Markdown"
        )


async def send_main_menu(context, chat_id: int, user_name: str = "用户"):
    """通过 chat_id 发送主菜单（用于操作完成后自动返回）"""
    text = f"👋 你好，{user_name}！\n\n"
    text += "🤖 **Twitter to Telegram Bot V2**\n\n"
    text += "这是一个将 Twitter 推文同步到 Telegram 群组的机器人。\n\n"
    text += "请选择功能："
    
    keyboard = [
        [
            InlineKeyboardButton("📁 群组管理", callback_data="menu_groups"),
            InlineKeyboardButton("👥 用户管理", callback_data="menu_users")
        ],
        [
            InlineKeyboardButton("🔄 全量同步", callback_data="menu_sync"),
            InlineKeyboardButton("⏰ 每时更新", callback_data="menu_daily_update")
        ],
        [
            InlineKeyboardButton("📊 订阅信息", callback_data="my_status"),
            InlineKeyboardButton("⚙️ 设置", callback_data="menu_settings")
        ]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await context.bot.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )


async def my_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """显示用户状态（回调方式）"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    
    # 获取用户信息
    groups = db.get_groups(user_id)
    twitter_users = db.get_users(user_id)
    subscription = db.get_subscription_info(user_id)
    traffic = db.get_traffic_info(user_id)
    
    text = "📊 <b>订阅信息</b>\n"
    text += "━━━━━━━━━━━━━━━\n\n"
    
    # 订阅状态
    if subscription['is_active']:
        text += "✅ <b>订阅状态</b>: 有效\n"
        text += f"📅 <b>有效期至</b>: {subscription['expires_str']}\n\n"
        if subscription.get('plan_name'):
            text += f"📦 <b>当前套餐</b>: {subscription['plan_name']}\n\n"
        
        # 流量信息
        if traffic['quota'] > 0:
            text += "📈 <b>流量统计</b>\n"
            text += f"   总配额: {format_bytes(traffic['quota'])}\n"
            text += f"   已使用: {format_bytes(traffic['used'])}\n"
            text += f"   剩余: {format_bytes(traffic['remaining'])}\n\n"
    else:
        text += "❌ <b>订阅状态</b>: 未订阅\n\n"
        text += "💡 订阅后可使用全部功能\n\n"
    
    text += f"<b>Telegram ID</b>: <code>{user_id}</code>\n"
    text += f"<b>已添加群组</b>: {len(groups)} 个\n"
    text += f"<b>已关注用户</b>: {len(twitter_users)} 个\n"
    
    keyboard = []
    
    # 从套餐表获取套餐列表
    plans = db.get_all_plans(enabled_only=True)
    
    if plans:
        # 步骤1：显示套餐列表
        label_prefix = "🔄 续费" if subscription['is_active'] else "💳"
        for plan in plans:
            # 获取最低价格用于显示（留空不显示，填 0 表示免费）
            raw_prices = [
                plan.get('price_1m'),
                plan.get('price_3m'),
                plan.get('price_6m'),
                plan.get('price_12m'),
            ]
            prices = []
            for raw in raw_prices:
                price = _parse_non_negative_price(raw)
                if price is None:
                    continue
                prices.append(price)

            if not prices:
                continue

            min_price = min(prices)
            price_text = "免费" if min_price == 0 else f"¥{min_price:g}起"
            keyboard.append([InlineKeyboardButton(
                f"{label_prefix} {plan['name']} ({price_text})",
                callback_data=f"plan_{plan['id']}"
            )])
    else:
        # 如果没有套餐，使用旧的配置方式
        prices = [
            ('1m', '1个月', db.get_config('price_1m')),
            ('3m', '3个月', db.get_config('price_3m')),
            ('6m', '6个月', db.get_config('price_6m')),
            ('12m', '1年', db.get_config('price_12m'))
        ]
        
        label_prefix = "🔄 续费" if subscription['is_active'] else "💳"
        for key, label, price in prices:
            if price:
                keyboard.append([InlineKeyboardButton(f"{label_prefix} {label} ¥{price}", callback_data=f"subscribe_{key}")])
    
    # 流量重置按钮（仅当有流量配额且已用完时显示）
    if subscription['is_active'] and traffic['quota'] > 0 and traffic['remaining'] <= 0:
        reset_price = db.get_config('traffic_reset_price')
        if reset_price:
            keyboard.append([InlineKeyboardButton(f"🔄 重置流量 ¥{reset_price}", callback_data="reset_traffic")])
    
    keyboard.append([InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="HTML")


async def select_duration(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """步骤2：选择时长"""
    query = update.callback_query
    await query.answer()
    
    plan_id = int(query.data.replace('plan_', ''))
    plan = db.get_plan(plan_id)
    
    if not plan:
        await query.answer("套餐不存在", show_alert=True)
        return
    
    text = f"📦 <b>{plan['name']}</b>\n"
    text += "━━━━━━━━━━━━━━━\n\n"
    text += f"📊 <b>流量配额</b>: {format_bytes(plan.get('traffic_quota') or 0)}\n\n"
    text += "请选择订阅时长："
    
    keyboard = []
    
    # 显示有价格的时长选项
    durations = [
        ('1m', '1个月', 30, plan.get('price_1m')),
        ('3m', '3个月', 90, plan.get('price_3m')),
        ('6m', '6个月', 180, plan.get('price_6m')),
        ('12m', '1年', 365, plan.get('price_12m')),
    ]
    
    for key, label, days, raw_price in durations:
        price = _parse_non_negative_price(raw_price)
        if price is None:
            continue
        price_text = "免费" if price == 0 else f"¥{price:g}"
        keyboard.append([InlineKeyboardButton(
            f"⏱ {label} - {price_text}",
            callback_data=f"duration_{plan_id}_{key}"
        )])
    
    if not keyboard:
        reply_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔙 返回", callback_data="my_status")]]
        )
        await query.edit_message_text(
            text + "\n\n⚠️ 该套餐暂未配置可用时长",
            reply_markup=reply_markup,
            parse_mode="HTML",
        )
        return
    
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="my_status")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="HTML")


async def select_payment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """步骤3：选择支付方式"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    
    # 解析 duration_planId_key 格式
    parts = query.data.replace('duration_', '').split('_')
    plan_id = int(parts[0])
    duration_key = parts[1]
    
    plan = db.get_plan(plan_id)
    if not plan:
        await query.answer("套餐不存在", show_alert=True)
        return
    
    # 获取价格和天数
    duration_map = {
        '1m': ('price_1m', '1个月', 30),
        '3m': ('price_3m', '3个月', 90),
        '6m': ('price_6m', '6个月', 180),
        '12m': ('price_12m', '1年', 365)
    }
    
    price_key, label, days = duration_map.get(duration_key, ('price_1m', '1个月', 30))
    raw_price = plan.get(price_key)
    price = _parse_price(raw_price)
    traffic_quota = plan.get('traffic_quota') or 1024*1024*1024*1024
    
    if price is None or price < 0:
        await query.answer("该时长暂不可用", show_alert=True)
        return

    if price == 0:
        db.extend_subscription(user_id, days)
        db.set_traffic_quota(user_id, traffic_quota)
        db.set_user_plan(user_id, plan_id)

        reply_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")]]
        )
        await query.edit_message_text(
            f"✅ <b>已开通订阅</b>\n\n"
            f"<b>套餐</b>: {plan['name']}\n"
            f"<b>时长</b>: {label}\n"
            f"<b>价格</b>: 免费\n"
            f"<b>流量</b>: {format_bytes(traffic_quota)}",
            reply_markup=reply_markup,
            parse_mode="HTML",
        )
        return
    
    # 生成支付链接
    try:
        import sys
        import os
        import logging
        logger = logging.getLogger(__name__)
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        from payment import create_subscription_order
        from payment.manager import YiPayClient
        
        # 调试：检查支付配置
        client = YiPayClient()
        logger.info(f"支付配置检查 - URL: {client.api_url}, PID: {client.pid}, KEY: {client.key[:4] if client.key else 'None'}...")
        logger.info(f"is_configured: {client.is_configured()}")
        
        alipay_url = create_subscription_order(user_id, price, days, 'alipay', traffic_quota=traffic_quota)
        wxpay_url = create_subscription_order(user_id, price, days, 'wxpay', traffic_quota=traffic_quota)
        logger.info(f"生成支付链接 - alipay: {alipay_url is not None}, wxpay: {wxpay_url is not None}")
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"支付链接生成失败: {e}")
        alipay_url = None
        wxpay_url = None
    
    # 显示确认页面
    text = f"💳 <b>订阅确认</b>\n"
    text += "━━━━━━━━━━━━━━━\n\n"
    text += f"<b>套餐</b>: {plan['name']}\n"
    text += f"<b>时长</b>: {label}\n"
    text += f"<b>价格</b>: ¥{price}\n"
    text += f"<b>流量</b>: {format_bytes(traffic_quota)}\n\n"
    
    keyboard = []
    if alipay_url:
        keyboard.append([InlineKeyboardButton("💙 支付宝", url=alipay_url)])
    if wxpay_url:
        keyboard.append([InlineKeyboardButton("💚 微信支付", url=wxpay_url)])
    
    if not alipay_url and not wxpay_url:
        text += "⚠️ 支付功能暂未配置，请在后台设置支付接口"
    else:
        text += "请选择支付方式："
    
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data=f"plan_{plan_id}")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="HTML")


async def my_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """显示用户状态（命令方式）"""
    user_id = update.effective_user.id
    
    # 获取用户信息
    groups = db.get_groups(user_id)
    twitter_users = db.get_users(user_id)
    has_cookies = db.get_cookies(user_id) is not None
    schedule_times = db.get_schedule_times(user_id)
    
    text = "📊 <b>我的状态</b>\n\n"
    text += f"<b>Telegram ID</b>: <code>{user_id}</code>\n"
    text += f"<b>已添加群组</b>: {len(groups)} 个\n"
    text += f"<b>已关注用户</b>: {len(twitter_users)} 个\n"
    text += f"<b>Cookies 状态</b>: {'✅ 已设置' if has_cookies else '❌ 未设置'}\n"
    text += f"<b>定时任务</b>: {len(schedule_times)} 个\n"
    
    keyboard = [[InlineKeyboardButton("🔙 返回主菜单", callback_data="main_menu")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(text, reply_markup=reply_markup, parse_mode="HTML")


async def main_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """返回主菜单的回调"""
    query = update.callback_query
    await query.answer()
    await show_main_menu(update, context)


async def subscribe(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """订阅支付页面"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    callback_data = query.data
    
    # 检查是否是新的套餐订阅方式
    if callback_data.startswith('subscribe_plan_'):
        plan_id = int(callback_data.replace('subscribe_plan_', ''))
        plan = db.get_plan(plan_id)
        if not plan:
            await query.answer("套餐不存在", show_alert=True)
            return

        durations = [
            ('1m', '1个月', plan.get('price_1m')),
            ('3m', '3个月', plan.get('price_3m')),
            ('6m', '6个月', plan.get('price_6m')),
            ('12m', '1年', plan.get('price_12m')),
        ]

        keyboard = []
        for key, label, raw_price in durations:
            price = _parse_non_negative_price(raw_price)
            if price is None:
                continue
            price_text = "免费" if price == 0 else f"¥{price:g}"
            keyboard.append([InlineKeyboardButton(
                f"{label} - {price_text}",
                callback_data=f"duration_{plan_id}_{key}"
            )])

        if not keyboard:
            await query.answer("该套餐暂未配置可用时长", show_alert=True)
            return

        keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="my_status")])
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(
            f"<b>{plan['name']}</b>\n\n流量配额: {format_bytes(plan.get('traffic_quota') or 0)}\n\n请选择订阅时长：",
            reply_markup=reply_markup,
            parse_mode="HTML"
        )
        return
    else:
        # 旧的订阅方式（兼容）
        price_map = {
            'subscribe_1m': ('price_1m', '1个月', 30, 1024*1024*1024*1024),
            'subscribe_3m': ('price_3m', '3个月', 90, 1024*1024*1024*1024),
            'subscribe_6m': ('price_6m', '6个月', 180, 1024*1024*1024*1024),
            'subscribe_12m': ('price_12m', '1年', 365, 1024*1024*1024*1024),
            'subscribe': ('price_1m', '1个月', 30, 1024*1024*1024*1024)
        }
        
        config_key, label, days, traffic_quota = price_map.get(callback_data, ('price_1m', '1个月', 30, 1024*1024*1024*1024))
        price = db.get_config(config_key) or '5'
        plan_id = None
    
    # 尝试生成支付链接
    try:
        import sys
        import os
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        from payment import create_subscription_order
        
        alipay_url = create_subscription_order(user_id, price, days, 'alipay', traffic_quota=traffic_quota)
        wxpay_url = create_subscription_order(user_id, price, days, 'wxpay', traffic_quota=traffic_quota)
        
        if alipay_url or wxpay_url:
            text = f"💳 <b>订阅服务</b>\n"
            text += "━━━━━━━━━━━━━━━\n\n"
            text += f"<b>套餐</b>: {label}\n"
            text += f"<b>价格</b>: ¥{price}\n"
            text += f"<b>时长</b>: {days} 天\n"
            text += f"<b>流量</b>: {format_bytes(traffic_quota)}\n\n"
            text += "请选择支付方式："
            
            keyboard = []
            if alipay_url:
                keyboard.append([InlineKeyboardButton("💙 支付宝", url=alipay_url)])
            if wxpay_url:
                keyboard.append([InlineKeyboardButton("💚 微信支付", url=wxpay_url)])
            keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="my_status")])
            
            reply_markup = InlineKeyboardMarkup(keyboard)
            await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="HTML")
        else:
            await query.answer("支付功能暂未开放，请联系管理员", show_alert=True)
    except Exception as e:
        await query.answer(f"支付功能暂未配置: {str(e)[:50]}", show_alert=True)


async def reset_traffic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """流量重置支付"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    reset_price = db.get_config('traffic_reset_price')
    
    if not reset_price:
        await query.answer("流量重置功能未开放", show_alert=True)
        return
    
    traffic = db.get_traffic_info(user_id)
    
    # 尝试生成支付链接
    try:
        import sys
        import os
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        from payment import create_traffic_reset_order
        
        alipay_url = create_traffic_reset_order(user_id, reset_price, traffic['quota'], 'alipay')
        wxpay_url = create_traffic_reset_order(user_id, reset_price, traffic['quota'], 'wxpay')
        
        if alipay_url or wxpay_url:
            text = f"🔄 <b>重置流量</b>\n"
            text += "━━━━━━━━━━━━━━━\n\n"
            text += f"<b>价格</b>: ¥{reset_price}\n"
            text += f"<b>重置后流量</b>: {format_bytes(traffic['quota'])}\n\n"
            text += "请选择支付方式："
            
            keyboard = []
            if alipay_url:
                keyboard.append([InlineKeyboardButton("💙 支付宝", url=alipay_url)])
            if wxpay_url:
                keyboard.append([InlineKeyboardButton("💚 微信支付", url=wxpay_url)])
            keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="my_status")])
            
            reply_markup = InlineKeyboardMarkup(keyboard)
            await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="HTML")
        else:
            await query.answer("支付功能暂未开放", show_alert=True)
    except Exception as e:
        await query.answer(f"支付功能暂未配置: {str(e)[:50]}", show_alert=True)
