"""Synthetic JSON-lines fixture for exercising only host hooks and request boundaries."""
import sys,json,os
def serve(q):
    method=q["method"]
    if method=="turn.prepare": return {"profile_text":"测试角色","rule_topics":["算法与数据结构"],"public_items":[],"budget":{}}
    if method=="session.transition": return {"state":"normal","remaining_turns":0}
    if method=="memory.query":return {"public_items":[{"text":"算法问题先给手算例子。"}],"budget":{}}
    if method=="job.prepare":return {"state":"idle","job":None}
    return {}
for line in sys.stdin:
    q=json.loads(line)
    with open(os.environ["PERSONA_TEST_LOG"],"a",encoding="utf8") as f:
        f.write(json.dumps({"method":q["method"],"context":q["context"]})+"\n")
    print(json.dumps({"type":"response","contract":"1.0","request_id":q["request_id"],"ok":True,"result":serve(q)},ensure_ascii=False),flush=True)
