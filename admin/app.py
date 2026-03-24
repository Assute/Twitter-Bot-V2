"""
后台管理面板
基于 Flask 的管理系统
"""
import os
import sys
from functools import wraps
from datetime import datetime

from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import ADMIN_USERNAME, ADMIN_PASSWORD, ADMIN_PORT
from database import db

app = Flask(__name__, template_folder='templates')
app.secret_key = os.urandom(24)


def login_required(f):
    """登录验证装饰器"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


@app.route('/login', methods=['GET', 'POST'])
def login():
    """登录页面"""
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        # 优先从数据库读取，否则使用配置文件默认值
        valid_username = db.get_config('admin_username') or ADMIN_USERNAME
        valid_password = db.get_config('admin_password') or ADMIN_PASSWORD
        
        if username == valid_username and password == valid_password:
            session['logged_in'] = True
            return redirect(url_for('dashboard'))
        else:
            flash('用户名或密码错误')
    
    return render_template('login.html')


@app.route('/logout')
def logout():
    """登出"""
    session.pop('logged_in', None)
    return redirect(url_for('login'))


@app.route('/')
@login_required
def dashboard():
    """仪表盘"""
    stats = db.get_user_stats()
    return render_template('dashboard.html', stats=stats)


@app.route('/users')
@login_required
def users():
    """用户管理"""
    search = request.args.get('search', '')
    all_users = db.get_all_telegram_users()
    
    # 搜索过滤
    if search:
        all_users = [
            u for u in all_users 
            if search.lower() in str(u['telegram_user_id']).lower() 
            or (u.get('username') and search.lower() in u['username'].lower())
        ]
    
    # 为每个用户添加额外信息
    for user in all_users:
        user_id = user['telegram_user_id']
        # 获取流量信息
        traffic = db.get_traffic_info(user_id)
        user['traffic_display'] = format_bytes(traffic['remaining']) if traffic['quota'] > 0 else '-'
        
        # 获取套餐信息
        plan_id = user.get('plan_id')
        if plan_id:
            plan = db.get_plan(plan_id)
            user['plan_name'] = plan['name'] if plan else '-'
        else:
            user['plan_name'] = '-'
        
        # 判断是否有效
        if user.get('subscription_expires'):
            try:
                expiry = datetime.fromisoformat(user['subscription_expires'])
                user['is_active'] = expiry > datetime.now()
            except:
                user['is_active'] = False
        else:
            user['is_active'] = False
    
    return render_template('users.html', users=all_users, search_query=search)


@app.route('/users/<int:user_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_user(user_id):
    """编辑用户"""
    if request.method == 'POST':
        action = request.form.get('action', '')
        
        # 选择套餐和时长
        if action == 'set_plan':
            plan_id = int(request.form.get('plan_id', 0))
            duration = request.form.get('duration', '1m')
            
            plan = db.get_plan(plan_id)
            if plan:
                # 获取天数和流量
                duration_map = {
                    '1m': 30, '3m': 90, '6m': 180, '12m': 365
                }
                days = duration_map.get(duration, 30)
                traffic_quota = plan.get('traffic_quota') or 1024*1024*1024*1024
                
                # 设置订阅
                db.extend_subscription(user_id, days)
                db.set_traffic_quota(user_id, traffic_quota)
                db.set_user_plan(user_id, plan_id)
                flash(f'已设置套餐: {plan["name"]} {days}天')
            else:
                flash('套餐不存在')
        
        # 清除订阅
        elif action == 'clear':
            db.clear_subscription(user_id)
            flash('已清除订阅')
        
        # 快速延长
        elif action.startswith('add_'):
            days = int(action.replace('add_', ''))
            db.extend_subscription(user_id, days)
            flash(f'已延长 {days} 天')
        
        # 重置流量
        elif action == 'reset_traffic':
            traffic = db.get_traffic_info(user_id)
            db.reset_traffic(user_id)
            flash('流量已重置')
        
        # 设置流量配额
        elif action == 'set_traffic':
            traffic_gb = int(request.form.get('traffic_gb', 0))
            traffic_quota = traffic_gb * 1024 * 1024 * 1024
            db.set_traffic_quota(user_id, traffic_quota)
            flash(f'流量配额已设置为 {traffic_gb} GB')
        
        return redirect(url_for('edit_user', user_id=user_id))
    
    # 获取用户详情
    user = None
    for u in db.get_all_telegram_users():
        if u['telegram_user_id'] == user_id:
            user = u
            break
    
    if not user:
        flash('用户不存在')
        return redirect(url_for('users'))
    
    # 获取用户的群组和 Twitter 用户
    groups = db.get_groups(user_id)
    twitter_users = db.get_users(user_id)
    
    # 获取流量信息
    traffic = db.get_traffic_info(user_id)
    
    # 获取所有套餐
    plans = db.get_all_plans(enabled_only=True)
    
    # 获取当前套餐
    current_plan = None
    if user.get('plan_id'):
        current_plan = db.get_plan(user['plan_id'])
    
    # 获取当前过期时间
    current_expiry = ''
    is_active = False
    if user.get('subscription_expires'):
        try:
            expiry = datetime.fromisoformat(user['subscription_expires'])
            current_expiry = expiry.strftime('%Y-%m-%d %H:%M')
            is_active = expiry > datetime.now()
        except:
            pass
    
    return render_template('edit_user.html', 
                         user=user, 
                         groups=groups, 
                         twitter_users=twitter_users, 
                         current_expiry=current_expiry,
                         is_active=is_active,
                         traffic=traffic,
                         plans=plans,
                         current_plan=current_plan,
                         format_bytes=format_bytes)


@app.route('/api/stats')
@login_required
def api_stats():
    """API: 获取统计数据"""
    stats = db.get_user_stats()
    return jsonify(stats)


# ========== 套餐管理 ==========

def format_bytes(size):
    """格式化字节数"""
    if size < 1024:
        return f"{size} B"
    elif size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    elif size < 1024 * 1024 * 1024:
        return f"{size / 1024 / 1024:.1f} MB"
    else:
        return f"{size / 1024 / 1024 / 1024:.2f} GB"


@app.route('/plans')
@login_required
def plans():
    """套餐管理"""
    all_plans = db.get_all_plans()
    # 获取每个套餐的用户数
    plan_user_counts = db.get_plan_user_counts()
    # 格式化流量显示并添加用户数
    for plan in all_plans:
        quota = plan.get('traffic_quota') or 0
        plan['traffic_display'] = format_bytes(quota)
        plan['user_count'] = plan_user_counts.get(plan['id'], 0)
    return render_template('plans.html', plans=all_plans)


def _parse_optional_float(value):
    """可选浮点数解析：留空返回 None，否则返回 float。"""
    if value is None:
        return None
    value = str(value).strip()
    if value == "":
        return None
    return float(value)


@app.route('/plans/add', methods=['GET', 'POST'])
@login_required
def add_plan():
    """添加套餐"""
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        traffic_gb = float(request.form.get('traffic_gb', 1024))
        traffic_quota = int(traffic_gb * 1024 * 1024 * 1024)
        price_1m = _parse_optional_float(request.form.get('price_1m'))
        price_3m = _parse_optional_float(request.form.get('price_3m'))
        price_6m = _parse_optional_float(request.form.get('price_6m'))
        price_12m = _parse_optional_float(request.form.get('price_12m'))
        reset_price = _parse_optional_float(request.form.get('reset_price'))
        sort_order = int(request.form.get('sort_order', 0))
        
        if name:
            db.add_plan_multi(name, traffic_quota, price_1m, price_3m, price_6m, price_12m, reset_price, sort_order)
            flash('套餐已添加')
        else:
            flash('套餐名称不能为空')
        
        return redirect(url_for('plans'))
    
    return render_template('plan_form.html', plan=None)


@app.route('/plans/<int:plan_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_plan(plan_id):
    """编辑套餐"""
    plan = db.get_plan(plan_id)
    if not plan:
        flash('套餐不存在')
        return redirect(url_for('plans'))
    
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        traffic_gb = float(request.form.get('traffic_gb', 1024))
        traffic_quota = int(traffic_gb * 1024 * 1024 * 1024)
        price_1m = _parse_optional_float(request.form.get('price_1m'))
        price_3m = _parse_optional_float(request.form.get('price_3m'))
        price_6m = _parse_optional_float(request.form.get('price_6m'))
        price_12m = _parse_optional_float(request.form.get('price_12m'))
        reset_price = _parse_optional_float(request.form.get('reset_price'))
        sort_order = int(request.form.get('sort_order', 0))
        enabled = 1 if request.form.get('enabled') else 0
        
        db.update_plan_multi(plan_id, name, traffic_quota, price_1m, price_3m, price_6m, price_12m, reset_price, sort_order, enabled)
        flash('套餐已更新')
        return redirect(url_for('plans'))
    
    # 转换流量为GB方便编辑
    plan['traffic_gb'] = (plan.get('traffic_quota') or 0) / (1024 * 1024 * 1024)
    return render_template('plan_form.html', plan=plan)


@app.route('/plans/<int:plan_id>/delete', methods=['POST'])
@login_required
def delete_plan(plan_id):
    """删除套餐"""
    db.delete_plan(plan_id)
    flash('套餐已删除')
    return redirect(url_for('plans'))


@app.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    """系统设置"""
    if request.method == 'POST':
        # 保存支付配置
        db.set_config('yipay_url', request.form.get('yipay_url', ''))
        db.set_config('yipay_pid', request.form.get('yipay_pid', ''))
        
        yipay_key = request.form.get('yipay_key', '')
        if yipay_key:  # 只有非空才更新
            db.set_config('yipay_key', yipay_key)
        
        # 处理回调地址，自动补全
        callback_base = request.form.get('callback_base_url', '').rstrip('/')
        db.set_config('callback_base_url', callback_base)
        if callback_base:
            db.set_config('yipay_notify_url', callback_base + '/api/payment/notify')
            db.set_config('yipay_return_url', callback_base + '/api/payment/return')
        
        # 保存机器人用户名
        db.set_config('bot_username', request.form.get('bot_username', ''))
        
        # 保存 Local Bot API
        db.set_config('local_bot_api', request.form.get('local_bot_api', ''))
        
        # 保存管理员用户名
        admin_username = request.form.get('admin_username', '')
        if admin_username:  # 只有非空才更新
            db.set_config('admin_username', admin_username)
        
        # 保存管理员密码
        admin_password = request.form.get('admin_password', '')
        if admin_password:  # 只有非空才更新
            db.set_config('admin_password', admin_password)
        
        flash('设置已保存')
        return redirect(url_for('settings'))
    
    # 获取当前配置
    config = {
        'yipay_url': db.get_config('yipay_url') or '',
        'yipay_pid': db.get_config('yipay_pid') or '',
        'yipay_key': db.get_config('yipay_key') or '',
        'callback_base_url': db.get_config('callback_base_url') or '',
        'bot_username': db.get_config('bot_username') or '',
        'local_bot_api': db.get_config('local_bot_api') or '',
        'admin_username': db.get_config('admin_username') or ''
    }
    return render_template('settings.html', config=config)


@app.route('/api/payment/notify', methods=['POST', 'GET'])
def payment_notify():
    """支付回调接口"""
    try:
        import sys
        import os
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from payment import yipay_client
        
        params = dict(request.args if request.method == 'GET' else request.form)
        success, message = yipay_client.process_callback(params)
        
        if success:
            return 'success'
        else:
            return message
    except Exception as e:
        return f'error: {str(e)}'


@app.route('/api/payment/return')
def payment_return():
    """支付完成跳转页面"""
    # 获取机器人用户名
    bot_username = db.get_config('bot_username') or 'your_bot'
    
    return f"""
    <!DOCTYPE html>
    <html lang="zh-CN">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>支付成功</title>
        <style>
            * {{ margin: 0; padding: 0; box-sizing: border-box; }}
            body {{
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                min-height: 100vh;
                display: flex;
                align-items: center;
                justify-content: center;
                color: white;
                padding: 20px;
            }}
            .card {{
                background: rgba(255,255,255,0.1);
                backdrop-filter: blur(20px);
                border-radius: 20px;
                padding: 40px;
                text-align: center;
                max-width: 400px;
            }}
            h1 {{ font-size: 4rem; margin-bottom: 20px; }}
            h2 {{ margin-bottom: 15px; }}
            p {{ opacity: 0.9; margin-bottom: 25px; }}
            .btn {{
                display: inline-block;
                background: white;
                color: #667eea;
                padding: 15px 40px;
                border-radius: 30px;
                text-decoration: none;
                font-weight: bold;
                font-size: 1.1rem;
                transition: transform 0.2s, box-shadow 0.2s;
            }}
            .btn:hover {{
                transform: translateY(-2px);
                box-shadow: 0 10px 30px rgba(0,0,0,0.2);
            }}
        </style>
    </head>
    <body>
        <div class="card">
            <h1>🎉</h1>
            <h2>支付成功！</h2>
            <p>感谢您的订阅，点击下方按钮返回机器人查看订阅状态</p>
            <a href="tg://resolve?domain={bot_username}" class="btn">返回机器人</a>
        </div>
    </body>
    </html>
    """


def run_admin():
    """启动管理面板"""
    app.run(host='0.0.0.0', port=ADMIN_PORT, debug=False)


if __name__ == '__main__':
    run_admin()
