"""
一键启动脚本
同时启动 Bot 和管理后台
"""
import sys
import os

# 禁用 Python 字节码缓存
sys.dont_write_bytecode = True

import threading

# 设置路径
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
sys.path.insert(0, os.path.join(BASE_DIR, 'bot'))


def run_bot():
    """启动 Bot"""
    os.chdir(os.path.join(BASE_DIR, 'bot'))
    sys.path.insert(0, os.path.join(BASE_DIR, 'bot'))
    from main import main
    main()


def run_admin():
    """启动管理后台"""
    try:
        from admin.app import run_admin as start_admin
        start_admin()
    except Exception as e:
        print(f"[!] 管理后台启动失败: {e}")


if __name__ == '__main__':
    print("[*] 正在启动 Twitter Bot V2...")
    print("=" * 40)
    
    # 在后台线程启动管理后台
    admin_thread = threading.Thread(target=run_admin, daemon=True)
    admin_thread.start()
    print("[+] 管理后台已启动（如果端口被占用会自动跳过）")
    
    # 主线程运行 Bot
    print("[+] Bot 正在启动...")
    print("=" * 40)
    run_bot()
