"""
易支付(YiPay)支付管理模块
用于生成支付链接和处理支付回调
"""
import hashlib
import time
import urllib.parse
from typing import Optional, Dict

from database import db


class YiPayClient:
    """易支付客户端"""
    
    def __init__(self):
        self._load_config()
    
    def _load_config(self):
        """从数据库加载配置"""
        self.api_url = (db.get_config('yipay_url') or '').rstrip('/')
        self.pid = db.get_config('yipay_pid') or ''
        self.key = db.get_config('yipay_key') or ''
    
    def reload_config(self):
        """重新加载配置"""
        self._load_config()
    
    def is_configured(self) -> bool:
        """检查是否已配置"""
        return bool(self.api_url and self.pid and self.key)
    
    def _generate_sign(self, params: Dict[str, str]) -> str:
        """生成签名 (MD5)"""
        # 按键名排序
        sorted_keys = sorted(params.keys())
        # 拼接字符串
        sign_str = '&'.join([f"{k}={params[k]}" for k in sorted_keys if params[k]])
        sign_str += self.key
        # MD5 签名
        return hashlib.md5(sign_str.encode('utf-8')).hexdigest()
    
    def create_payment_url(
        self,
        order_id: str,
        amount: float,
        name: str = "订阅服务",
        notify_url: str = "",
        return_url: str = "",
        payment_type: str = "alipay"  # alipay 或 wxpay
    ) -> Optional[str]:
        """
        创建支付链接
        
        Args:
            order_id: 订单号
            amount: 金额
            name: 商品名称
            notify_url: 异步通知地址
            return_url: 同步跳转地址
            payment_type: 支付类型 (alipay/wxpay)
        
        Returns:
            支付页面URL，配置不完整则返回None
        """
        if not self.is_configured():
            return None
        
        params = {
            'pid': self.pid,
            'type': payment_type,  # alipay 或 wxpay
            'out_trade_no': order_id,
            'notify_url': notify_url,
            'return_url': return_url,
            'name': name,
            'money': str(amount),
        }
        
        # 生成签名
        sign_params = {k: v for k, v in params.items() if k not in ['sign', 'sign_type']}
        params['sign'] = self._generate_sign(sign_params)
        params['sign_type'] = 'MD5'
        
        # 构建URL
        query_string = urllib.parse.urlencode(params)
        return f"{self.api_url}/submit.php?{query_string}"
    
    def verify_callback(self, params: Dict[str, str]) -> bool:
        """
        验证回调签名
        
        Args:
            params: 回调参数字典
        
        Returns:
            签名是否有效
        """
        if not self.is_configured():
            return False
        
        received_sign = params.get('sign', '')
        
        # 构建签名参数
        sign_params = {k: v for k, v in params.items() if k not in ['sign', 'sign_type'] and v}
        expected_sign = self._generate_sign(sign_params)
        
        return received_sign == expected_sign
    
    def process_callback(self, params: Dict[str, str]) -> tuple[bool, str]:
        """
        处理支付回调
        
        Args:
            params: 回调参数
        
        Returns:
            (success, message) 元组
        """
        # 验证签名
        if not self.verify_callback(params):
            return False, "签名验证失败"
        
        # 检查支付状态
        trade_status = params.get('trade_status', '')
        if trade_status != 'TRADE_SUCCESS':
            return False, f"支付状态异常: {trade_status}"
        
        # 获取订单信息
        order_id = params.get('out_trade_no', '')
        if not order_id:
            return False, "订单号为空"
        
        # 查找订单
        order = db.get_payment_order(order_id)
        if not order:
            return False, "订单不存在"
        
        if order['status'] == 'paid':
            return True, "订单已处理"
        
        # 完成订单
        if db.complete_payment_order(order_id):
            # 从订单获取天数并延长用户订阅
            days = order.get('days') or 30
            new_expiry = db.extend_subscription(order['telegram_user_id'], days)
            
            # 发送 Telegram 通知
            self._notify_user_payment_success(order['telegram_user_id'], days, new_expiry)
            
            return True, "支付成功"
        
        return False, "订单处理失败"
    
    def _notify_user_payment_success(self, telegram_user_id: int, days: int, expiry):
        """支付成功后通知用户"""
        import requests
        import os
        
        bot_token = os.getenv('BOT_TOKEN', '')
        if not bot_token:
            # 尝试从 config 读取
            try:
                from config import BOT_TOKEN
                bot_token = BOT_TOKEN
            except:
                print("[支付通知] 未配置 BOT_TOKEN")
                return
        
        expiry_str = expiry.strftime('%Y-%m-%d %H:%M') if expiry else ''
        
        text = (
            f"🎉 <b>支付成功！</b>\n\n"
            f"已为您延长 {days} 天订阅\n"
            f"有效期至: {expiry_str}\n\n"
            f"感谢您的支持！"
        )
        
        # 构建主菜单键盘
        keyboard = {
            "inline_keyboard": [
                [
                    {"text": "🔙 返回主菜单", "callback_data": "main_menu"}
                ]
            ]
        }
        
        try:
            import json
            url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
            data = {
                "chat_id": telegram_user_id,
                "text": text,
                "parse_mode": "HTML",
                "reply_markup": json.dumps(keyboard)
            }
            response = requests.post(url, data=data, timeout=10)
            print(f"[支付通知] 发送结果: {response.status_code}, {response.text[:200]}")
        except Exception as e:
            print(f"[支付通知] 发送失败: {e}")


def generate_order_id(telegram_user_id: int) -> str:
    """生成订单号"""
    timestamp = int(time.time() * 1000)
    return f"TG{telegram_user_id}T{timestamp}"


def create_subscription_order(telegram_user_id: int, price: float, days: int, payment_type: str = "alipay", traffic_quota: int = None) -> Optional[str]:
    """
    为用户创建订阅订单
    
    Args:
        telegram_user_id: Telegram 用户 ID
        price: 价格
        days: 订阅天数
        payment_type: 支付类型 (alipay/wxpay)
        traffic_quota: 流量配额（可选）
    
    Returns:
        支付页面URL，失败返回None
    """
    order_id = generate_order_id(telegram_user_id)
    
    # 获取回调地址
    notify_url = db.get_config('yipay_notify_url') or ''
    return_url = db.get_config('yipay_return_url') or ''
    
    # 创建订单记录（包含天数和流量配额）
    if not db.create_payment_order(order_id, telegram_user_id, price, days, traffic_quota=traffic_quota):
        return None
    
    # 生成支付链接
    client = YiPayClient()
    return client.create_payment_url(
        order_id=order_id,
        amount=price,
        name=f"Twitter Bot 订阅 {days}天",
        notify_url=notify_url,
        return_url=return_url,
        payment_type=payment_type
    )


# 全局客户端实例
yipay_client = YiPayClient()
