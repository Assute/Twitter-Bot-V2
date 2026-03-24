"""
测试脚本：获取 @Lovvy222 的全部推文，保存到 JSON
"""
import sys
import os
import json
import io
import time
import requests

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import db

# 配置
TELEGRAM_USER_ID = 1927080058
TARGET_USERNAME = "Lovvy222"
OUTPUT_FILE = "Lovvy222_tweets.json"

FEATURES = '{"rweb_video_screen_enabled":false,"profile_label_improvements_pcf_label_in_post_enabled":true,"responsive_web_profile_redirect_enabled":false,"rweb_tipjar_consumption_enabled":true,"verified_phone_label_enabled":false,"creator_subscriptions_tweet_preview_api_enabled":true,"responsive_web_graphql_timeline_navigation_enabled":true,"responsive_web_graphql_skip_user_profile_image_extensions_enabled":false,"premium_content_api_read_enabled":false,"communities_web_enable_tweet_community_results_fetch":true,"c9s_tweet_anatomy_moderator_badge_enabled":true,"responsive_web_grok_analyze_button_fetch_trends_enabled":false,"responsive_web_grok_analyze_post_followups_enabled":true,"responsive_web_jetfuel_frame":true,"responsive_web_grok_share_attachment_enabled":true,"responsive_web_grok_annotations_enabled":false,"articles_preview_enabled":true,"responsive_web_edit_tweet_api_enabled":true,"graphql_is_translatable_rweb_tweet_is_translatable_enabled":true,"view_counts_everywhere_api_enabled":true,"longform_notetweets_consumption_enabled":true,"responsive_web_twitter_article_tweet_consumption_enabled":true,"tweet_awards_web_tipping_enabled":false,"responsive_web_grok_show_grok_translated_post":false,"responsive_web_grok_analysis_button_from_backend":true,"post_ctas_fetch_enabled":false,"creator_subscriptions_quote_tweet_preview_enabled":false,"freedom_of_speech_not_reach_fetch_enabled":true,"standardized_nudges_misinfo":true,"tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled":true,"longform_notetweets_rich_text_read_enabled":true,"longform_notetweets_inline_media_enabled":true,"responsive_web_grok_image_annotation_enabled":true,"responsive_web_grok_imagine_annotation_enabled":true,"responsive_web_grok_community_note_auto_translation_is_enabled":false,"responsive_web_enhance_cards_enabled":false}'


def get_session_and_headers():
    cookies_str = db.get_cookies(TELEGRAM_USER_ID)
    session = requests.Session()
    
    # 设置代理
    session.proxies = {
        'http': 'http://127.0.0.1:10808',
        'https': 'http://127.0.0.1:10808'
    }
    
    ct0 = ''
    
    for part in cookies_str.split(';'):
        part = part.strip()
        if '=' in part:
            name, value = part.split('=', 1)
            session.cookies.set(name.strip(), value.strip())
            if name.strip() == 'ct0':
                ct0 = value.strip()
    
    cookie_str = '; '.join([f'{c.name}={c.value}' for c in session.cookies])
    headers = {
        'authorization': 'Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA',
        'cookie': cookie_str,
        'x-csrf-token': ct0,
        'x-twitter-auth-type': 'OAuth2Session',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'x-twitter-active-user': 'yes',
    }
    return session, headers


def get_user_info(session, headers, username):
    """获取用户信息"""
    url = "https://x.com/i/api/graphql/xc8f1g7BYqr6VTzTbvNlGw/UserByScreenName"
    params = {
        'variables': json.dumps({"screen_name": username, "withSafetyModeUserFields": True}),
        'features': json.dumps({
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
        })
    }
    
    try:
        resp = session.get(url, params=params, headers=headers, timeout=30)
        print(f"[DEBUG] 状态码: {resp.status_code}")
        if resp.status_code == 200:
            data = resp.json()
            user_data = data.get("data", {}).get("user", {}).get("result", {})
            if user_data:
                legacy = user_data.get("legacy", {})
                return {
                    "id": user_data.get("rest_id"),
                    "username": legacy.get("screen_name"),
                    "name": legacy.get("name"),
                }
            else:
                print(f"[DEBUG] 响应内容: {json.dumps(data, ensure_ascii=False)[:500]}")
        else:
            print(f"[DEBUG] 响应内容: {resp.text[:500]}")
    except Exception as e:
        print(f"[DEBUG] 异常: {e}")
    return None


def fetch_tweets_page(session, headers, user_id, cursor=None):
    """获取一页推文"""
    # 使用用户提供的新 endpoint
    url = "https://x.com/i/api/graphql/ehYmFq6d3xwc49yqt52MIg/UserTweets"
    
    variables = {
        "userId": user_id,
        "count": 20,
        "includePromotedContent": True,
        "withQuickPromoteEligibilityTweetFields": True,
        "withVoice": True
    }
    if cursor:
        variables["cursor"] = cursor
    
    params = {
        'variables': json.dumps(variables),
        'features': FEATURES,
        'fieldToggles': json.dumps({"withArticlePlainText": False})
    }
    
    resp = session.get(url, params=params, headers=headers, timeout=30)
    if resp.status_code == 200:
        return resp.json()
    else:
        print(f"[!] 请求失败: {resp.status_code}")
        return None


def parse_tweets(data):
    """解析推文数据"""
    tweets = []
    next_cursor = None
    
    instructions = data.get("data", {}).get("user", {}).get("result", {}).get("timeline", {}).get("timeline", {}).get("instructions", [])
    
    for inst in instructions:
        if inst.get("type") == "TimelineAddEntries":
            for entry in inst.get("entries", []):
                content = entry.get("content", {})
                entry_type = content.get("entryType")
                
                # 获取下一页 cursor
                if entry_type == "TimelineTimelineCursor":
                    if content.get("cursorType") == "Bottom":
                        next_cursor = content.get("value")
                    continue
                
                # 解析推文
                if entry_type == "TimelineTimelineItem":
                    item = content.get("itemContent", {})
                    if item.get("itemType") == "TimelineTweet":
                        result = item.get("tweet_results", {}).get("result", {})
                        tweet = extract_tweet(result)
                        if tweet:
                            tweets.append(tweet)
    
    return tweets, next_cursor


def extract_tweet(result):
    """提取推文数据"""
    if result.get("__typename") == "TweetWithVisibilityResults":
        result = result.get("tweet", result)
    
    if not result.get("legacy"):
        return None
    
    legacy = result.get("legacy", {})
    user_result = result.get("core", {}).get("user_results", {}).get("result", {})
    user_legacy = user_result.get("legacy", {})
    
    tweet = {
        "tweet_id": legacy.get("id_str"),
        "created_at": legacy.get("created_at"),
        "full_text": legacy.get("full_text", ""),
        "author": {
            "username": user_legacy.get("screen_name"),
            "name": user_legacy.get("name"),
        },
        "retweet_count": legacy.get("retweet_count", 0),
        "favorite_count": legacy.get("favorite_count", 0),
        "is_retweet": legacy.get("full_text", "").startswith("RT @"),
        "media": []
    }
    
    # 提取媒体
    extended = legacy.get("extended_entities", {}) or legacy.get("entities", {})
    for media in extended.get("media", []):
        media_item = {
            "type": media.get("type"),
            "url": media.get("media_url_https")
        }
        # 视频
        if media.get("type") == "video":
            variants = media.get("video_info", {}).get("variants", [])
            mp4_variants = [v for v in variants if v.get("content_type") == "video/mp4"]
            if mp4_variants:
                best = max(mp4_variants, key=lambda x: x.get("bitrate", 0))
                media_item["video_url"] = best.get("url")
        tweet["media"].append(media_item)
    
    return tweet


def main():
    print("=" * 60)
    print(f"获取 @{TARGET_USERNAME} 的全部推文")
    print("=" * 60)
    
    session, headers = get_session_and_headers()
    
    # 获取用户信息
    print(f"\n[*] 获取用户信息...")
    user_info = get_user_info(session, headers, TARGET_USERNAME)
    if not user_info:
        print("[!] 无法获取用户信息")
        return
    
    print(f"[+] 用户: {user_info['name']} (@{user_info['username']})")
    print(f"[+] User ID: {user_info['id']}")
    
    # 获取全部推文
    all_tweets = []
    cursor = None
    page = 0
    
    print(f"\n[*] 开始获取推文...")
    
    while True:
        page += 1
        print(f"[*] 第 {page} 页...")
        
        data = fetch_tweets_page(session, headers, user_info['id'], cursor)
        if not data:
            print("[!] 获取失败，停止")
            break
        
        tweets, next_cursor = parse_tweets(data)
        
        if tweets:
            all_tweets.extend(tweets)
            print(f"[+] 获取 {len(tweets)} 条，累计: {len(all_tweets)}")
        else:
            print("[*] 没有更多推文")
            break
        
        if not next_cursor:
            print("[*] 已获取全部")
            break
        
        cursor = next_cursor
        time.sleep(2)  # 避免请求过快
    
    # 保存结果
    result = {
        "user": user_info,
        "total_tweets": len(all_tweets),
        "tweets": all_tweets
    }
    
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    
    print(f"\n{'=' * 60}")
    print(f"✅ 完成！共获取 {len(all_tweets)} 条推文")
    print(f"✅ 已保存到: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
