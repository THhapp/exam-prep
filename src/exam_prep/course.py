from collections import defaultdict
from datetime import date
from pathlib import Path

from .db import Store
from .derive import FORMS, replay, scope


def fields(x, required="", optional=""):
    if not isinstance(x, dict):
        raise ValueError("需要 JSON 对象")
    for k in required.split():
        if not x.get(k) or isinstance(x[k], str) and not x[k].strip():
            raise ValueError(f"缺少 {k}")
    for k in x.keys() & {
        "questions",
        "parts",
        "slots",
        "points",
        "items",
        "topics",
        "actions",
        "split",
        "pairs",
        "images",
        "segments",
        "responses",
        "judgements",
        "extra",
        "causes",
    }:
        if not isinstance(x[k], list):
            raise ValueError(f"{k} 应为数组")
    for k in x.keys() & {
        "key",
        "origin",
        "action",
        "part",
        "slot",
        "chapter",
        "title",
        "requirement",
        "stem",
        "prompt",
        "note",
        "locator",
        "path",
        "role",
        "condition",
        "reason",
        "answer",
        "plan",
    }:
        if not isinstance(x[k], str) or not x[k].strip():
            raise ValueError(f"{k} 应为非空文本")
    extra = x.keys() - set((required + " " + optional).split())
    if extra:
        raise ValueError(f"未知字段 {sorted(extra)}")


def choice(x, key, values):
    if x.get(key) not in values.split():
        raise ValueError(f"{key} 应为 {values}")


def local(root, name):
    path = Path(name)
    if (
        path.is_absolute()
        or ".." in path.parts
        or not (root / path).resolve().is_relative_to(root)
    ):
        raise ValueError(f"需要课程内相对路径 {name}")
    return root / path


class Course(Store):
    def __init__(self, db, root):
        super().__init__(db)
        self.root = root
        self.info = self.get("c1", "course")

    def actions(self):
        evidence = defaultdict(list)
        current = self.current()
        links = defaultdict(set)
        for link in self.all("link"):
            links[link["slot"]].add(link["action"])
        rounds = self.all("round")
        # Compare frozen prompts even for older attempts and later-added slots.
        prompts = {
            (r["id"], p["key"]): (
                q["stem"].strip(),
                tuple(Path(image).stem for image in q["images"]),
                p["prompt"].strip(),
            )
            for r in rounds
            for q in r["questions"]
            for p in q["parts"]
        }
        for j in current:
            if j["form"] == "辨认":
                j["fingerprint"] = prompts[j["round"], j["part"]]
            for key in links[j["slot"]] | {j["action"]}:
                evidence[key].append(j)
        graded = {j["slot"] for j in current}
        pending = {}
        for r in rounds:
            if r["state"] in ("已撤销", "已结案"):
                continue
            received = self.responses(r.get("number"))
            for slot in self.slots(r["id"]):
                if slot["id"] not in graded:
                    pending[slot["action"]] = (
                        "已交未评"
                        if slot["part"] in received
                        else "已发未答"
                        if r.get("attempt")
                        else "已安排未发"
                    )
        claims, orders = self.all("claim"), self.all("directive")
        for record in claims + orders:
            if "where" not in record and not record.get("revoked"):
                record["where"] = self.target(record["target"], legacy=True)
        result = []
        for a in self.all("action"):
            state = replay(a["target"], evidence[a["id"]])
            if a["id"] in pending:
                state["pending"] = pending[a["id"]]
                if state["reason"] == "未安排":
                    state["reason"] = pending[a["id"]]
            result.append(a | scope(a, claims, orders, self.info.get("scene")) | state)
        return result

    def target(self, key, legacy=False):
        if key == "course":
            return {}
        actions = self.all("action")
        if isinstance(key, dict):
            fields(key, "chapter", "topic")
            if any(all(a[k] == v for k, v in key.items()) for a in actions):
                return key
            raise ValueError(f"未知范围 {key}")
        if any(a["id"] == key for a in actions):
            return {"id": key}
        paths = {(a["chapter"], a["topic"]) for a in actions if a["topic"] == key}
        chapters = {a["chapter"] for a in actions if a["chapter"] == key}
        if len(paths) + len(chapters) != 1:
            if legacy:
                return None
            raise ValueError("目标不存在或重名，请指定动作 ID 或 chapter、topic 路径")
        if chapters:
            return {"chapter": key}
        chapter, topic = paths.pop()
        return {"chapter": chapter, "topic": topic}

    def catalog(self, x):
        fields(x, "chapter topics", "source")
        keys = {}
        for topic in x["topics"]:
            fields(topic, "title actions")
            for a in topic["actions"]:
                fields(a, "key target requirement", "source candidate condition")
                choice(a, "target", FORMS)
                if a["key"] in keys:
                    raise ValueError("重复动作键")
                source = a.get("source", x.get("source"))
                if source:
                    for ref in source if isinstance(source, list) else [source]:
                        fields(ref, "material locator")
                        self.get(ref["material"], "material")
                keys[a["key"]] = self.add(
                    "action",
                    "a",
                    dict(a, chapter=x["chapter"], topic=topic["title"], source=source),
                )
        return keys

    def change(self, cmd, x):
        if cmd in ("status set", "plan set", "course finish", "course reopen"):
            if cmd == "status set":
                fields(x, "", "name phase date profile scene exam")
                if "name" in x and not isinstance(x["name"], str):
                    raise ValueError("课程名须为文本")
                if x.get("date"):
                    date.fromisoformat(x["date"])
            elif cmd == "plan set":
                fields(x, "plan")
            else:
                fields(x, "reason")
                if cmd == "course finish" and any(
                    r["state"] not in ("已结案", "已撤销") for r in self.all("round")
                ):
                    raise ValueError("仍有未完成轮次")
                x = {"closed": cmd == "course finish", "reason": x["reason"]}
            self.info.update(x)
            self.update("c1", self.info)
            return self.info
        if cmd == "material revise":
            fields(x, "id segments")
            m = self.get(x["id"], "material")
            for seg in x["segments"]:
                fields(seg, "locator", "risk checked outcome")
            m["segments"] = x["segments"]
            self.update(m["id"], m)
            return m
        if cmd == "catalog link":
            fields(x, "id action reason")
            j = next((j for j in self.current() if j["id"] == x["id"]), None)
            if not j or not self.get(j["action"], "action").get("retired"):
                raise ValueError("仅能复核退场动作的当前判读")
            if self.get(x["action"], "action").get("retired"):
                raise ValueError("目标已退场")
            if any(
                l["slot"] == j["slot"] and l["action"] == x["action"]
                for l in self.all("link")
            ):
                raise ValueError("已关联")
            return self.add(
                "link",
                "b",
                {"slot": j["slot"], "action": x["action"], "reason": x["reason"]},
            )
        if cmd == "catalog import":
            return self.catalog(x)
        if cmd == "catalog revise":
            fields(x, "action reason", "target requirement source retire split")
            a = self.get(x["action"], "action")
            self.add("revision", "rev", {"before": a, "change": x})
            if "source" in x:
                for ref in (
                    x["source"] if isinstance(x["source"], list) else [x["source"]]
                ):
                    fields(ref, "material locator")
                    self.get(ref["material"], "material")
            if a.get("retired"):
                raise ValueError("动作已退场")
            if "requirement" in x and x["requirement"] != a["requirement"]:
                raise ValueError("改变要求请用 split 替换，避免错误继承证据")
            if "target" in x:
                choice(x, "target", FORMS)
            if "source" in x:
                a["candidate"] = False
            for key in ("target", "source"):
                if key in x:
                    a[key] = x[key]
            if x.get("retire") or x.get("split"):
                a["retired"] = True
            self.update(a["id"], a)
            if x.get("split"):
                return self.catalog(
                    {
                        "chapter": a["chapter"],
                        "source": a.get("source"),
                        "topics": [{"title": a["topic"], "actions": x["split"]}],
                    }
                )
            return a
        if cmd == "directive add":
            fields(x, "target mode reason")
            x["where"] = self.target(x["target"])
            choice(x, "mode", "暂停 阅读 移出 恢复 加练")
            return self.add("directive", "d", x)
        if cmd in ("directive revoke", "material retire", "clue resolve"):
            fields(x, "id reason")
            obj = self.get(x["id"], cmd.split()[0])
            obj["revoked"] = x["reason"]
            self.update(x["id"], obj)
            return obj
        fields(x, "items")
        ids = []
        for item in x["items"]:
            if cmd == "material import":
                fields(item, "role", "path reference pairs segments original")
                if item.get("path"):
                    local(self.root, item["path"])
                elif not item.get("reference"):
                    raise ValueError("缺少 path 或 reference")
                for seg in item.get("segments", []):
                    fields(seg, "locator", "risk checked outcome")
                for pair in item.get("pairs", []):
                    self.get(pair, "material")
                ids.append(self.add("material", "m", item))
            elif cmd == "claim import":
                fields(item, "target source rule basis", "scene replaces")
                item["where"] = self.target(item["target"])
                choice(item, "rule", "主练 明确排除 了解 未知")
                if item["rule"] in ("明确排除", "了解") and item["basis"] != "当期明示":
                    raise ValueError("降档需要当期明示")
                if item.get("replaces"):
                    self.get(item["replaces"], "claim")
                ids.append(self.add("claim", "k", item))
            elif cmd == "clue import":
                fields(item, "source text", "action chapter")
                if item.get("action"):
                    self.get(item["action"], "action")
                elif not item.get("chapter"):
                    raise ValueError("缺少 action 或 chapter")
                ids.append(self.add("clue", "l", item))
            else:
                raise ValueError(cmd)
        return ids

    def clues(self):
        checked = {
            j["action"]
            for j in self.current()
            if j["disposition"] == "有效"
            and (j["role"] == "主" or j["result"] == "错或部分错")
        }
        return [
            dict(c, resolved=bool(c.get("revoked") or c.get("action") in checked))
            for c in self.all("clue")
        ]
