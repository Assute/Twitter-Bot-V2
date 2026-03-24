"""
Twitter API 封装模块
处理推文获取、解析和发送到 Telegram
"""
import os
import sys
import time
import html
import json
import logging
import re
import requests
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from threading import Event
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import TWITTER_BEARER_TOKEN, TELEGRAM_API, BOT_TOKEN, SYNC_DELAY, get_local_telegram_api
from database import db

logger = logging.getLogger(__name__)

TWEETS_PAGE_SIZE = 40


class TwitterAPI:
    """
    Twitter API 封装
    支持获取用户信息、推文、发送到 Telegram
    """
    
    def __init__(self, telegram_user_id: int):
        self.telegram_user_id = telegram_user_id
        self.bearer_token = TWITTER_BEARER_TOKEN
        self.session = requests.Session()
        self._load_cookies()
    
    def _load_cookies(self):
        """从数据库加载用户的 Twitter cookies"""
        cookies_str = db.get_cookies(self.telegram_user_id)
        if cookies_str:
            try:
                cookies_str = cookies_str.strip()
                
                # 判断格式并解析
                if '; ' in cookies_str and '=' in cookies_str:
                    # 标准格式: key1=value1; key2=value2
                    for item in cookies_str.split('; '):
                        if '=' in item:
                            name, value = item.split('=', 1)
                            self.session.cookies.set(name.strip(), value.strip())
                elif '\n' in cookies_str:
                    # 多行格式
                    for line in cookies_str.split('\n'):
                        line = line.strip()
                        if ':' in line:
                            # 冒号分隔: key:value
                            name, value = line.split(':', 1)
                            self.session.cookies.set(name.strip(), value.strip())
                        elif '=' in line:
                            # 等号分隔: key=value
                            name, value = line.split('=', 1)
                            self.session.cookies.set(name.strip(), value.strip())
                elif '=' in cookies_str:
                    # 单行等号格式
                    for item in cookies_str.split(';'):
                        item = item.strip()
                        if '=' in item:
                            name, value = item.split('=', 1)
                            self.session.cookies.set(name.strip(), value.strip())
                            
                logger.info(f"已加载 {len(self.session.cookies)} 个 Cookie")
            except Exception as e:
                logger.error(f"加载 cookies 失败: {e}")
    
    def get_user_info(self, username: str) -> Optional[Dict]:
        """获取 Twitter 用户信息"""
        # 从cookies获取ct0
        ct0 = ''
        for cookie in self.session.cookies:
            if cookie.name == 'ct0':
                ct0 = cookie.value
                break
        
        url = "https://x.com/i/api/graphql/xc8f1g7BYqr6VTzTbvNlGw/UserByScreenName"
        
        variables = {"screen_name": username, "withSafetyModeUserFields": True}
        features = {
            "hidden_profile_subscriptions_enabled": True,
            "hidden_profile_likes_enabled": True,
            "rweb_tipjar_consumption_enabled": True,
            "responsive_web_graphql_exclude_directive_enabled": True,
            "verified_phone_label_enabled": False,
            "subscriptions_verification_info_is_identity_verified_enabled": True,
            "subscriptions_verification_info_verified_since_enabled": True,
            "highlights_tweets_tab_ui_enabled": True,
            "responsive_web_twitter_article_notes_tab_enabled": True,
            "subscriptions_feature_can_gift_premium": True,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
            "responsive_web_graphql_timeline_navigation_enabled": True
        }
        
        params = {
            'variables': json.dumps(variables),
            'features': json.dumps(features)
        }
        
        # 构建cookies字符串
        cookie_str = '; '.join([f'{c.name}={c.value}' for c in self.session.cookies])
        
        headers = {
            'accept': '*/*',
            'accept-language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'authorization': 'Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA',
            'cookie': cookie_str,
            'referer': f'https://x.com/{username}',
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36',
            'x-csrf-token': ct0,
            'x-twitter-active-user': 'yes',
            'x-twitter-auth-type': 'OAuth2Session',
            'x-twitter-client-language': 'zh-cn',
        }
        
        try:
            response = requests.get(url, params=params, headers=headers, timeout=30)
            if response.status_code == 200:
                data = response.json()
                user_data = data.get("data", {}).get("user", {}).get("result", {})
                if user_data:
                    core = user_data.get("core", {})
                    legacy = user_data.get("legacy", {})
                    return {
                        "id": user_data.get("rest_id"),
                        "username": core.get("screen_name") or legacy.get("screen_name"),
                        "name": core.get("name") or legacy.get("name"),
                        "profile_image_url": legacy.get("profile_image_url_https", "").replace("_normal", "_400x400"),
                        "statuses_count": legacy.get("statuses_count", 0),
                    }
            elif response.status_code == 401:
                logger.error("Cookie 已过期")
                return None
            else:
                logger.error(f"获取用户信息失败: 状态码 {response.status_code}")
        except Exception as e:
            logger.error(f"获取用户信息失败: {e}")
        
        return None

    def _normalize_tweet_result(self, result: dict) -> dict:
        """统一处理 TweetWithVisibilityResults 结构"""
        if not isinstance(result, dict):
            return {}
        if result.get("__typename") == "TweetWithVisibilityResults":
            return result.get("tweet", result) or {}
        return result

    def _get_user_identity(self, user_result: dict) -> Tuple[str, str]:
        """优先从 core 中提取用户名和昵称，缺失时回退 legacy"""
        if not isinstance(user_result, dict):
            return "", ""

        core = user_result.get("core", {})
        legacy = user_result.get("legacy", {})
        screen_name = core.get("screen_name") or legacy.get("screen_name", "")
        name = core.get("name") or legacy.get("name", "")
        return screen_name, name

    def _get_note_tweet_text(self, result: dict) -> str:
        """提取长文推文正文"""
        note_tweet = result.get("note_tweet", {})
        if not isinstance(note_tweet, dict):
            return ""

        note_result = note_tweet.get("note_tweet_results", {}).get("result", {})
        if isinstance(note_result, dict):
            return note_result.get("text", "") or note_result.get("note_tweet", {}).get("text", "") or ""
        return ""

    def _clean_tweet_text(self, text: str, entities: dict = None) -> str:
        """清理媒体 t.co 链接并反解 HTML 实体"""
        cleaned = html.unescape(text or "")
        entities = entities or {}

        for media in entities.get("media", []):
            media_url = media.get("url")
            if media_url:
                cleaned = cleaned.replace(media_url, "")

        cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        return cleaned.strip()

    def _extract_best_video(self, media: dict) -> Optional[Dict]:
        """提取最高码率 MP4 视频"""
        variants = media.get("video_info", {}).get("variants", [])
        mp4_variants = [item for item in variants if item.get("content_type") == "video/mp4" and item.get("url")]
        if not mp4_variants:
            return None

        best_video = max(mp4_variants, key=lambda item: item.get("bitrate", 0))
        thumb_url = media.get("media_url_https", "")
        if thumb_url and "?" not in thumb_url:
            thumb_url = f"{thumb_url}?format=jpg&name=large"

        return {
            "type": "video",
            "url": best_video.get("url"),
            "thumbnail": thumb_url,
            "bitrate": best_video.get("bitrate", 0),
            "width": media.get("original_info", {}).get("width", 0),
            "height": media.get("original_info", {}).get("height", 0),
            "duration_millis": media.get("video_info", {}).get("duration_millis", 0),
        }

    def _extract_media_items(self, legacy: dict) -> List[Dict]:
        """从 extended_entities 提取图片和最高质量视频"""
        media_items = []
        media_list = legacy.get("extended_entities", {}).get("media", [])

        for media in media_list:
            media_type = media.get("type")
            if media_type == "photo":
                media_items.append({
                    "type": "photo",
                    "url": media.get("media_url_https")
                })
            elif media_type in ("video", "animated_gif"):
                best_video = self._extract_best_video(media)
                if best_video:
                    media_items.append(best_video)

        return media_items
    
    def fetch_tweets(self, user_id: str, max_tweets: int = None, cursor: str = None) -> Tuple[List[Dict], Optional[str]]:
        """
        获取用户推文（单页）
        返回: (推文列表, 下一页 cursor)
        """
        # 从cookies获取ct0
        ct0 = ''
        for cookie in self.session.cookies:
            if cookie.name == 'ct0':
                ct0 = cookie.value
                break
        
        url = "https://x.com/i/api/graphql/-V26I6Pb5xDZ3C7BWwCQ_Q/UserTweets"
        
        variables = {
            "userId": user_id,
            "count": TWEETS_PAGE_SIZE,
            "includePromotedContent": False,
            "withQuickPromoteEligibilityTweetFields": True,
            "withVoice": True
        }
        
        if cursor:
            variables["cursor"] = cursor
        
        features = {
            "rweb_video_screen_enabled": False,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_profile_redirect_enabled": False,
            "rweb_tipjar_consumption_enabled": True,
            "verified_phone_label_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
            "premium_content_api_read_enabled": False,
            "communities_web_enable_tweet_community_results_fetch": True,
            "c9s_tweet_anatomy_moderator_badge_enabled": True,
            "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
            "responsive_web_grok_analyze_post_followups_enabled": True,
            "responsive_web_jetfuel_frame": False,
            "responsive_web_grok_share_attachment_enabled": True,
            "articles_preview_enabled": True,
            "responsive_web_edit_tweet_api_enabled": True,
            "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
            "view_counts_everywhere_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "responsive_web_twitter_article_tweet_consumption_enabled": True,
            "tweet_awards_web_tipping_enabled": False,
            "responsive_web_grok_show_grok_translated_post": False,
            "responsive_web_grok_analysis_button_from_backend": True,
            "creator_subscriptions_quote_tweet_preview_enabled": False,
            "freedom_of_speech_not_reach_fetch_enabled": True,
            "standardized_nudges_misinfo": True,
            "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": True,
            "responsive_web_grok_image_annotation_enabled": True,
            "responsive_web_grok_imagine_annotation_enabled": True,
            "responsive_web_grok_community_note_auto_translation_is_enabled": False,
            "responsive_web_enhance_cards_enabled": False
        }
        
        # 构建cookies字符串
        cookie_str = '; '.join([f'{c.name}={c.value}' for c in self.session.cookies])
        
        params = {
            'variables': json.dumps(variables),
            'features': json.dumps(features),
            'fieldToggles': json.dumps({"withArticlePlainText": False})
        }
        
        headers = {
            'accept': '*/*',
            'accept-language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'authorization': 'Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA',
            'content-type': 'application/json',
            'cookie': cookie_str,
            'referer': 'https://x.com/',
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36',
            'x-csrf-token': ct0,
            'x-twitter-active-user': 'yes',
            'x-twitter-auth-type': 'OAuth2Session',
            'x-twitter-client-language': 'zh-cn',
        }
        
        try:
            response = requests.get(url, params=params, headers=headers, timeout=30)
            if response.status_code == 200:
                data = response.json()
                tweets, next_cursor = self._parse_tweets(data)
                return tweets, next_cursor
            elif response.status_code == 401:
                logger.error("Cookie 已过期")
            elif response.status_code == 429:
                logger.warning("请求过于频繁")
            else:
                logger.error(f"获取推文失败: 状态码 {response.status_code}")
        except Exception as e:
            logger.error(f"获取推文失败: {e}")
        
        return [], None
    
    def _parse_tweets(self, data: dict) -> Tuple[List[Dict], Optional[str]]:
        """解析推文数据"""
        tweets = []
        next_cursor = None
        
        try:
            # 正确路径: data.user.result.timeline.timeline.instructions
            instructions = data.get("data", {}).get("user", {}).get("result", {}).get("timeline", {}).get("timeline", {}).get("instructions", [])
            
            for instruction in instructions:
                if instruction.get("type") == "TimelineAddEntries":
                    entries = instruction.get("entries", [])
                    for entry in entries:
                        content = entry.get("content", {})
                        entry_type = content.get("entryType")
                        
                        # 获取下一页 cursor
                        if entry_type == "TimelineTimelineCursor":
                            if content.get("cursorType") == "Bottom":
                                next_cursor = content.get("value")
                            continue
                        
                        # 解析推文 - 使用 entryType 判断
                        if entry_type == "TimelineTimelineItem":
                            tweet = self._extract_tweet(entry)
                            if tweet:
                                tweets.append(tweet)
        except Exception as e:
            logger.error(f"解析推文失败: {e}")
        
        return tweets, next_cursor
    
    def _extract_tweet(self, entry: dict) -> Optional[Dict]:
        """提取单条推文 - 使用旧版解析逻辑"""
        try:
            content = entry.get("content", {})
            item_content = content.get("itemContent", {})
            
            # 检查是否为 TimelineTweet
            if item_content.get("itemType") != "TimelineTweet":
                return None
            
            tweet_results = item_content.get("tweet_results", {})
            result = tweet_results.get("result", {})
            
            typename = result.get("__typename", "")
            
            # 支持 Tweet 和 TweetWithVisibilityResults
            if typename not in ["Tweet", "TweetWithVisibilityResults"]:
                return None
            
            # 处理 TweetWithVisibilityResults
            if typename == "TweetWithVisibilityResults":
                result = result.get("tweet", result)
            
            if not result:
                return None
            
            legacy = result.get("legacy", {})
            
            # 检测是否为转发
            is_retweet = legacy.get("full_text", "").startswith("RT @") or "retweeted_status_result" in result
            
            # 基本信息
            tweet = {
                "id": legacy.get("id_str"),
                "text": legacy.get("full_text", ""),
                "created_at": legacy.get("created_at"),
                "retweet_count": legacy.get("retweet_count", 0),
                "favorite_count": legacy.get("favorite_count", 0),
                "is_retweet": is_retweet,
                "media": []
            }
            
            # 解析媒体 - 对于转帖，需要从原推文中获取媒体
            extended_entities = legacy.get("extended_entities", {})
            media_list = extended_entities.get("media", [])
            
            # 如果是转帖，尝试从原推文获取媒体和原作者信息
            if is_retweet:
                # retweeted_status_result 可能在 result 顶层或 legacy 中
                retweeted = result.get("retweeted_status_result", {})
                if not retweeted:
                    retweeted = legacy.get("retweeted_status_result", {})
                
                # 调试日志
                logger.info(f"转发推文: retweeted_status_result 存在={bool(retweeted)}, result keys={list(result.keys())}")
                logger.info(f"retweeted 结构: keys={list(retweeted.keys()) if isinstance(retweeted, dict) else type(retweeted)}")
                
                rt_result = retweeted.get("result", {})
                logger.info(f"rt_result keys: {list(rt_result.keys()) if rt_result else 'empty'}")
                
                # 处理 TweetWithVisibilityResults 类型
                if rt_result.get("__typename") == "TweetWithVisibilityResults":
                    rt_tweet = rt_result.get("tweet", {})
                    logger.info(f"rt_tweet keys (from TweetWithVisibilityResults): {list(rt_tweet.keys()) if rt_tweet else 'empty'}")
                    rt_result = rt_tweet
                
                rt_legacy = rt_result.get("legacy", {})
                
                # 获取原推文 ID
                original_tweet_id = rt_legacy.get("id_str")
                logger.info(f"原推文 ID: {original_tweet_id}")
                
                # 获取原作者信息 - 从 rt_result.core.user_results.result 获取
                rt_core = rt_result.get("core", {})
                rt_user_results = rt_core.get("user_results", {})
                rt_user = rt_user_results.get("result", {})
                
                # screen_name 可能在 legacy 中，或者直接在 result 中
                rt_user_legacy = rt_user.get("legacy", {})
                if rt_user_legacy:
                    original_author = rt_user_legacy.get("screen_name", "")
                    original_author_name = rt_user_legacy.get("name", "")
                else:
                    # 尝试从 rt_user.core 再次获取嵌套的用户信息
                    nested_core = rt_user.get("core", {})
                    nested_user = nested_core.get("user_results", {}).get("result", {}).get("legacy", {})
                    original_author = nested_user.get("screen_name", "")
                    original_author_name = nested_user.get("name", "")
                
                logger.info(f"原作者: @{original_author} ({original_author_name})")
                
                # 保存原推文信息
                if original_tweet_id and original_author:
                    tweet["original_tweet_id"] = original_tweet_id
                    tweet["original_author"] = original_author
                    tweet["original_author_name"] = original_author_name
                    tweet["original_url"] = f"https://twitter.com/{original_author}/status/{original_tweet_id}"
                
                # 检查转发推文是否被截断，如果是则获取完整内容
                # 即使 original_author 为空也尝试获取完整内容
                if original_tweet_id and self._is_truncated(tweet["text"]):
                    logger.info(f"转发推文被截断，调用 TweetDetail 获取完整内容: {original_tweet_id}")
                    full_text = self._get_tweet_detail(original_tweet_id)
                    if full_text:
                        # 从原文本中提取 RT @用户: 前缀，或者用已知的 original_author
                        import re
                        rt_prefix_match = re.match(r'^(RT @\w+:\s*)', tweet["text"])
                        if rt_prefix_match:
                            rt_prefix = rt_prefix_match.group(1)
                        elif original_author:
                            rt_prefix = f"RT @{original_author}: "
                        else:
                            rt_prefix = "RT: "
                        tweet["text"] = rt_prefix + full_text
                        logger.info(f"已更新为完整内容")
                
                # 获取媒体
                if not media_list:
                    rt_extended = rt_legacy.get("extended_entities", {})
                    media_list = rt_extended.get("media", [])
            
            for media in media_list:
                media_type = media.get("type")
                
                if media_type == "photo":
                    tweet["media"].append({
                        "type": "photo",
                        "url": media.get("media_url_https")
                    })
                elif media_type == "video" or media_type == "animated_gif":
                    video_info = media.get("video_info", {})
                    variants = video_info.get("variants", [])
                    
                    # 获取最高质量的视频
                    mp4_variants = [v for v in variants if v.get("content_type") == "video/mp4"]
                    if mp4_variants:
                        best_video = max(mp4_variants, key=lambda x: x.get("bitrate", 0))
                        # 获取高清缩略图 (添加 ?format=jpg&name=large 参数)
                        thumb_url = media.get("media_url_https", "")
                        if thumb_url and "?" not in thumb_url:
                            thumb_url = f"{thumb_url}?format=jpg&name=large"
                        tweet["media"].append({
                            "type": "video",
                            "url": best_video.get("url"),
                            "thumbnail": thumb_url
                        })
            
            # 对于非转发推文，检查是否被截断
            if not is_retweet and self._is_truncated(tweet["text"]):
                logger.info(f"推文被截断，调用 TweetDetail 获取完整内容: {tweet['id']}")
                full_text = self._get_tweet_detail(tweet["id"])
                if full_text:
                    tweet["text"] = full_text
                    logger.info(f"已更新为完整内容")
            
            return tweet
            
        except Exception as e:
            logger.error(f"提取推文失败: {e}")
            return None
    
    def _is_truncated(self, text: str) -> bool:
        """检查文本是否被截断"""
        return '…' in text or text.endswith('...')
    
    def _get_tweet_detail(self, tweet_id: str) -> Optional[str]:
        """用 TweetDetail API 获取推文完整内容"""
        # 从 cookies 获取 ct0
        ct0 = ''
        for cookie in self.session.cookies:
            if cookie.name == 'ct0':
                ct0 = cookie.value
                break
        
        url = "https://x.com/i/api/graphql/_NvJCnIjOW__EP5-RF197A/TweetDetail"
        
        features = {
            "rweb_video_screen_enabled": False,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": True,
            "responsive_web_enhance_cards_enabled": False
        }
        
        variables = {
            "focalTweetId": tweet_id,
            "with_rux_injections": False,
            "rankingMode": "Relevance",
            "includePromotedContent": True,
            "withCommunity": True,
            "withQuickPromoteEligibilityTweetFields": True,
            "withBirdwatchNotes": True,
            "withVoice": True
        }
        
        params = {
            'variables': json.dumps(variables),
            'features': json.dumps(features),
            'fieldToggles': json.dumps({"withArticleRichContentState": True, "withArticlePlainText": False, "withGrokAnalyze": False, "withDisallowedReplyControls": False})
        }
        
        cookie_str = '; '.join([f'{c.name}={c.value}' for c in self.session.cookies])
        headers = {
            'authorization': 'Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA',
            'cookie': cookie_str,
            'x-csrf-token': ct0,
            'x-twitter-auth-type': 'OAuth2Session',
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'x-twitter-active-user': 'yes',
        }
        
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                for inst in data.get('data', {}).get('threaded_conversation_with_injections_v2', {}).get('instructions', []):
                    if inst.get('type') == 'TimelineAddEntries':
                        for entry in inst.get('entries', []):
                            if entry.get('entryId', '').startswith('tweet-'):
                                result = entry.get('content', {}).get('itemContent', {}).get('tweet_results', {}).get('result', {})
                                if result.get('__typename') == 'TweetWithVisibilityResults':
                                    result = result.get('tweet', result)
                                full_text = result.get('legacy', {}).get('full_text', '')
                                if full_text:
                                    logger.info(f"TweetDetail 获取完整内容成功: {tweet_id}")
                                    return full_text
            else:
                logger.warning(f"TweetDetail API 返回状态码: {resp.status_code}")
        except Exception as e:
            logger.error(f"TweetDetail 获取失败: {e}")
        
        return None
    
    def _is_truncated(self, text: str) -> bool:
        """检查文本是否被截断"""
        if not text:
            return False
        return '…' in text or text.endswith('...') or text.endswith('…')

    def _get_tweet_detail(self, tweet_id: str) -> Optional[str]:
        """使用 TweetDetail API 获取更完整的推文正文"""
        ct0 = ''
        for cookie in self.session.cookies:
            if cookie.name == 'ct0':
                ct0 = cookie.value
                break

        url = "https://x.com/i/api/graphql/_NvJCnIjOW__EP5-RF197A/TweetDetail"

        features = {
            "rweb_video_screen_enabled": False,
            "profile_label_improvements_pcf_label_in_post_enabled": True,
            "responsive_web_graphql_timeline_navigation_enabled": True,
            "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
            "creator_subscriptions_tweet_preview_api_enabled": True,
            "longform_notetweets_consumption_enabled": True,
            "longform_notetweets_rich_text_read_enabled": True,
            "longform_notetweets_inline_media_enabled": True,
            "responsive_web_enhance_cards_enabled": False
        }

        variables = {
            "focalTweetId": tweet_id,
            "with_rux_injections": False,
            "rankingMode": "Relevance",
            "includePromotedContent": True,
            "withCommunity": True,
            "withQuickPromoteEligibilityTweetFields": True,
            "withBirdwatchNotes": True,
            "withVoice": True
        }

        params = {
            'variables': json.dumps(variables),
            'features': json.dumps(features),
            'fieldToggles': json.dumps({
                "withArticleRichContentState": True,
                "withArticlePlainText": False,
                "withGrokAnalyze": False,
                "withDisallowedReplyControls": False
            })
        }

        cookie_str = '; '.join([f'{c.name}={c.value}' for c in self.session.cookies])
        headers = {
            'authorization': 'Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA',
            'cookie': cookie_str,
            'x-csrf-token': ct0,
            'x-twitter-auth-type': 'OAuth2Session',
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'x-twitter-active-user': 'yes',
        }

        try:
            resp = requests.get(url, params=params, headers=headers, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                for inst in data.get('data', {}).get('threaded_conversation_with_injections_v2', {}).get('instructions', []):
                    if inst.get('type') != 'TimelineAddEntries':
                        continue
                    for entry in inst.get('entries', []):
                        if not entry.get('entryId', '').startswith('tweet-'):
                            continue
                        result = entry.get('content', {}).get('itemContent', {}).get('tweet_results', {}).get('result', {})
                        result = self._normalize_tweet_result(result)
                        full_text = self._get_note_tweet_text(result) or result.get('legacy', {}).get('full_text', '')
                        if full_text:
                            logger.info(f"TweetDetail 获取完整内容成功: {tweet_id}")
                            return full_text
            else:
                logger.warning(f"TweetDetail API 返回状态码: {resp.status_code}")
        except Exception as e:
            logger.error(f"TweetDetail 获取失败: {e}")

        return None

    def _extract_tweet(self, entry: dict) -> Optional[Dict]:
        """提取单条推文，优先保留完整正文和最高质量媒体"""
        try:
            content = entry.get("content", {})
            item_content = content.get("itemContent", {})
            if item_content.get("itemType") != "TimelineTweet":
                return None

            tweet_results = item_content.get("tweet_results", {})
            result = self._normalize_tweet_result(tweet_results.get("result", {}))
            if not result:
                return None

            legacy = result.get("legacy", {})
            tweet_id = result.get("rest_id") or legacy.get("id_str")
            if not tweet_id:
                return None

            author_result = result.get("core", {}).get("user_results", {}).get("result", {})
            author_username, author_name = self._get_user_identity(author_result)

            raw_text = self._get_note_tweet_text(result) or legacy.get("full_text", "")
            is_retweet = raw_text.startswith("RT @") or "retweeted_status_result" in result

            tweet = {
                "id": tweet_id,
                "text": self._clean_tweet_text(raw_text, legacy.get("entities", {})),
                "created_at": legacy.get("created_at"),
                "retweet_count": legacy.get("retweet_count", 0),
                "favorite_count": legacy.get("favorite_count", 0),
                "is_retweet": is_retweet,
                "author": author_username,
                "author_name": author_name,
                "tweet_url": f"https://x.com/{author_username}/status/{tweet_id}" if author_username else "",
                "media": []
            }

            media_legacy = legacy

            if is_retweet:
                retweeted = result.get("retweeted_status_result", {}) or legacy.get("retweeted_status_result", {})
                rt_result = self._normalize_tweet_result(retweeted.get("result", {}))
                rt_legacy = rt_result.get("legacy", {})
                original_tweet_id = rt_result.get("rest_id") or rt_legacy.get("id_str")
                rt_user = rt_result.get("core", {}).get("user_results", {}).get("result", {})
                original_author, original_author_name = self._get_user_identity(rt_user)

                if original_tweet_id and original_author:
                    tweet["original_tweet_id"] = original_tweet_id
                    tweet["original_author"] = original_author
                    tweet["original_author_name"] = original_author_name
                    tweet["original_url"] = f"https://twitter.com/{original_author}/status/{original_tweet_id}"

                if original_tweet_id and self._is_truncated(tweet["text"]):
                    logger.info(f"转发推文被截断，调用 TweetDetail 获取完整内容: {original_tweet_id}")
                    full_text = self._get_tweet_detail(original_tweet_id)
                    if full_text:
                        rt_prefix_match = re.match(r'^(RT @\w+:\s*)', raw_text)
                        if rt_prefix_match:
                            rt_prefix = rt_prefix_match.group(1)
                        elif original_author:
                            rt_prefix = f"RT @{original_author}: "
                        else:
                            rt_prefix = "RT: "
                        tweet["text"] = self._clean_tweet_text(rt_prefix + full_text, rt_legacy.get("entities", {}))
                        logger.info("已更新为完整内容")

                if not legacy.get("extended_entities", {}).get("media") and rt_legacy:
                    media_legacy = rt_legacy

            if not is_retweet and self._is_truncated(tweet["text"]):
                logger.info(f"推文被截断，调用 TweetDetail 获取完整内容: {tweet['id']}")
                full_text = self._get_tweet_detail(tweet["id"])
                if full_text:
                    tweet["text"] = self._clean_tweet_text(full_text, legacy.get("entities", {}))
                    logger.info("已更新为完整内容")

            tweet["media"] = self._extract_media_items(media_legacy)
            return tweet

        except Exception as e:
            logger.error(f"提取推文失败: {e}")
            return None

    def fetch_and_send_tweets(self, group_id: str, username: str,
                               max_tweets: int = None, video_only: bool = False,
                               cancel_flag: Event = None,
                               progress_callback = None,
                               until_time: str = None,
                               failed_tweet_recorder = None) -> tuple:
        """
        边获取边发送推文 - 分阶段下载发送
        1. 每页先并发下载所有视频（3个同时下载）
        2. 下载完成后按顺序发送
        
        Args:
            until_time: 继续同步时，只获取比这个时间更老的推文
        
        Returns:
            (sent_count, oldest_tweet_time) - 发送数量和最老推文时间
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed, wait
        import uuid
        from pathlib import Path
        
        # 获取用户信息
        user_info = self.get_user_info(username)
        if not user_info:
            logger.error(f"无法获取用户信息: {username}")
            return 0
        
        user_id = user_info["id"]
        user_name = user_info["name"]
        statuses_count = int(user_info.get("statuses_count") or 0)
        estimated_total_pages = 0
        if not until_time and not video_only and max_tweets is None and statuses_count > 0:
            target_tweets = min(statuses_count, max_tweets) if max_tweets else statuses_count
            estimated_total_pages = max(1, (target_tweets + TWEETS_PAGE_SIZE - 1) // TWEETS_PAGE_SIZE)
        
        # 获取或创建话题
        thread_id = self._get_or_create_topic(group_id, username, user_name)
        if thread_id is None:
            logger.error(f"无法创建话题: {username}")
            return 0
        
        sent_count = 0
        failed_count = 0
        cursor = None
        page = 0
        oldest_tweet_time = None  # 追踪本次同步的最老推文时间
        
        # videos 文件夹
        videos_dir = Path(__file__).parent.parent / "videos"
        videos_dir.mkdir(exist_ok=True)
        temp_files_lock = threading.Lock()
        active_temp_files = set()

        def track_temp_file(path):
            if not path:
                return
            with temp_files_lock:
                active_temp_files.add(path)

        def cleanup_temp_file(path):
            if not path:
                return
            try:
                if path.exists():
                    path.unlink()
            except Exception:
                pass
            finally:
                with temp_files_lock:
                    active_temp_files.discard(path)

        def cleanup_tracked_temp_files():
            with temp_files_lock:
                paths = list(active_temp_files)
            for path in paths:
                cleanup_temp_file(path)
        
        while True:
            # 检查取消标志
            if cancel_flag and cancel_flag.is_set():
                logger.info(f"同步 {username} 已取消")
                break
            
            # 获取一页推文
            page += 1
            
            # 回调：正在获取
            if progress_callback:
                progress_callback(
                    page=page,
                    sent=sent_count,
                    status="fetching",
                    page_total=estimated_total_pages,
                )
            
            tweets, next_cursor = self.fetch_tweets(user_id, cursor=cursor)

            if progress_callback:
                progress_callback(
                    page=page,
                    sent=sent_count,
                    status="fetched",
                    fetched=len(tweets),
                    page_total=estimated_total_pages,
                    fetch_latest_time=tweets[0].get("created_at") if tweets else "",
                    fetch_oldest_time=tweets[-1].get("created_at") if tweets else "",
                )
            
            # 调试日志
            logger.info(f"第{page}页获取到 {len(tweets)} 条推文")
            if tweets:
                logger.info(f"第一条推文时间: {tweets[0].get('created_at')}")
            
            if not tweets:
                break
            
            # 过滤推文
            filtered_tweets = []
            for tweet in tweets:
                # 如果是继续同步，跳过比 until_time 更新的推文
                if until_time and tweet.get('created_at'):
                    from email.utils import parsedate_to_datetime
                    try:
                        tweet_dt = parsedate_to_datetime(tweet['created_at'])
                        until_dt = parsedate_to_datetime(until_time)
                        logger.info(f"继续同步过滤: 推文时间={tweet['created_at']}, until_time={until_time}, 跳过={tweet_dt >= until_dt}")
                        if tweet_dt >= until_dt:
                            logger.debug(f"跳过较新推文: {tweet.get('id')} ({tweet.get('created_at')})")
                            continue
                    except Exception as e:
                        logger.error(f"解析时间失败: {e}")
                        pass
                
                # 如果只要视频，检查是否有视频
                if video_only:
                    has_video = any(m["type"] == "video" for m in tweet.get("media", []))
                    if not has_video:
                        logger.debug(f"跳过非视频推文: {tweet.get('id')}")
                        continue
                
                filtered_tweets.append(tweet)
            
            logger.info(f"第{page}页过滤后剩余 {len(filtered_tweets)} 条推文 (video_only={video_only})")
            
            if not filtered_tweets:
                # 没有符合条件的推文，获取下一页
                if next_cursor:
                    cursor = next_cursor
                    continue
                else:
                    break
            
            # 根据 max_tweets 限制本页要处理的推文数量
            remaining = max_tweets - sent_count if max_tweets else len(filtered_tweets)
            tweets_to_process = filtered_tweets[:remaining]
            total_in_page = len(tweets_to_process)
            
            # ========== 流水线处理：边下载边发送 ==========
            # 收集所有需要下载的视频任务
            download_tasks = []  # [{tweet_idx, media_idx, video_url, thumbnail_url}, ...]
            
            for tweet_idx, tweet in enumerate(tweets_to_process):
                for media_idx, media in enumerate(tweet.get("media", [])):
                    if media.get("type") == "video":
                        download_tasks.append({
                            "tweet_idx": tweet_idx,
                            "media_idx": media_idx,
                            "video_url": media.get("url"),
                            "thumbnail_url": media.get("thumbnail")
                        })
            
            # 下载结果存储: {(tweet_idx, media_idx): {"video_path": Path, "thumb_path": Path, "ready": Event}}
            downloaded_files = {}
            download_lock = threading.Lock()
            downloaded_count = [0]  # 用列表实现可变计数
            
            # 为每个视频创建就绪事件
            ready_events = {}  # {(tweet_idx, media_idx): Event}
            for task in download_tasks:
                key = (task["tweet_idx"], task["media_idx"])
                ready_events[key] = threading.Event()
            
            def download_one(task):
                """下载单个视频和缩略图"""
                if cancel_flag and cancel_flag.is_set():
                    return None
                
                key = (task["tweet_idx"], task["media_idx"])
                video_url = task["video_url"]
                thumbnail_url = task["thumbnail_url"]
                
                video_path = videos_dir / f"{uuid.uuid4().hex}.mp4"
                thumb_path = videos_dir / f"{uuid.uuid4().hex}.jpg"
                track_temp_file(video_path)
                track_temp_file(thumb_path)
                
                headers = {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                    'Referer': 'https://twitter.com/'
                }
                
                try:
                    # 下载视频
                    with requests.get(video_url, headers=headers, timeout=(30, 30), stream=True) as resp:
                        resp.raise_for_status()
                        with open(video_path, 'wb') as f:
                            for chunk in resp.iter_content(chunk_size=8192):
                                if cancel_flag and cancel_flag.is_set():
                                    raise RuntimeError("download cancelled")
                                if chunk:
                                    f.write(chunk)
                    
                    # 下载缩略图
                    thumb_downloaded = False
                    if thumbnail_url:
                        if cancel_flag and cancel_flag.is_set():
                            raise RuntimeError("download cancelled")
                        try:
                            resp = requests.get(thumbnail_url, headers=headers, timeout=30)
                            resp.raise_for_status()
                            with open(thumb_path, 'wb') as f:
                                f.write(resp.content)
                            thumb_downloaded = True
                        except:
                            pass
                    
                    # 统计下载流量
                    download_size = video_path.stat().st_size if video_path.exists() else 0
                    if thumb_downloaded and thumb_path.exists():
                        download_size += thumb_path.stat().st_size
                    
                    # 记录流量到数据库
                    if download_size > 0:
                        db.add_traffic_used(self.telegram_user_id, download_size)
                    
                    with download_lock:
                        downloaded_files[key] = {
                            "video_path": video_path,
                            "thumb_path": thumb_path if thumb_downloaded else None,
                            "download_size": download_size  # 记录下载大小用于后续上传统计
                        }
                        downloaded_count[0] += 1
                        # 回调：下载进度
                        if progress_callback:
                            progress_callback(
                                page=page, 
                                sent=sent_count, 
                                status="downloading",
                                current=downloaded_count[0],
                                total_in_page=len(download_tasks) if download_tasks else total_in_page,
                                page_total=estimated_total_pages,
                            )
                    
                    # 标记该视频已就绪
                    ready_events[key].set()
                    return key
                    
                except Exception as e:
                    logger.error(f"下载视频失败: {e}")
                    # 清理失败的文件
                    cleanup_temp_file(video_path)
                    cleanup_temp_file(thumb_path)
                    # 即使失败也要标记就绪，避免发送线程一直等待
                    ready_events[key].set()
                    return None
            
            # 启动下载线程池（后台运行）
            executor = ThreadPoolExecutor(max_workers=3)
            download_futures = []
            if download_tasks:
                for task in download_tasks:
                    future = executor.submit(download_one, task)
                    download_futures.append(future)
            
            # ========== 按顺序发送（边等待边发送）==========
            try:
                for i, tweet in enumerate(tweets_to_process):
                    if cancel_flag and cancel_flag.is_set():
                        break
                    
                    # 收集这条推文需要的视频
                    tweet_video_keys = []
                    for media_idx, media in enumerate(tweet.get("media", [])):
                        if media.get("type") == "video":
                            tweet_video_keys.append((i, media_idx))
                    
                    # 等待这条推文的所有视频下载完成
                    for key in tweet_video_keys:
                        if key in ready_events:
                            ready_events[key].wait(timeout=600)  # 最多等10分钟
                    
                    # 回调：发送进度
                    if progress_callback:
                        progress_callback(
                            page=page, 
                            sent=sent_count, 
                            status="sending",
                            current=i + 1,
                            total_in_page=total_in_page,
                            page_total=estimated_total_pages,
                            current_tweet_time=tweet.get("created_at", ""),
                        )
                    
                    # 准备媒体（替换视频为本地文件路径）
                    tweet_copy = tweet.copy()
                    prepared_media = []
                    
                    for media_idx, media in enumerate(tweet.get("media", [])):
                        if media.get("type") == "video":
                            key = (i, media_idx)
                            if key in downloaded_files:
                                # 使用已下载的文件
                                prepared_media.append({
                                    "type": "video",
                                    "local_path": downloaded_files[key]["video_path"],
                                    "thumb_path": downloaded_files[key]["thumb_path"],
                                    "url": media.get("url"),
                                    "thumbnail": media.get("thumbnail")
                                })
                            else:
                                # 下载失败，保持原样（会回退到实时下载）
                                prepared_media.append(media)
                        else:
                            prepared_media.append(media)
                    
                    tweet_copy["media"] = prepared_media
                    
                    # 发送推文
                    logger.info(f"正在发送第{i+1}条推文: {tweet.get('created_at')}")
                    success = self._send_tweet_with_retry(group_id, thread_id, tweet_copy, max_attempts=3)
                    if success:
                        sent_count += 1
                        logger.info(f"发送成功: {tweet.get('created_at')}")
                        
                        # 回调：发送成功
                        if progress_callback:
                            progress_callback(
                                page=page,
                                sent=sent_count,
                                status="sent",
                                page_total=estimated_total_pages,
                            )
                        
                        # 更新最后推文时间（用于增量更新）
                        if tweet.get("created_at"):
                            db.update_last_tweet_time(
                                self.telegram_user_id, group_id, username, 
                                tweet["created_at"]
                            )
                            # 更新最老推文时间（用于继续同步）
                            oldest_tweet_time = tweet["created_at"]
                        
                        # 记录上传流量（视频上传消耗与下载相同）
                        for key in tweet_video_keys:
                            if key in downloaded_files:
                                upload_size = downloaded_files[key].get("download_size", 0)
                                if upload_size > 0:
                                    db.add_traffic_used(self.telegram_user_id, upload_size)
                    else:
                        failed_count += 1
                        if failed_tweet_recorder:
                            failed_tweet_recorder(username, user_name, tweet)
                        if progress_callback:
                            progress_callback(
                                page=page,
                                sent=sent_count,
                                status="failed",
                                current=i + 1,
                                total_in_page=total_in_page,
                                failed=failed_count,
                                page_total=estimated_total_pages,
                                current_tweet_time=tweet.get("created_at", ""),
                            )
                    
                    # 清理已发送视频的本地文件
                    for key in tweet_video_keys:
                        if key in downloaded_files:
                            cleanup_temp_file(downloaded_files[key].get("video_path"))
                            cleanup_temp_file(downloaded_files[key].get("thumb_path"))
                    
                    # 检查流量是否耗尽
                    if not db.check_traffic_available(self.telegram_user_id):
                        logger.warning(f"用户 {self.telegram_user_id} 流量已耗尽，停止同步")
                        break
                    
                    # 检查是否达到最大数量
                    if max_tweets and sent_count >= max_tweets:
                        break
                    
                    # 延迟避免触发限制
                    time.sleep(SYNC_DELAY)
                    
            finally:
                # 关闭线程池
                executor.shutdown(wait=False, cancel_futures=True)
                if download_futures:
                    try:
                        wait(download_futures, timeout=5)
                    except Exception:
                        pass
                
                # 清理任何残留的下载文件
                cleanup_tracked_temp_files()
            
            # 检查是否达到最大数量
            if max_tweets and sent_count >= max_tweets:
                break
            
            # 获取下一页
            if next_cursor:
                cursor = next_cursor
            else:
                break
        
        return sent_count, oldest_tweet_time
    
    def _send_tweet_with_local(self, group_id: str, thread_id: int, tweet: dict) -> bool:
        """发送推文到 Telegram（支持本地视频文件）"""
        caption, reply_markup = self._build_tweet_caption(tweet)
        media = tweet.get("media", [])
        
        try:
            if media:
                # 发送媒体
                if len(media) == 1:
                    return self._send_single_media_local(group_id, thread_id, media[0], caption, reply_markup)
                else:
                    return self._send_media_group_local(group_id, thread_id, media, caption, reply_markup)
            else:
                # 只发送文本
                return self._send_text(group_id, thread_id, caption, reply_markup)
        except Exception as e:
            logger.error(f"发送推文失败: {e}")
            return False
    
    def _send_single_media_local(self, group_id: str, thread_id: int, media: dict, caption: str, reply_markup: Optional[Dict] = None) -> bool:
        """发送单个媒体（支持本地视频文件）"""
        media_type = media.get("type")
        
        if media_type == "photo":
            media_url = media.get("url")
            url = f"{TELEGRAM_API}/sendPhoto"
            data = {
                "chat_id": group_id,
                "message_thread_id": thread_id,
                "photo": media_url,
                "caption": caption[:1024]
            }
            if reply_markup:
                data["reply_markup"] = reply_markup
            try:
                response = requests.post(url, json=data, timeout=60)
                if response.status_code == 200 and response.json().get("ok"):
                    return True
                else:
                    logger.error(f"发送图片失败: {response.status_code} - {response.text[:200]}")
                    return False
            except Exception as e:
                logger.error(f"发送图片异常: {e}")
                return False
                
        elif media_type == "video":
            # 检查是否有本地文件
            local_path = media.get("local_path")
            thumb_path = media.get("thumb_path")
            
            if local_path and local_path.exists():
                # 使用本地文件上传
                return self._upload_local_video(group_id, thread_id, local_path, thumb_path, caption, reply_markup)
            else:
                # 回退到下载上传
                video_url = media.get("url")
                thumbnail_url = media.get("thumbnail")
                return self._download_and_send_video(group_id, thread_id, video_url, caption, thumbnail_url, reply_markup)
        else:
            return False
    
    def _upload_local_video(self, group_id: str, thread_id: int, video_path, thumb_path, caption: str, reply_markup: Optional[Dict] = None) -> bool:
        """上传本地视频文件到 Telegram（流式上传，低内存占用）"""
        from requests_toolbelt import MultipartEncoder, MultipartEncoderMonitor
        
        try:
            # 检查文件大小
            file_size = video_path.stat().st_size
            logger.info(f"准备上传视频: {file_size / 1024 / 1024:.1f} MB")
            
            # 最大允许 2GB (Local Bot API 限制)
            if file_size > 2 * 1024 * 1024 * 1024:
                logger.warning(f"视频过大 ({file_size / 1024 / 1024:.1f} MB)，超过 2GB 限制，跳过")
                return False
            
            # 根据文件大小选择 API
            if file_size > 50 * 1024 * 1024:
                local_api = get_local_telegram_api()
                if not local_api:
                    logger.error("未配置 Local Bot API，无法上传超过 50MB 的视频")
                    return False
                api_url = f"{local_api}/sendVideo"
                logger.info(f"使用 Local Bot API 上传大文件 ({file_size / 1024 / 1024:.1f} MB)")
            else:
                api_url = f"{TELEGRAM_API}/sendVideo"
            
            logger.info(f"开始流式上传...")
            
            # 进度回调
            last_percent = [0]
            def progress_callback(monitor):
                percent = int(monitor.bytes_read * 100 / monitor.len)
                if percent >= last_percent[0] + 10:
                    last_percent[0] = (percent // 10) * 10
                    logger.info(f"上传进度: {last_percent[0]}% ({monitor.bytes_read / 1024 / 1024:.1f}/{monitor.len / 1024 / 1024:.1f} MB)")
            
            # 构建 multipart 数据（流式）
            video_file = open(video_path, 'rb')
            fields = {
                'chat_id': group_id,
                'message_thread_id': str(thread_id),
                'caption': caption[:1024],
                'supports_streaming': 'true',
                'video': ('video.mp4', video_file, 'video/mp4')
            }
            if reply_markup:
                fields['reply_markup'] = json.dumps(reply_markup, ensure_ascii=False)
            
            # 如果有缩略图
            thumb_file = None
            if thumb_path and thumb_path.exists():
                thumb_file = open(thumb_path, 'rb')
                fields['thumbnail'] = ('thumb.jpg', thumb_file, 'image/jpeg')
            
            try:
                encoder = MultipartEncoder(fields=fields)
                monitor = MultipartEncoderMonitor(encoder, progress_callback)
                
                # 根据文件大小调整超时（每 MB 约 60秒，最少 300秒，最多 7200秒）
                timeout = min(7200, max(300, file_size // (15 * 1024)))
                
                headers = {'Content-Type': monitor.content_type}
                response = requests.post(api_url, data=monitor, headers=headers, timeout=timeout)
                
                if response.status_code == 200 and response.json().get("ok"):
                    logger.info("视频上传成功")
                    return True
                else:
                    logger.error(f"视频上传失败: {response.status_code} - {response.text[:200]}")
                    return False
            finally:
                video_file.close()
                if thumb_file:
                    thumb_file.close()
                    
        except Exception as e:
            logger.error(f"上传视频失败: {e}")
            return False
    
    def _send_media_group_local(self, group_id: str, thread_id: int, media_list: list, caption: str, reply_markup: Optional[Dict] = None) -> bool:
        """发送媒体组（支持本地视频文件）- 作为一组发送"""
        from requests_toolbelt import MultipartEncoder
        
        try:
            # 准备媒体列表和文件
            media_items = []
            files_to_upload = {}  # {attach_name: (filename, file_handle, mime_type)}
            file_handles = []  # 保存文件句柄以便后续关闭
            attach_idx = 0
            
            for i, media in enumerate(media_list[:10]):
                media_type = media.get("type")
                
                if media_type == "photo":
                    # 图片直接使用 URL
                    item = {"type": "photo", "media": media.get("url")}
                    
                elif media_type == "video":
                    # 视频：检查是否有本地文件
                    local_path = media.get("local_path")
                    if local_path and local_path.exists():
                        # 使用本地文件
                        attach_name = f"video_{attach_idx}"
                        attach_idx += 1
                        
                        fh = open(local_path, 'rb')
                        file_handles.append(fh)
                        files_to_upload[attach_name] = ('video.mp4', fh, 'video/mp4')
                        
                        item = {"type": "video", "media": f"attach://{attach_name}", "supports_streaming": True}
                        
                        # 如果有缩略图
                        thumb_path = media.get("thumb_path")
                        if thumb_path and thumb_path.exists():
                            thumb_name = f"thumb_{attach_idx}"
                            attach_idx += 1
                            th = open(thumb_path, 'rb')
                            file_handles.append(th)
                            files_to_upload[thumb_name] = ('thumb.jpg', th, 'image/jpeg')
                            item["thumbnail"] = f"attach://{thumb_name}"
                    else:
                        # 使用 URL
                        item = {"type": "video", "media": media.get("url"), "supports_streaming": True}
                else:
                    continue
                
                # 只给第一个媒体添加 caption
                if i == 0:
                    item["caption"] = caption[:1024]
                
                media_items.append(item)
            
            if not media_items:
                return False
            
            # 选择 API（有本地文件时使用 Local Bot API）
            has_local_files = len(files_to_upload) > 0
            
            # 计算总文件大小
            total_size = 0
            for path_info in [media.get("local_path") for media in media_list if media.get("local_path")]:
                if path_info and path_info.exists():
                    total_size += path_info.stat().st_size
            
            if has_local_files and total_size > 50 * 1024 * 1024:
                local_api = get_local_telegram_api()
                if not local_api:
                    logger.error("未配置 Local Bot API，无法发送超过 50MB 的媒体组")
                    return False
                api_url = f"{local_api}/sendMediaGroup"
                logger.info(f"使用 Local Bot API 发送媒体组 ({total_size / 1024 / 1024:.1f} MB)")
            else:
                api_url = f"{TELEGRAM_API}/sendMediaGroup"
            
            # 构建请求
            fields = {
                'chat_id': group_id,
                'message_thread_id': str(thread_id),
                'media': json.dumps(media_items)
            }
            
            # 添加文件
            fields.update(files_to_upload)
            
            try:
                if has_local_files:
                    # 使用 multipart 上传
                    encoder = MultipartEncoder(fields=fields)
                    timeout = min(3600, max(300, total_size // (15 * 1024)))
                    headers = {'Content-Type': encoder.content_type}
                    response = requests.post(api_url, data=encoder, headers=headers, timeout=timeout)
                else:
                    # 无本地文件，普通请求
                    response = requests.post(api_url, data=fields, timeout=60)
                
                if response.status_code == 200 and response.json().get("ok"):
                    logger.info(f"媒体组发送成功 ({len(media_items)} 个媒体)")
                    self._send_link_button_message(group_id, thread_id, reply_markup)
                    return True
                else:
                    logger.error(f"媒体组发送失败: {response.status_code} - {response.text[:200]}")
                    return False
                    
            finally:
                # 关闭所有文件句柄
                for fh in file_handles:
                    try:
                        fh.close()
                    except:
                        pass
                        
        except Exception as e:
            logger.error(f"发送媒体组失败: {e}")
            return False
    
    def check_new_tweets(self, group_id: str, username: str, video_only: bool = False) -> int:
        """
        检查并发送新推文（用于每时更新）
        只发送比上次更新时间更新的推文
        返回发送的推文数量
        """
        from datetime import datetime
        
        # 获取用户信息
        user_info = self.get_user_info(username)
        if not user_info:
            logger.error(f"无法获取用户信息: {username}")
            return 0
        
        twitter_user_id = user_info["id"]
        user_name = user_info["name"]
        
        # 获取或创建话题
        thread_id = self._get_or_create_topic(group_id, username, user_name)
        if thread_id is None:
            logger.error(f"无法创建话题: {username}")
            return 0
        
        # 获取上次更新时间
        last_tweet_time = db.get_last_tweet_time(self.telegram_user_id, group_id, username)
        
        # 获取最新推文（只获取第一页，通常足够）
        tweets, _ = self.fetch_tweets(twitter_user_id, cursor=None)
        if not tweets:
            logger.info(f"@{username} 没有新推文")
            return 0
        
        sent_count = 0
        new_tweets = []
        
        # 解析上次更新时间
        last_time_parsed = None
        if last_tweet_time:
            try:
                # Twitter 时间格式: "Sat Jan 04 10:30:00 +0000 2026"
                from email.utils import parsedate_to_datetime
                last_time_parsed = parsedate_to_datetime(last_tweet_time)
            except:
                logger.warning(f"无法解析上次更新时间: {last_tweet_time}")
        
        # 筛选新推文
        for tweet in tweets:
            
            tweet_time_str = tweet.get("created_at")
            
            # 如果有上次更新时间，只获取更新的推文
            if last_time_parsed and tweet_time_str:
                try:
                    tweet_time = parsedate_to_datetime(tweet_time_str)
                    if tweet_time <= last_time_parsed:
                        continue
                except:
                    pass
            
            # 如果只要视频，检查是否有视频
            if video_only:
                has_video = any(m["type"] == "video" for m in tweet.get("media", []))
                if not has_video:
                    continue
            
            new_tweets.append(tweet)
        
        if not new_tweets:
            logger.info(f"@{username} 没有新推文")
            return 0
        
        logger.info(f"@{username} 发现 {len(new_tweets)} 条新推文")
        
        # 按时间顺序发送（旧的先发）
        new_tweets.reverse()
        
        for tweet in new_tweets:
            success = self._send_tweet(group_id, thread_id, tweet)
            if success:
                sent_count += 1
                
                # 更新最后推文时间
                if tweet.get("created_at"):
                    db.update_last_tweet_time(
                        self.telegram_user_id, group_id, username, 
                        tweet["created_at"]
                    )
            
            # 延迟
            time.sleep(SYNC_DELAY)
        
        return sent_count
    
    def _get_or_create_topic(self, group_id: str, username: str, user_name: str) -> Optional[int]:
        """获取或创建 Telegram 话题"""
        # 先查询已存在的话题
        thread_id = db.get_topic(self.telegram_user_id, group_id, username)
        logger.info(f"查询话题: {username}, 数据库中的 thread_id={thread_id}")
        
        if thread_id:
            # 验证话题是否仍然存在
            exists = self._verify_topic_exists(group_id, thread_id)
            logger.info(f"话题 {thread_id} 验证结果: {'存在' if exists else '不存在'}")
            
            if exists:
                return thread_id
            else:
                # 话题已被删除，清除数据库记录
                logger.info(f"话题 {thread_id} 已被删除，正在清除记录并重新创建")
                db.delete_topic(self.telegram_user_id, group_id, username)
        
        # 创建新话题
        logger.info(f"正在为 @{username} 创建新话题...")
        url = f"{TELEGRAM_API}/createForumTopic"
        data = {
            "chat_id": group_id,
            "name": user_name
        }
        
        # 重试3次
        for retry in range(3):
            try:
                response = requests.post(url, json=data, timeout=30)
                logger.info(f"创建话题响应 (尝试{retry+1}): {response.status_code}, {response.text[:200]}")
                if response.status_code == 200:
                    result = response.json()
                    if result.get("ok"):
                        thread_id = result["result"]["message_thread_id"]
                        db.save_topic(self.telegram_user_id, group_id, username, thread_id, user_name)
                        logger.info(f"话题创建成功: {username} -> {thread_id}")
                        return thread_id
                    else:
                        logger.error(f"创建话题返回错误: {result}")
                        break  # API 错误不重试
            except Exception as e:
                logger.warning(f"创建话题失败 (尝试{retry+1}/3): {e}")
                if retry < 2:
                    time.sleep(2)  # 等待2秒后重试
        
        return None
    
    def _verify_topic_exists(self, group_id: str, thread_id: int) -> bool:
        """验证话题是否存在"""
        try:
            # 使用 sendMessage 发送测试消息来验证，然后立即删除
            url = f"{TELEGRAM_API}/sendMessage"
            data = {
                "chat_id": group_id,
                "message_thread_id": thread_id,
                "text": "📋"  # 发送一个测试消息
            }
            response = requests.post(url, json=data, timeout=10)
            result = response.json()
            logger.debug(f"验证话题 {thread_id} 响应: {result}")
            
            if result.get("ok"):
                # 消息发送成功，话题存在，删除测试消息
                try:
                    msg_id = result["result"]["message_id"]
                    delete_url = f"{TELEGRAM_API}/deleteMessage"
                    requests.post(delete_url, json={
                        "chat_id": group_id,
                        "message_id": msg_id
                    }, timeout=5)
                except:
                    pass
                return True
            else:
                # 检查错误描述
                error_desc = result.get("description", "").lower()
                logger.info(f"话题 {thread_id} 验证失败: {error_desc}")
                return False
        except Exception as e:
            logger.debug(f"验证话题时出错: {e}")
            return True  # 网络错误时假定话题存在

    def _build_tweet_reply_markup(self, tweet: dict) -> Optional[Dict]:
        """为推文构建跳转按钮。"""
        target_url = tweet.get("original_url") or tweet.get("tweet_url")
        if not target_url:
            return None
        return {
            "inline_keyboard": [[
                {"text": "查看原文", "url": target_url}
            ]]
        }

    def _build_tweet_caption(self, tweet: dict) -> Tuple[str, Optional[Dict]]:
        """统一构建发送文案和跳转按钮。"""
        text = tweet.get("text", "")
        created_at = tweet.get("created_at", "")
        is_retweet = tweet.get("is_retweet", False)

        text = re.sub(r'\s*(https://t\.co/\S+)', r'\n\1', text)

        if is_retweet:
            original_author = tweet.get("original_author", "")
            original_author_name = tweet.get("original_author_name", "")
            if original_author and original_author_name:
                text = re.sub(
                    rf'RT @{re.escape(original_author)}:\s*',
                    f'RT {original_author_name}:\n',
                    text
                )

        time_str = self._format_time(created_at)
        caption = text.strip()
        if time_str:
            caption = f"{caption}\n\n📅 {time_str}" if caption else f"📅 {time_str}"

        return caption, self._build_tweet_reply_markup(tweet)

    def _send_link_button_message(self, group_id: str, thread_id: int, reply_markup: Optional[Dict]) -> None:
        """媒体组无法直接附加按钮，补发一条按钮消息。"""
        if not reply_markup:
            return
        if not self._send_text(group_id, thread_id, "查看原文", reply_markup):
            logger.warning("补发原文按钮失败")

    def _send_tweet_with_retry(self, group_id: str, thread_id: int, tweet: dict,
                               max_attempts: int = 3) -> bool:
        """发送失败时自动重试 3 次。"""
        for attempt in range(1, max_attempts + 1):
            if self._send_tweet_with_local(group_id, thread_id, tweet):
                return True

            logger.warning(
                f"推文发送失败，准备重试: tweet_id={tweet.get('id')} attempt={attempt}/{max_attempts}"
            )
            if attempt < max_attempts:
                time.sleep(min(3, attempt))

        return False
    
    def _send_tweet(self, group_id: str, thread_id: int, tweet: dict) -> bool:
        """发送推文到 Telegram"""
        caption, reply_markup = self._build_tweet_caption(tweet)
        media = tweet.get("media", [])
        
        try:
            if media:
                # 发送媒体
                if len(media) == 1:
                    return self._send_single_media(group_id, thread_id, media[0], caption, reply_markup)
                else:
                    return self._send_media_group(group_id, thread_id, media, caption, reply_markup)
            else:
                # 只发送文本
                return self._send_text(group_id, thread_id, caption, reply_markup)
        except Exception as e:
            logger.error(f"发送推文失败: {e}")
            return False
    
    def _send_text(self, group_id: str, thread_id: int, text: str, reply_markup: Optional[Dict] = None) -> bool:
        """发送文本消息"""
        url = f"{TELEGRAM_API}/sendMessage"
        data = {
            "chat_id": group_id,
            "message_thread_id": thread_id,
            "text": text,
            "parse_mode": "HTML"
        }
        if reply_markup:
            data["reply_markup"] = reply_markup
        
        response = requests.post(url, json=data, timeout=30)
        return response.status_code == 200 and response.json().get("ok")
    
    def _send_single_media(self, group_id: str, thread_id: int, media: dict, caption: str, reply_markup: Optional[Dict] = None) -> bool:
        """发送单个媒体"""
        media_type = media.get("type")
        media_url = media.get("url")
        
        if media_type == "photo":
            url = f"{TELEGRAM_API}/sendPhoto"
            data = {
                "chat_id": group_id,
                "message_thread_id": thread_id,
                "photo": media_url,
                "caption": caption[:1024]
            }
            if reply_markup:
                data["reply_markup"] = reply_markup
            try:
                response = requests.post(url, json=data, timeout=60)
                if response.status_code == 200 and response.json().get("ok"):
                    return True
                else:
                    logger.error(f"发送图片失败: {response.status_code} - {response.text[:200]}")
                    return False
            except Exception as e:
                logger.error(f"发送图片异常: {e}")
                return False
                
        elif media_type == "video":
            # 视频使用下载后上传的方式，同时传递缩略图
            thumbnail_url = media.get("thumbnail")
            return self._download_and_send_video(group_id, thread_id, media_url, caption, thumbnail_url, reply_markup)
        else:
            return False
    
    def _download_and_send_video(self, group_id: str, thread_id: int, video_url: str, caption: str, thumbnail_url: str = None, reply_markup: Optional[Dict] = None) -> bool:
        """下载视频并上传到 Telegram（包含缩略图）"""
        import uuid
        from pathlib import Path
        
        # 创建 videos 文件夹
        videos_dir = Path(__file__).parent.parent / "videos"
        videos_dir.mkdir(exist_ok=True)
        
        # 生成临时文件名
        video_path = videos_dir / f"{uuid.uuid4().hex}.mp4"
        thumb_path = videos_dir / f"{uuid.uuid4().hex}.jpg"
        
        try:
            # 下载视频
            logger.info(f"正在下载视频: {video_url[:80]}...")
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                'Referer': 'https://twitter.com/'
            }
            
            resp = requests.get(video_url, headers=headers, timeout=300, stream=True)
            resp.raise_for_status()
            
            # 保存到文件
            with open(video_path, 'wb') as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)
            
            file_size = video_path.stat().st_size
            logger.info(f"视频下载完成: {file_size / 1024 / 1024:.2f} MB")
            
            # 检查文件大小（Telegram 限制 50MB）
            if file_size > 50 * 1024 * 1024:
                logger.warning(f"视频过大 ({file_size / 1024 / 1024:.1f} MB)，超过 50MB 限制")
                # 仍然尝试发送，可能会失败
            
            # 下载缩略图（如果有）
            thumb_downloaded = False
            if thumbnail_url:
                try:
                    logger.info(f"正在下载缩略图: {thumbnail_url[:60]}...")
                    resp = requests.get(thumbnail_url, headers=headers, timeout=30)
                    resp.raise_for_status()
                    with open(thumb_path, 'wb') as f:
                        f.write(resp.content)
                    thumb_downloaded = True
                    logger.info(f"缩略图下载完成: {thumb_path.stat().st_size / 1024:.1f} KB")
                except Exception as e:
                    logger.warning(f"下载缩略图失败: {e}")
            
            # 上传到 Telegram
            logger.info("正在上传视频到 Telegram...")
            url = f"{TELEGRAM_API}/sendVideo"
            
            if thumb_downloaded:
                # 同时上传视频和缩略图
                with open(video_path, 'rb') as vf, open(thumb_path, 'rb') as tf:
                    files = {
                        'video': ('video.mp4', vf, 'video/mp4'),
                        'thumbnail': ('thumb.jpg', tf, 'image/jpeg')
                    }
                    data = {
                        "chat_id": group_id,
                        "message_thread_id": thread_id,
                        "caption": caption[:1024],
                        "supports_streaming": "true"
                    }
                    if reply_markup:
                        data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
                    response = requests.post(url, data=data, files=files, timeout=300)
            else:
                # 只上传视频（无缩略图）
                with open(video_path, 'rb') as f:
                    files = {'video': ('video.mp4', f, 'video/mp4')}
                    data = {
                        "chat_id": group_id,
                        "message_thread_id": thread_id,
                        "caption": caption[:1024],
                        "supports_streaming": "true"
                    }
                    if reply_markup:
                        data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
                    response = requests.post(url, data=data, files=files, timeout=300)
            
            if response.status_code == 200 and response.json().get("ok"):
                logger.info("视频上传成功")
                return True
            else:
                logger.error(f"视频上传失败: {response.status_code} - {response.text[:200]}")
                return False
                
        except Exception as e:
            logger.error(f"下载/上传视频失败: {e}")
            return False
        finally:
            # 删除临时文件
            for path in [video_path, thumb_path]:
                try:
                    if path.exists():
                        path.unlink()
                        logger.debug(f"已删除临时文件: {path}")
                except Exception as e:
                    logger.warning(f"删除临时文件失败: {e}")
    
    def _send_media_group(self, group_id: str, thread_id: int, media_list: list, caption: str, reply_markup: Optional[Dict] = None) -> bool:
        """发送媒体组 - 视频使用下载上传方式确保清晰度"""
        # 检查是否包含视频
        has_video = any(m.get("type") == "video" for m in media_list)
        
        if has_video:
            # 包含视频时，逐个发送以确保视频使用下载上传方式
            success = True
            for i, media in enumerate(media_list[:10]):
                media_caption = caption if i == 0 else ""  # 只给第一个媒体添加 caption
                media_reply_markup = reply_markup if i == 0 else None
                if not self._send_single_media(group_id, thread_id, media, media_caption, media_reply_markup):
                    success = False
            return success
        else:
            # 纯图片媒体组使用原有逻辑
            url = f"{TELEGRAM_API}/sendMediaGroup"
            
            media_items = []
            for i, media in enumerate(media_list[:10]):
                media_type = media.get("type")
                media_url = media.get("url")
                
                if media_type == "photo":
                    item = {"type": "photo", "media": media_url}
                else:
                    continue
                
                # 只给第一个媒体添加 caption
                if i == 0:
                    item["caption"] = caption[:1024]
                    item["parse_mode"] = "HTML"
                
                media_items.append(item)
            
            if not media_items:
                return False
            
            data = {
                "chat_id": group_id,
                "message_thread_id": thread_id,
                "media": json.dumps(media_items)
            }
            
            try:
                response = requests.post(url, data=data, timeout=60)
                if response.status_code == 200 and response.json().get("ok"):
                    self._send_link_button_message(group_id, thread_id, reply_markup)
                    return True
                return False
            except Exception as e:
                logger.error(f"发送失败: {e}")
                return False
    
    def _format_time(self, twitter_time: str) -> str:
        """格式化 Twitter 时间为中文"""
        if not twitter_time:
            return ""
        
        try:
            # Twitter 时间格式: "Wed Oct 10 20:19:24 +0000 2018"
            dt = datetime.strptime(twitter_time, "%a %b %d %H:%M:%S %z %Y")
            
            # 转换为北京时间
            from datetime import timezone, timedelta
            beijing_tz = timezone(timedelta(hours=8))
            dt_beijing = dt.astimezone(beijing_tz)
            
            # 中文星期
            weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
            weekday = weekdays[dt_beijing.weekday()]
            
            return f"{dt_beijing.year}年{dt_beijing.month}月{dt_beijing.day}日 {weekday} {dt_beijing.hour:02d}:{dt_beijing.minute:02d}"
        except Exception:
            return twitter_time
    
    def _get_headers(self) -> dict:
        """获取 API 请求头"""
        return {
            "authorization": f"Bearer {self.bearer_token}",
            "x-twitter-auth-type": "OAuth2Session",
            "x-twitter-active-user": "yes",
            "x-twitter-client-language": "zh-cn",
            "content-type": "application/json",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
