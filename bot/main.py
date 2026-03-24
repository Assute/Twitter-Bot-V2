#!/usr/bin/env python3
"""
Twitter to Telegram Bot V2
主入口文件
特性：后台线程同步，用户隔离，模块化设计
"""
import os
import sys
import logging
import asyncio

# Windows 平台需要设置事件循环策略
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
from datetime import time as dt_time

# 设置路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
    ConversationHandler
)

from config import BOT_TOKEN
from database import db
from sync import sync_queue

# 导入处理器
from handlers.start import start, get_chat_id, show_main_menu, my_status, my_status_command, main_menu_callback, subscribe, reset_traffic, select_duration, select_payment
from handlers.groups import (
    menu_groups, add_group_start, add_group_input, 
    delete_group, delete_group_menu, confirm_delete_group, WAITING_GROUP_ID
)
from handlers.users import (
    menu_users, add_user_start, add_user_input,
    select_edit_user, select_delete_user,
    edit_user_start, edit_user_input,
    delete_user, confirm_delete_user,
    WAITING_USERNAME, WAITING_EDIT_USERNAME
)
from handlers.sync import (
    menu_sync, select_sync_type, select_sync_group,
    sync_toggle_user, sync_toggle_all, sync_confirm_users,
    select_sync_content, select_sync_count, sync_count_custom_input,
    sync_back_users, sync_stop, retry_failed_sync
)
from handlers.settings import (
    menu_cookies, set_cookies_start, set_cookies_input, clear_cookies,
    menu_schedule, add_schedule_time_start, add_schedule_time_input,
    clear_schedule, select_daily_users, daily_toggle_user,
    daily_toggle_all, daily_save,
    menu_settings, settings_export, settings_import_start, settings_import_file,
    WAITING_COOKIES, WAITING_SCHEDULE_TIME, WAITING_CONFIG_IMPORT
)
from handlers.daily import (
    menu_daily_update, daily_add_menu, daily_add_toggle_user,
    daily_add_toggle_all, daily_add_confirm, daily_remove_menu,
    daily_remove_confirm, daily_remove_user, daily_run_now,
    daily_run_group_select
)

# 配置日志
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# 减少 httpx 日志
logging.getLogger("httpx").setLevel(logging.WARNING)


async def handle_text_message(update: Update, context):
    """处理文本消息（用于会话处理）"""
    waiting_for = context.user_data.get('waiting_for')
    
    if waiting_for == 'group_id':
        return await add_group_input(update, context)
    elif waiting_for == 'twitter_username':
        return await add_user_input(update, context)
    elif waiting_for == 'edit_username':
        return await edit_user_input(update, context)
    elif waiting_for == 'cookies':
        return await set_cookies_input(update, context)
    elif waiting_for == 'schedule_time':
        return await add_schedule_time_input(update, context)
    elif waiting_for == 'sync_count':
        return await sync_count_custom_input(update, context)
    elif waiting_for == 'config_import':
        # 配置导入需要处理文件，在document handler中处理
        pass


async def error_handler(update, context):
    """全局错误处理器"""
    import telegram.error
    
    error = context.error
    
    # 忽略回调查询超时错误
    if isinstance(error, telegram.error.BadRequest):
        if "Query is too old" in str(error):
            logger.debug("忽略回调查询超时错误")
            return
    
    # 忽略超时错误
    if isinstance(error, telegram.error.TimedOut):
        logger.debug("忽略超时错误")
        return
    
    # 记录其他错误
    logger.error(f"发生错误: {error}", exc_info=(type(error), error, error.__traceback__))


def main():
    """主函数"""
    if not BOT_TOKEN:
        logger.error("请设置 BOT_TOKEN 环境变量")
        sys.exit(1)
    
    logger.info("正在启动 Twitter Bot V2...")
    
    # 创建应用
    application = Application.builder().token(BOT_TOKEN).build()
    
    # 命令处理器
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("getid", get_chat_id))
    application.add_handler(CommandHandler("status", my_status_command))
    
    # 文本消息处理器（用于输入）
    application.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        handle_text_message
    ))
    
    # 回调处理器 - 主菜单
    application.add_handler(CallbackQueryHandler(main_menu_callback, pattern="^main_menu$"))
    application.add_handler(CallbackQueryHandler(my_status, pattern="^my_status$"))
    
    # 三步订阅流程
    application.add_handler(CallbackQueryHandler(select_duration, pattern="^plan_"))  # 步骤1→2：选择套餐后选时长
    application.add_handler(CallbackQueryHandler(select_payment, pattern="^duration_"))  # 步骤2→3：选择时长后选支付
    application.add_handler(CallbackQueryHandler(subscribe, pattern="^subscribe"))  # 旧的兼容方式
    application.add_handler(CallbackQueryHandler(reset_traffic, pattern="^reset_traffic$"))
    
    # 回调处理器 - 群组管理
    application.add_handler(CallbackQueryHandler(menu_groups, pattern="^menu_groups$"))
    application.add_handler(CallbackQueryHandler(add_group_start, pattern="^add_group$"))
    application.add_handler(CallbackQueryHandler(delete_group_menu, pattern="^delete_group_menu$"))
    application.add_handler(CallbackQueryHandler(delete_group, pattern="^delete_group:"))
    application.add_handler(CallbackQueryHandler(confirm_delete_group, pattern="^confirm_delete_group:"))
    
    # 回调处理器 - 用户管理
    application.add_handler(CallbackQueryHandler(menu_users, pattern="^menu_users$"))
    application.add_handler(CallbackQueryHandler(add_user_start, pattern="^add_user$"))
    application.add_handler(CallbackQueryHandler(select_edit_user, pattern="^select_edit_user$"))
    application.add_handler(CallbackQueryHandler(select_delete_user, pattern="^select_delete_user$"))
    application.add_handler(CallbackQueryHandler(edit_user_start, pattern="^edit_user:"))
    application.add_handler(CallbackQueryHandler(delete_user, pattern="^delete_user:"))
    application.add_handler(CallbackQueryHandler(confirm_delete_user, pattern="^confirm_delete_user:"))
    
    # 回调处理器 - 同步
    application.add_handler(CallbackQueryHandler(menu_sync, pattern="^menu_sync$"))
    application.add_handler(CallbackQueryHandler(select_sync_type, pattern="^sync_type:"))
    application.add_handler(CallbackQueryHandler(select_sync_group, pattern="^sync_group:"))
    application.add_handler(CallbackQueryHandler(sync_toggle_user, pattern="^sync_toggle:"))
    application.add_handler(CallbackQueryHandler(sync_toggle_all, pattern="^sync_toggle_all$"))
    application.add_handler(CallbackQueryHandler(sync_confirm_users, pattern="^sync_confirm_users$"))
    application.add_handler(CallbackQueryHandler(sync_back_users, pattern="^sync_back_users$"))
    application.add_handler(CallbackQueryHandler(select_sync_content, pattern="^sync_content:"))
    application.add_handler(CallbackQueryHandler(select_sync_count, pattern="^sync_count:"))
    application.add_handler(CallbackQueryHandler(sync_stop, pattern="^sync_stop$"))
    application.add_handler(CallbackQueryHandler(retry_failed_sync, pattern="^retry_failed_sync:"))
    
    # 回调处理器 - 设置
    application.add_handler(CallbackQueryHandler(menu_cookies, pattern="^menu_cookies$"))
    application.add_handler(CallbackQueryHandler(set_cookies_start, pattern="^set_cookies$"))
    application.add_handler(CallbackQueryHandler(clear_cookies, pattern="^clear_cookies$"))
    application.add_handler(CallbackQueryHandler(menu_schedule, pattern="^menu_schedule$"))
    application.add_handler(CallbackQueryHandler(add_schedule_time_start, pattern="^add_schedule_time$"))
    application.add_handler(CallbackQueryHandler(clear_schedule, pattern="^clear_schedule$"))
    application.add_handler(CallbackQueryHandler(select_daily_users, pattern="^select_daily_users$"))
    application.add_handler(CallbackQueryHandler(daily_toggle_user, pattern="^daily_toggle:"))
    application.add_handler(CallbackQueryHandler(daily_toggle_all, pattern="^daily_toggle_all:"))
    application.add_handler(CallbackQueryHandler(daily_save, pattern="^daily_save$"))
    application.add_handler(CallbackQueryHandler(menu_settings, pattern="^menu_settings$"))
    application.add_handler(CallbackQueryHandler(settings_export, pattern="^settings_export$"))
    application.add_handler(CallbackQueryHandler(settings_import_start, pattern="^settings_import$"))
    
    # 文件上传处理器 - 配置导入
    application.add_handler(MessageHandler(filters.Document.ALL, settings_import_file))
    
    # 回调处理器 - 每日更新
    application.add_handler(CallbackQueryHandler(menu_daily_update, pattern="^menu_daily_update$"))
    application.add_handler(CallbackQueryHandler(daily_add_menu, pattern="^daily_add_menu$"))
    application.add_handler(CallbackQueryHandler(daily_add_toggle_user, pattern="^daily_add_toggle:"))
    application.add_handler(CallbackQueryHandler(daily_add_toggle_all, pattern="^daily_add_toggle_all$"))
    application.add_handler(CallbackQueryHandler(daily_add_confirm, pattern="^daily_add_confirm$"))
    application.add_handler(CallbackQueryHandler(daily_remove_menu, pattern="^daily_remove_menu$"))
    application.add_handler(CallbackQueryHandler(daily_remove_confirm, pattern="^daily_remove_confirm:"))
    application.add_handler(CallbackQueryHandler(daily_remove_user, pattern="^daily_remove:"))
    application.add_handler(CallbackQueryHandler(daily_run_now, pattern="^daily_run_now$"))
    application.add_handler(CallbackQueryHandler(daily_run_group_select, pattern="^daily_run_group:"))
    
    logger.info("Bot 已启动，正在监听消息...")
    
    # 设置快捷命令菜单
    async def post_init(app):
        from telegram import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeAllGroupChats
        
        commands = [
            BotCommand("start", "开始"),
            BotCommand("status", "我的订阅状态"),
            BotCommand("getid", "获取群组ID")
        ]
        # 为私聊设置命令
        await app.bot.set_my_commands(commands, scope=BotCommandScopeAllPrivateChats())
        # 为群组设置命令
        await app.bot.set_my_commands(commands, scope=BotCommandScopeAllGroupChats())
        logger.info("已设置快捷命令菜单（私聊+群组）")
        
        # 设置每小时自动更新任务
        async def hourly_update_job(context):
            """每小时自动更新任务"""
            import threading
            
            def run_hourly_update():
                logger.info("开始执行每时更新...")
                
                # 获取所有用户
                all_users = db.get_all_users_with_daily_update()
                
                for user_data in all_users:
                    user_id = user_data['telegram_user_id']
                    daily_users = user_data.get('daily_users', [])
                    
                    if not daily_users:
                        continue
                    
                    # 检查用户订阅状态，过期则跳过
                    if not db.check_subscription(user_id):
                        logger.info(f"用户 {user_id} 订阅已过期，跳过每时更新")
                        continue
                    
                    # 获取用户的群组（使用第一个群组）
                    groups = db.get_groups(user_id)
                    if not groups:
                        continue
                    
                    group = groups[0]
                    
                    # 3线程并行：同时3个，完成一个后延迟5秒启动下一个
                    from concurrent.futures import ThreadPoolExecutor, as_completed
                    import time as time_module
                    from sync import TwitterAPI
                    
                    def check_username(username):
                        """检查单个用户的新推文"""
                        try:
                            api = TwitterAPI(user_id)
                            sent = api.check_new_tweets(
                                group_id=group['group_id'],
                                username=username
                            )
                            if sent > 0:
                                logger.info(f"@{username} 发送了 {sent} 条新推文")
                            return sent
                        except Exception as e:
                            logger.error(f"检查 @{username} 新推文失败: {e}")
                            return 0
                    
                    try:
                        usernames_iter = iter(daily_users)
                        with ThreadPoolExecutor(max_workers=3) as executor:
                            # 先启动前3个
                            futures = {}
                            for _ in range(min(3, len(daily_users))):
                                username = next(usernames_iter, None)
                                if username:
                                    futures[executor.submit(check_username, username)] = username
                            
                            # 当一个完成后，延迟5秒启动下一个
                            for future in as_completed(futures):
                                futures.pop(future)
                                # 尝试启动下一个
                                next_username = next(usernames_iter, None)
                                if next_username:
                                    time_module.sleep(5)  # 延迟5秒
                                    futures[executor.submit(check_username, next_username)] = next_username
                    except Exception as e:
                        logger.error(f"用户 {user_id} 每时更新失败: {e}")
                    
                    logger.info(f"用户 {user_id} 每时更新完成")
            
            # 在后台线程执行
            thread = threading.Thread(target=run_hourly_update, daemon=True)
            thread.start()
        
        # 注册每小时任务（在每个整点执行）
        from datetime import datetime, timedelta
        now = datetime.now()
        # 计算下一个整点
        next_hour = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        first_run = (next_hour - now).total_seconds()
        app.job_queue.run_repeating(hourly_update_job, interval=3600, first=first_run)
        logger.info(f"已注册每小时自动更新任务，下次执行: {next_hour.strftime('%H:%M')}")
    
    application.post_init = post_init
    
    # 注册错误处理器
    application.add_error_handler(error_handler)
    
    # 启动
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
