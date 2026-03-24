"""
调试：查看转发推文的原始数据结构
"""
import sys
import os
import json
import io
import requests

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import db

TELEGRAM_USER_ID = 1927080058

def main():
    cookies_str = db.get_cookies(TELEGRAM_USER_ID)
    session = requests.Session()
    ct0 = ''
    for line in cookies_str.strip().split('\n'):
        if ':' in line:
            name, value = line.split(':', 1)
            session.cookies.set(name.strip(), value.strip())
            if name.strip() == 'ct0':
                ct0 = value.strip()
    
    username = "ssddkk77"
    cookie_str = '; '.join([f'{c.name}={c.value}' for c in session.cookies])
    headers = {
        'accept': '*/*',
        'authorization': 'Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA',
        'cookie': cookie_str,
        'referer': f'https://x.com/{username}',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'x-csrf-token': ct0,
        'x-twitter-auth-type': 'OAuth2Session',
    }
    
    # 获取用户 ID
    from sync import TwitterAPI
    api = TwitterAPI(TELEGRAM_USER_ID)
    user_info = api.get_user_info(username)
    user_id = user_info['id']
    
    # 获取推文
    tweets_url = "https://x.com/i/api/graphql/-V26I6Pb5xDZ3C7BWwCQ_Q/UserTweets"
    features = {
        "rweb_video_screen_enabled": False,
        "profile_label_improvements_pcf_label_in_post_enabled": True,
        "responsive_web_graphql_timeline_navigation_enabled": True,
        "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
        "creator_subscriptions_tweet_preview_api_enabled": True,
        "longform_notetweets_consumption_enabled": True,
    }
    
    resp = requests.get(tweets_url, params={
        'variables': json.dumps({"userId": user_id, "count": 5, "includePromotedContent": True, "withVoice": True}),
        'features': json.dumps(features),
        'fieldToggles': json.dumps({"withArticlePlainText": False})
    }, headers=headers)
    
    data = resp.json()
    instructions = data.get("data", {}).get("user", {}).get("result", {}).get("timeline", {}).get("timeline", {}).get("instructions", [])
    
    for inst in instructions:
        if inst.get("type") == "TimelineAddEntries":
            for entry in inst.get("entries", []):
                content = entry.get("content", {})
                if content.get("entryType") == "TimelineTimelineItem":
                    item = content.get("itemContent", {})
                    if item.get("itemType") == "TimelineTweet":
                        result = item.get("tweet_results", {}).get("result", {})
                        if result.get("__typename") == "TweetWithVisibilityResults":
                            result = result.get("tweet", result)
                        
                        legacy = result.get("legacy", {})
                        text = legacy.get("full_text", "")
                        
                        if text.startswith("RT @"):
                            print("=== 找到转发推文 ===")
                            print(f"result 顶层 keys: {list(result.keys())}")
                            print(f"legacy keys: {list(legacy.keys())}")
                            
                            # 检查 retweeted_status_result 位置
                            if "retweeted_status_result" in result:
                                print("\nretweeted_status_result 在 result 中!")
                                rt = result["retweeted_status_result"]
                            elif "retweeted_status_result" in legacy:
                                print("\nretweeted_status_result 在 legacy 中!")
                                rt = legacy["retweeted_status_result"]
                            else:
                                print("\n没有找到 retweeted_status_result!")
                                # 保存完整结构以供分析
                                with open("debug_retweet.json", "w", encoding="utf-8") as f:
                                    json.dump(result, f, ensure_ascii=False, indent=2)
                                print("已保存完整结构到 debug_retweet.json")
                                return
                            
                            rt_result = rt.get("result", {})
                            print(f"\nrt_result keys: {list(rt_result.keys())}")
                            
                            if rt_result.get("__typename") == "TweetWithVisibilityResults":
                                rt_result = rt_result.get("tweet", rt_result)
                            
                            rt_legacy = rt_result.get("legacy", {})
                            print(f"原推文 ID: {rt_legacy.get('id_str')}")
                            
                            rt_user = rt_result.get("core", {}).get("user_results", {}).get("result", {}).get("legacy", {})
                            print(f"原作者: @{rt_user.get('screen_name')} ({rt_user.get('name')})")
                            return
    
    print("未找到转发推文")

if __name__ == "__main__":
    main()
