"""Conservative admission for main-chat turns which do not need a prefetch."""
import re

from persona_memory.retrieval.inline_text import paste, shared_request

_SOCIAL = re.compile(r"(?:早安|早上好|早啊|晚上好|晚安|午安|你好[呀啊哇]?|您好|嗨|哈[喽啰]|拜拜|再见|回头见|谢谢(?:你)?|多谢|辛苦了|不客气|收到(?:啦|了)?|好(?:的|呀|啊|啦)?|嗯{1,3}|哦{1,2}|哈哈{0,5}|在吗)")
_SHARE = re.compile(r"(?:(?:我)?(?:刚|刚刚)?(?:吃饱|吃完饭|到家|下班|起床)(?:了|啦|喽|咯)?|(?:今天|外面)(?:的)?(?:风好大|好热|好冷|好晒|下雨了|天气(?:真好|好热|好冷))(?:呀|啊|哦)?|(?:地铁|公交)(?:上|里)人(?:好|真|特别)多[哦啊呀]?|(?:我)?(?:正在|在)摸鱼(?:呢)?|周末愉快)")
_SLOW = re.compile(r"[?？]|吗|呢|么|什么|哪|谁|几|多少|多久|怎样|如何|为何|为什么|是否|能否|记得|记不记|上次|之前|以前|刚才|昨天|今天安排|明天|下周|原话|原文|说过|约定|情绪|心情|感觉|置顶|撤回|恢复|更正|取消|回忆|彩蛋|记一下|别记|文件|链接|截图|书摘|附件|https?://|www\.|[/\\\\]|这件|那件|那个|这个|上面|刚说")
def classify_route(text, *, with_inner_state, has_attachments=False, has_pending_clarification=False, action_intent=""):
    if not with_inner_state or has_attachments or has_pending_clarification or action_intent:
        return {"route":"slow","reason":"context"}
    if not isinstance(text,str) or len(text)>48 or "\n" in text or paste(text) or shared_request(text):
        return {"route":"slow","reason":"material"}
    clean=text.strip().rstrip("。！!～~ ").strip()
    if clean=="在吗" or not _SLOW.search(text) and (_SOCIAL.fullmatch(clean) or _SHARE.fullmatch(clean)):
        return {"route":"fast","reason":"greeting" if _SOCIAL.fullmatch(clean) else "short_share"}
    return {"route":"slow","reason":"needs_context"}
