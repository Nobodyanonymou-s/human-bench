import io, json, sys
import zstandard as zstd

src, dst = sys.argv[1], sys.argv[2]

turns = {}
order = []
cur_turn = None

with open(src, "rb") as f, zstd.ZstdDecompressor().stream_reader(f) as r, io.TextIOWrapper(r, encoding="utf-8") as t:
    for line in t:
        o = json.loads(line)
        typ = o.get("type")
        if typ == "turn/start":
            cur_turn = o["data"].get("turn")
            if cur_turn not in turns:
                turns[cur_turn] = {"turn": cur_turn, "start": o.get("time"), "user": [], "assistant": [], "tools": [],
                                   "user_seqs": [], "user_times": []}
                order.append(cur_turn)
        elif typ == "turn/end":
            cur_turn = None
        elif cur_turn is not None:
            d = turns[cur_turn]
            if typ == "user/message":
                src_kind = (o.get("data", {}).get("source") or {}).get("kind")
                if src_kind == "user":
                    text = "".join(c.get("text", "") for c in o["data"].get("content", []) if c.get("type") == "text")
                    if text.strip():
                        d["user"].append(text)
                        d["user_seqs"].append(o.get("seq"))
                        d["user_times"].append(o.get("time"))
            elif typ == "assistant/message":
                msg = o["data"]["message"]
                text = "".join(c.get("text", "") for c in msg.get("content", []) if c.get("type") == "text")
                if text.strip():
                    d["assistant"].append(text)
            elif typ == "tool/call":
                d["tools"].append(o["data"].get("name", ""))

human_turns = [turns[t] for t in order if turns[t]["user"]]
episodes = []
for i, t in enumerate(human_turns):
    prev = human_turns[i - 1] if i > 0 else None
    episodes.append({
        "seq": t["user_seqs"][0],
        "time": t["user_times"][0],
        "turn": t["turn"],
        "user": "\n".join(t["user"]),
        "agent_before": "\n\n".join(prev["assistant"]) if prev else "",
        "tools": prev["tools"] if prev else [],
        "agent_after": "\n\n".join(t["assistant"]),
        "tools_after": t["tools"],
    })

json.dump(episodes, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"{len(episodes)} episodes -> {dst}")
