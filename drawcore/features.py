"""v1.1.0 新增：工作流模板库 / 批量队列 / 出图历史回溯 / 种子管理 /
提示词与负向词库 / 尺寸预设与比例计算。全部自写、纯标准库、离线可用；
真出图仍走 core 的 ComfyUI / SD WebUI 对接，端点不可达时如实报错、
队列任务保持 pending 不假装完成。"""
import copy, html, itertools, json, math, random, re, time, uuid
from pathlib import Path
from .core import (STYLE_PRESETS, RasterImage, Workflow, apply_preset,
                   default_workflow, encode_png, execute_placeholder, gallery,
                   health_check, home, load_image_file, resize_nearest,
                   resolve_prompt, submit_comfy, submit_sdwebui,
                   fetch_comfy_images)

# ---------------- 尺寸预设与比例计算（学 InvokeAI 保存比例 / SwarmUI 比例选择） ----------------
SIZE_PRESETS = {
    "头像方形 1:1": (1024, 1024), "小图方形 1:1": (512, 512),
    "竖屏壁纸 9:16": (768, 1344), "横屏壁纸 16:9": (1344, 768),
    "竖版海报 3:4": (896, 1152), "横版照片 4:3": (1152, 896),
    "竖版照片 2:3": (832, 1216), "横版照片 3:2": (1216, 832),
    "超宽横幅 21:9": (1536, 640), "社交竖帖 4:5": (896, 1120),
}

def snap8(v):
    return max(64, min(4096, int(round(v / 8.0)) * 8))

def parse_ratio(text):
    """'16:9' / '16/9' / '1.78' -> (rw, rh) 浮点比。"""
    s = str(text).strip().replace("/", ":")
    if ":" in s:
        a, b = s.split(":", 1)
        rw, rh = float(a), float(b)
    else:
        rw, rh = float(s), 1.0
    if rw <= 0 or rh <= 0:
        raise ValueError(f"比例须为正数：{text}")
    return rw, rh

def size_for_ratio(ratio, long_edge=1024):
    """按比例+长边算尺寸，结果对齐 8 的倍数且在 64~4096 内。"""
    rw, rh = parse_ratio(ratio)
    long_edge = snap8(long_edge)
    if rw >= rh:
        return long_edge, snap8(long_edge * rh / rw)
    return snap8(long_edge * rw / rh), long_edge

def aspect_ratio(width, height):
    g = math.gcd(int(width), int(height)) or 1
    return f"{int(width)//g}:{int(height)//g}"

def apply_size(wf, width, height):
    for n in wf.find("latent"):
        n.params.update(width=snap8(width), height=snap8(height))
    return wf

def apply_size_preset(wf, name):
    if name not in SIZE_PRESETS:
        raise ValueError(f"未知尺寸预设 {name}，可选：{', '.join(SIZE_PRESETS)}")
    return apply_size(wf, *SIZE_PRESETS[name])

# ---------------- 种子管理（学 InvokeAI seed modes / A1111 种子复现） ----------------
SEED_MODES = ("fixed", "increment", "decrement", "random")

def random_seed(rng=None):
    return (rng or random).randrange(0, 2 ** 31)

def seed_sequence(base, count, mode="increment", rng=None):
    if mode not in SEED_MODES:
        raise ValueError(f"未知种子模式 {mode}，可选 {SEED_MODES}")
    base = int(base)
    if mode == "random" or base == -1:
        return [random_seed(rng) for _ in range(count)]
    step = {"fixed": 0, "increment": 1, "decrement": -1}[mode]
    return [max(0, base + step * i) for i in range(count)]

def set_seed(wf, seed):
    for n in wf.find("sampler"):
        n.params["seed"] = int(seed)
    return wf

def get_seed(wf):
    s = wf.find("sampler")
    return int(s[0].params.get("seed", -1)) if s else -1

def set_prompt(wf, prompt, negative=None):
    for n in wf.find("prompt"):
        n.params["text"] = prompt
    if negative is not None:
        for n in wf.find("negative"):
            n.params["text"] = negative
    return wf

# ---------------- 工作流模板库（学 ComfyUI Templates / InvokeAI 工作流库） ----------------
# 全部自写预设：一键载入即得校验通过的完整节点图，可再改任意节点。
WORKFLOW_TEMPLATES = {
    "文生图基础": {"tags": "通用 入门", "desc": "均衡参数通用文生图", "preset": "均衡", "style": "写实",
                   "size": "头像方形 1:1", "upscale": 1.0, "lora": False,
                   "prompt": "a cute puppy in a sunny garden, detailed"},
    "动漫竖屏": {"tags": "动漫 竖屏", "desc": "动漫风格竖版构图", "preset": "动漫", "style": "动漫",
                 "size": "竖版照片 2:3", "upscale": 1.0, "lora": False,
                 "prompt": "a cheerful anime girl with a puppy, city street"},
    "写实横屏": {"tags": "写实 横屏 风景", "desc": "16:9 写实风景/场景", "preset": "均衡", "style": "写实",
                 "size": "横屏壁纸 16:9", "upscale": 1.0, "lora": False,
                 "prompt": "mountain lake at sunrise, mist, reflections"},
    "水彩插画": {"tags": "水彩 插画", "desc": "柔和水彩绘本感", "preset": "均衡", "style": "水彩",
                 "size": "横版照片 4:3", "upscale": 1.0, "lora": False,
                 "prompt": "a small cottage by a river, willow trees"},
    "像素图标": {"tags": "像素 图标 素材", "desc": "小尺寸像素画，适合图标/素材", "preset": "快速预览",
                 "style": "像素", "size": "小图方形 1:1", "upscale": 2.0,
                 "lora": False, "prompt": "a pixel puppy holding a bone, game sprite"},
    "国风壁纸": {"tags": "国风 壁纸 竖屏", "desc": "竖屏水墨国风壁纸", "preset": "竖屏壁纸", "style": "国风",
                 "size": "竖屏壁纸 9:16", "upscale": 1.0, "lora": False,
                 "prompt": "pine trees and a pavilion above clouds"},
    "LoRA串联": {"tags": "LoRA 人像", "desc": "模型→LoRA→采样（填 LoRA 文件名后真出图）",
                 "preset": "均衡", "style": "写实", "size": "头像方形 1:1",
                 "upscale": 1.0, "lora": True,
                 "prompt": "portrait of a puppy wearing a scarf"},
    "图生图重绘": {"tags": "图生图 重绘", "desc": "载入后填输入图片路径，denoise 0.6 重绘（v1.2）",
                 "preset": "均衡", "style": "写实", "size": "头像方形 1:1",
                 "upscale": 1.0, "lora": False, "img2img": True,
                 "prompt": "a cute puppy in a sunny garden, detailed"},
    "ControlNet线稿": {"tags": "ControlNet 线稿 动漫", "desc": "填 ControlNet 模型+控制图按线稿出图（v1.2）",
                 "preset": "均衡", "style": "动漫", "size": "竖版照片 2:3",
                 "upscale": 1.0, "lora": False, "img2img": True,
                 "controlnet": True,
                 "prompt": "a cheerful anime girl with a puppy"},
    "高清放大": {"tags": "高清 放大", "desc": "高清精细参数 + 1.5 倍放大节点", "preset": "高清精细",
                 "style": "写实", "size": "头像方形 1:1", "upscale": 1.5,
                 "lora": False, "prompt": "detailed city skyline at dusk"},
}

def list_templates(query=""):
    """学 InvokeAI 工作流标签检索：按名称/说明/标签/风格过滤模板。"""
    q = str(query).strip().lower()
    out = []
    for k, v in WORKFLOW_TEMPLATES.items():
        hay = f"{k} {v['desc']} {v.get('tags','')} {v['style']}".lower()
        if q and q not in hay:
            continue
        out.append({"name": k, **{f: v[f] for f in ("desc", "preset", "style", "size")},
                    "tags": v.get("tags", "")})
    return out

def load_template(name, prompt=None):
    if name not in WORKFLOW_TEMPLATES:
        raise ValueError(f"未知模板 {name}，可选：{', '.join(WORKFLOW_TEMPLATES)}")
    t = WORKFLOW_TEMPLATES[name]
    wf = default_workflow(prompt or t["prompt"], t["preset"])
    wf.name = f"模板·{name}"
    wf.tags = t.get("tags", "").split()
    for n in wf.find("style"):
        n.params["style"] = t["style"]
    apply_size_preset(wf, t["size"])
    for n in wf.find("upscale"):
        n.params["scale"] = t["upscale"]
    if t.get("img2img"):
        wf.add_node("image_input", 300, 540, {"path": ""}, "image-1")
        wf.connect("image-1", "image", "sampler-1", "image")
        wf.node("sampler-1").params["denoise"] = 0.6
    if t.get("controlnet"):
        wf.add_node("image_input", 40, 700, {"path": ""}, "control-image-1")
        wf.add_node("controlnet", 300, 700,
                    {"model": "", "preprocessor": "lineart"}, "controlnet-1")
        wf.disconnect("sampler-1", "positive")
        wf.connect("style-1", "text", "controlnet-1", "text")
        wf.connect("control-image-1", "image", "controlnet-1", "image")
        wf.connect("controlnet-1", "text", "sampler-1", "positive")
    if t["lora"]:
        lora = wf.add_node("lora", 300, 520, {"name": "", "strength": 0.8}, "lora-1")
        wf.disconnect("sampler-1", "model")
        wf.connect("model-1", "model", lora.id, "model")
        wf.connect(lora.id, "model", "sampler-1", "model")
    v = wf.validate()
    if not v.ok:  # 模板自检，坏模板不交付
        raise RuntimeError(f"模板 {name} 校验失败：{'；'.join(v.errors)}")
    return wf

# ---------------- 提示词 / 负向词库（自写，学 Fooocus 风格词 / A1111 Styles） ----------------
PROMPT_LIBRARY = {
    "主体": ["a cute puppy", "a cat sitting by a window", "an old lighthouse",
             "a cozy cabin", "a robot gardener", "a sailing boat"],
    "场景": ["in a sunny garden", "on a misty mountain trail", "in a rainy city street",
             "by a calm lake at dawn", "in a cozy library", "under cherry blossoms"],
    "光线": ["golden hour lighting", "soft morning light", "cinematic rim light",
             "moonlight", "warm candlelight", "overcast diffuse light"],
    "构图": ["close-up portrait", "wide establishing shot", "top-down flat lay",
             "rule of thirds composition", "centered composition", "low angle view"],
    "质量": ["highly detailed", "sharp focus", "intricate details",
             "masterpiece quality", "clean composition"],
    "氛围": ["peaceful mood", "cheerful and bright", "dreamy atmosphere",
             "nostalgic film look", "fresh spring feeling"],
}
NEGATIVE_LIBRARY = {
    "通用": ["blurry", "low quality", "watermark", "text", "logo", "jpeg artifacts"],
    "人体": ["deformed hands", "extra fingers", "bad anatomy", "distorted face"],
    "画面": ["oversaturated", "cluttered background", "cropped", "out of frame",
             "duplicate subjects"],
}

def search_library(query="", negative=False):
    lib = NEGATIVE_LIBRARY if negative else PROMPT_LIBRARY
    q = str(query).strip().lower()
    out = {}
    for cat, words in lib.items():
        hits = [w for w in words if not q or q in w.lower() or q in cat]
        if hits:
            out[cat] = hits
    return out

def compose_prompt(picks, base=""):
    """把选中的词条拼到 base 后，自动去重（大小写不敏感）。"""
    parts = [p.strip() for p in str(base).split(",") if p.strip()]
    seen = {p.lower() for p in parts}
    for pick in picks:
        for piece in str(pick).split(","):
            piece = piece.strip()
            if piece and piece.lower() not in seen:
                parts.append(piece); seen.add(piece.lower())
    return ", ".join(parts)

def apply_words(wf, picks, negative=False):
    nodes = wf.find("negative" if negative else "prompt")
    if not nodes:
        raise ValueError("工作流没有" + ("负向" if negative else "正向") + "提示词节点")
    for n in nodes:
        n.params["text"] = compose_prompt(picks, n.params.get("text", ""))
    return wf

# ---------------- 出图历史与参数回溯（学 InvokeAI Recall / Krita History） ----------------
def workflow_params(wf):
    s = wf.find("sampler"); lat = wf.find("latent")
    model = wf.find("model"); style = wf.find("style")
    sp = s[0].params if s else {}; lp = lat[0].params if lat else {}
    return {"seed": sp.get("seed"), "steps": sp.get("steps"), "cfg": sp.get("cfg"),
            "sampler": sp.get("sampler"), "scheduler": sp.get("scheduler"),
            "width": lp.get("width"), "height": lp.get("height"),
            "batch": lp.get("batch"),
            "denoise": sp.get("denoise"),
            "img2img": bool(wf.find("image_input")),
            "controlnet": [c.params.get("model", "")
                           for c in wf.find("controlnet")],
            "checkpoint": model[0].params.get("checkpoint", "") if model else "",
            "style": style[0].params.get("style", "") if style else ""}

class HistoryStore:
    """JSON 文件持久化历史：种子/参数/工作流快照/产物/收藏，可一键回溯复用。"""
    def __init__(self, path=None):
        self.path = Path(path) if path else home() / "history.json"
        self.entries = []
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self.entries = data
            except (ValueError, OSError):
                self.entries = []

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.entries, ensure_ascii=False, indent=2),
                             encoding="utf-8")

    def record(self, wf, outputs=None, placeholder=True, source="placeholder",
               seed=None):
        pos, neg = resolve_prompt(wf)
        params = workflow_params(wf)
        if seed is not None:
            params["seed"] = int(seed)
        entry = {"id": uuid.uuid4().hex[:12], "created": time.time(),
                 "prompt": pos, "negative_prompt": neg, "params": params,
                 "workflow": wf.to_dict(), "outputs": list(outputs or []),
                 "placeholder": bool(placeholder), "source": source,
                 "favorite": False}
        self.entries.append(entry); self._save()
        return entry

    def list(self, query="", favorite_only=False, limit=None):
        q = str(query).strip().lower()
        def _hay(e):
            prm = e.get("params", {})
            return " ".join(str(x) for x in (
                e.get("id", ""), e.get("prompt", ""), e.get("negative_prompt", ""),
                e.get("source", ""), prm.get("seed", ""), prm.get("style", ""),
                prm.get("checkpoint", ""), prm.get("sampler", ""))).lower()
        out = [e for e in reversed(self.entries)
               if (not favorite_only or e.get("favorite"))
               and (not q or q in _hay(e))]
        return out[:limit] if limit else out

    def get(self, entry_id):
        for e in self.entries:
            if e["id"] == entry_id or e["id"].startswith(str(entry_id)):
                return e
        raise KeyError(f"没有历史记录 {entry_id}")

    def restore(self, entry_id):
        """回溯：从快照重建工作流，并把当时种子写回采样器。"""
        e = self.get(entry_id)
        wf = Workflow.from_dict(copy.deepcopy(e["workflow"]))
        seed = e.get("params", {}).get("seed")
        if seed is not None:
            set_seed(wf, seed)
        return wf

    def toggle_favorite(self, entry_id):
        e = self.get(entry_id)
        e["favorite"] = not e.get("favorite", False); self._save()
        return e

    def delete(self, entry_id):
        e = self.get(entry_id)
        self.entries.remove(e); self._save()
        return e

    def import_gallery(self, out_dir):
        """把已有画廊 sidecar 导入历史（按产物路径去重）。"""
        known = {o for e in self.entries for o in e.get("outputs", [])}
        added = 0
        for item in gallery(out_dir):
            if item["image"] and item["image"] in known:
                continue
            try:
                meta = json.loads(Path(item["meta"]).read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            wf_dict = meta.get("workflow")
            if not wf_dict:
                continue
            wf = Workflow.from_dict(copy.deepcopy(wf_dict))
            self.record(wf, [item["image"]] if item["image"] else [],
                        placeholder=item["placeholder"],
                        source=meta.get("source", "gallery"),
                        seed=meta.get("seed"))
            added += 1
        return added

# ---------------- 批量队列（学 ComfyUI 队列 / PromptHistory 批量排队） ----------------
class BatchQueue:
    """持久化离线队列：多提示词排队、种子模式、逐个提交、失败如实记录。
    端点不可达时 run 直接报错且任务保持 pending，绝不假装已出图。"""
    def __init__(self, path=None):
        self.path = Path(path) if path else home() / "queue.json"
        self.jobs = []
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self.jobs = data
            except (ValueError, OSError):
                self.jobs = []

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.jobs, ensure_ascii=False, indent=2),
                             encoding="utf-8")

    def add_many(self, wf, prompts, seed_mode="increment", negative=None, rng=None):
        prompts = [str(p).strip() for p in prompts if str(p).strip()]
        if not prompts:
            raise ValueError("没有可排队的提示词（每行一条，不能全为空）")
        seeds = seed_sequence(get_seed(wf), len(prompts), seed_mode, rng)
        added = []
        for prompt, seed in zip(prompts, seeds):
            snap = Workflow.from_dict(copy.deepcopy(wf.to_dict()))
            set_prompt(snap, prompt, negative); set_seed(snap, seed)
            job = {"id": uuid.uuid4().hex[:12], "prompt": prompt, "seed": seed,
                   "seed_mode": seed_mode, "status": "pending",
                   "created": time.time(), "workflow": snap.to_dict(),
                   "outputs": [], "error": "", "prompt_id": ""}
            self.jobs.append(job); added.append(job)
        self._save()
        return added

    def list(self, status=None):
        return [j for j in self.jobs if status is None or j["status"] == status]

    def get(self, job_id):
        for j in self.jobs:
            if j["id"] == job_id or j["id"].startswith(str(job_id)):
                return j
        raise KeyError(f"没有队列任务 {job_id}")

    def remove(self, job_id):
        j = self.get(job_id); self.jobs.remove(j); self._save(); return j

    def move(self, job_id, delta):
        j = self.get(job_id); i = self.jobs.index(j)
        k = max(0, min(len(self.jobs) - 1, i + int(delta)))
        self.jobs.pop(i); self.jobs.insert(k, j); self._save(); return j

    def clear(self, status="done"):
        before = len(self.jobs)
        self.jobs = [j for j in self.jobs if j["status"] != status]
        self._save(); return before - len(self.jobs)

    def stats(self):
        out = {}
        for j in self.jobs:
            out[j["status"]] = out.get(j["status"], 0) + 1
        return out

    def add_workflows(self, items):
        """把现成工作流变体入队（动态提示词展开/参数网格用）。
        items: [(workflow, prompt, label)]，种子取各工作流采样器。"""
        added = []
        for wf, prompt, label in items:
            v = wf.validate()
            if not v.ok:
                raise ValueError(f"变体 {label} 校验失败：" + "；".join(v.errors))
            job = {"id": uuid.uuid4().hex[:12], "prompt": str(prompt),
                   "seed": get_seed(wf), "seed_mode": "fixed",
                   "status": "pending", "created": time.time(),
                   "workflow": wf.to_dict(), "outputs": [], "error": "",
                   "prompt_id": "", "label": str(label)}
            self.jobs.append(job); added.append(job)
        if not added:
            raise ValueError("没有可排队的变体")
        self._save()
        return added

    def retry(self, job_id=None):
        """学 Krita 队列管理：失败任务重置回 pending 重跑（不带 id 重试全部失败）。"""
        targets = [self.get(job_id)] if job_id else self.list("failed")
        n = 0
        for j in targets:
            if j["status"] == "failed":
                j["status"] = "pending"; j["error"] = ""; n += 1
        if n: self._save()
        return n

    def cancel(self, job_id):
        """取消尚未执行的任务（running/done 不可取消，如实报错）。"""
        j = self.get(job_id)
        if j["status"] != "pending":
            raise ValueError(f"任务 {j['id']} 状态为 {j['status']}，只有 pending 可取消")
        j["status"] = "cancelled"; self._save()
        return j

    def run(self, out_dir="outputs", mode="placeholder", cfg=None, opener=None,
            history=None, wait=0):
        """逐个执行 pending 任务。placeholder 离线真跑；comfy/sdwebui 先健康
        检查，不可达整批保持 pending 并报错。单任务失败标记 failed 继续下一个。"""
        pending = self.list("pending")
        if not pending:
            return {"ran": 0, "done": 0, "failed": 0, "results": []}
        if mode in ("comfy", "sdwebui"):
            if cfg is None:
                raise ValueError(f"{mode} 模式需要端点配置")
            health = health_check(cfg, opener=opener)
            if not health["ok"]:
                raise RuntimeError("端点不可达，队列保持待执行：" + health["detail"])
        elif mode != "placeholder":
            raise ValueError(f"未知模式 {mode}")
        results = []
        for job in pending:
            job["status"] = "running"; self._save()
            wf = Workflow.from_dict(copy.deepcopy(job["workflow"]))
            try:
                if mode == "placeholder":
                    for n in wf.find("save"):
                        n.params["prefix"] = f"{n.params.get('prefix','puppy-draw')}-{job['id'][:6]}"
                    res = execute_placeholder(wf, out_dir)
                    job["outputs"] = res["saved"]
                elif mode == "comfy":
                    pid = submit_comfy(wf, cfg, opener=opener)
                    job["prompt_id"] = pid; job["outputs"] = []
                    if wait:
                        deadline = time.time() + wait
                        while time.time() < deadline:
                            got = fetch_comfy_images(cfg, pid, out_dir, opener=opener)
                            if got["done"]:
                                job["outputs"] = got["saved"]; break
                            time.sleep(2)
                else:
                    res = submit_sdwebui(wf, cfg, out_dir, opener=opener)
                    job["outputs"] = res["saved"]
                job["status"] = "done"; job["error"] = ""
                if history is not None:
                    history.record(wf, job["outputs"],
                                   placeholder=(mode == "placeholder"),
                                   source=mode, seed=job["seed"])
            except Exception as e:  # 如实记录，继续下一个
                job["status"] = "failed"; job["error"] = str(e)
            self._save(); results.append(job)
        return {"ran": len(results),
                "done": sum(1 for j in results if j["status"] == "done"),
                "failed": sum(1 for j in results if j["status"] == "failed"),
                "results": results}

# ---------------- 动态提示词展开（学 InvokeAI Dynamic Prompts / A1111
# sd-dynamic-prompts / Midjourney 排列提示词，只学语法思路、自写解析器） ----------------
# 语法：{a|b|c} 选项；{a,b,c} 排列（Midjourney 式）；{2$$a|b|c} 选 2 个组合；
# {1-2$$a|b|c} 选 1~2 个；__光线__ 通配符（内置词库分类或 wildcard 目录 txt）；
# 可嵌套。combinatorial=全部组合（超上限如实报错防爆量），random=按种子抽样。
_WILDCARD_ALIASES = {"subject": "主体", "scene": "场景", "light": "光线",
                     "lighting": "光线", "composition": "构图",
                     "quality": "质量", "mood": "氛围"}

def builtin_wildcards():
    out = {}
    for lib in (PROMPT_LIBRARY, NEGATIVE_LIBRARY):
        for cat, words in lib.items():
            out[cat] = list(words)
    for alias, cat in _WILDCARD_ALIASES.items():
        out[alias] = list(PROMPT_LIBRARY[cat])
    return out

def load_wildcard_dir(wildcard_dir):
    """读 wildcard 目录：每文件一个通配符，文件名（去 .txt）为名，一行一词，
    空行与 # 注释忽略（学 sd-dynamic-prompts 的文件约定，自写实现）。"""
    out = {}
    d = Path(wildcard_dir)
    if not d.is_dir():
        raise ValueError(f"wildcard 目录不存在：{wildcard_dir}")
    for f in sorted(d.glob("*.txt")):
        words = [ln.strip() for ln in f.read_text(encoding="utf-8").splitlines()
                 if ln.strip() and not ln.strip().startswith("#")]
        if words:
            out[f.stem] = words
    return out

def _split_top(text, sep):
    parts, depth, cur = [], 0, ""
    for ch in text:
        if ch == "{": depth += 1
        elif ch == "}": depth -= 1
        if ch == sep and depth == 0:
            parts.append(cur); cur = ""
        else:
            cur += ch
    parts.append(cur)
    return parts

def _parse_dynamic(text):
    """解析成节点列：('text',s)/('choice',options,pick)/('wildcard',name)。
    pick=None 选1；(lo,hi,sep) 选 lo~hi 个。语法错如实报错不猜。"""
    nodes, buf, i = [], "", 0
    while i < len(text):
        if text.startswith("__", i):
            j = text.find("__", i + 2)
            if j > i + 2 and "{" not in text[i:j] and " " not in text[i + 2:j]:
                if buf: nodes.append(("text", buf)); buf = ""
                nodes.append(("wildcard", text[i + 2:j])); i = j + 2; continue
        if text[i] == "{":
            depth, j = 0, i
            while j < len(text):
                if text[j] == "{": depth += 1
                elif text[j] == "}":
                    depth -= 1
                    if depth == 0: break
                j += 1
            if depth != 0:
                raise ValueError(f"动态提示词花括号不配对：{text[i:i+30]}…")
            inner = text[i + 1:j]
            pick, body = None, inner
            m = re.match(r"^(\d+)(?:-(\d+))?\$\$(?:([^$]+)\$\$)?(.*)$", inner, re.S)
            if m:
                lo = int(m.group(1)); hi = int(m.group(2) or lo)
                pick = (lo, hi, m.group(3) or ", "); body = m.group(4)
                if lo < 1 or hi < lo:
                    raise ValueError(f"组合数范围不合法：{{{inner}}}")
            opts = _split_top(body, "|")
            if len(opts) == 1 and "," in body:  # Midjourney 排列式 {a,b,c}
                opts = _split_top(body, ",")
            opts = [o.strip() for o in opts]
            if not opts or any(o == "" for o in opts):
                raise ValueError(f"动态提示词选项为空：{{{inner}}}")
            if pick and pick[1] > len(opts):
                raise ValueError(f"{{{inner}}} 要选 {pick[1]} 个但只有 {len(opts)} 个选项")
            if buf: nodes.append(("text", buf)); buf = ""
            nodes.append(("choice", [_parse_dynamic(o) for o in opts], pick))
            i = j + 1; continue
        if text[i] == "}":
            raise ValueError("动态提示词多出一个 }，检查花括号配对")
        buf += text[i]; i += 1
    if buf: nodes.append(("text", buf))
    return nodes

def _expand_nodes(nodes, wildcards, stack=()):
    """组合展开生成器（惰性，调用方按上限截断报错）。"""
    if not nodes:
        yield ""; return
    head, rest = nodes[0], nodes[1:]
    if head[0] == "text":
        for tail in _expand_nodes(rest, wildcards, stack):
            yield head[1] + tail
    elif head[0] == "wildcard":
        name = head[1]
        if name in stack:
            raise ValueError(f"通配符循环引用：{' -> '.join(stack + (name,))}")
        words = wildcards.get(name)
        if not words:
            raise ValueError(f"未知通配符 __{name}__，可用：{', '.join(sorted(wildcards))}"
                             "（或用 --wildcard-dir 提供同名 .txt）")
        for w in words:
            for mid in _expand_nodes(_parse_dynamic(w), wildcards, stack + (name,)):
                for tail in _expand_nodes(rest, wildcards, stack):
                    yield mid + tail
    else:  # choice
        _, options, pick = head
        expanded = [list(_expand_nodes(o, wildcards, stack)) for o in options]
        if pick is None:
            combos = [[v] for vals in expanded for v in vals]
            sep = ""
        else:
            lo, hi, sep = pick
            combos = []
            for k in range(lo, hi + 1):
                for idxs in itertools.combinations(range(len(expanded)), k):
                    for vals in itertools.product(*(expanded[i] for i in idxs)):
                        combos.append(list(vals))
        for combo in combos:
            for tail in _expand_nodes(rest, wildcards, stack):
                yield sep.join(combo) + tail

def _random_nodes(nodes, wildcards, rng, stack=()):
    out = []
    for node in nodes:
        if node[0] == "text":
            out.append(node[1])
        elif node[0] == "wildcard":
            name = node[1]
            if name in stack:
                raise ValueError(f"通配符循环引用：{' -> '.join(stack + (name,))}")
            words = wildcards.get(name)
            if not words:
                raise ValueError(f"未知通配符 __{name}__，可用：{', '.join(sorted(wildcards))}")
            out.append(_random_nodes(_parse_dynamic(rng.choice(words)),
                                     wildcards, rng, stack + (name,)))
        else:
            _, options, pick = node
            if pick is None:
                out.append(_random_nodes(rng.choice(options), wildcards, rng, stack))
            else:
                lo, hi, sep = pick
                k = rng.randint(lo, hi)
                chosen = rng.sample(options, k)
                out.append(sep.join(_random_nodes(o, wildcards, rng, stack)
                                    for o in chosen))
    return "".join(out)

def expand_prompt(template, mode="combinatorial", count=None, seed=42,
                  wildcards=None, wildcard_dir=None, max_results=100):
    """展开动态提示词。combinatorial 全组合（超 max_results 报错防爆量）；
    random 按 seed 确定性抽 count 条（去重，同种子同结果可复现）。"""
    if mode not in ("combinatorial", "random"):
        raise ValueError(f"未知展开模式 {mode}，可选 combinatorial/random")
    pool = builtin_wildcards()
    if wildcard_dir:
        pool.update(load_wildcard_dir(wildcard_dir))
    if wildcards:
        pool.update({k: list(v) for k, v in wildcards.items()})
    nodes = _parse_dynamic(str(template))
    if mode == "combinatorial":
        out = []
        for item in _expand_nodes(nodes, pool):
            out.append(item.strip())
            if len(out) > max_results:
                raise ValueError(f"组合数超过上限 {max_results} 条，已停止；"
                                 "减少选项或调高 --max（防误爆几千张图）")
        return out
    rng = random.Random(int(seed))
    want = int(count or 10)
    if want < 1 or want > max_results:
        raise ValueError(f"random 条数须为 1~{max_results}（现 {want}）")
    out, seen, tries = [], set(), 0
    while len(out) < want and tries < want * 50:
        tries += 1
        item = _random_nodes(nodes, pool, rng).strip()
        if item not in seen:
            seen.add(item); out.append(item)
    return out

# ---------------- 参数网格对比（学 SwarmUI Grid Generator / A1111 X/Y Plot，
# 只学思路：固定其余参数、扫一两个轴、出对照表；自写实现） ----------------
GRID_PARAMS = ("seed", "steps", "cfg", "denoise", "sampler", "scheduler",
               "style", "size", "prompt")

def parse_axis(spec):
    """'steps=12,25,40' -> ('steps', ['12','25','40'])。"""
    if "=" not in str(spec):
        raise ValueError(f"网格轴格式应为 参数=值1,值2（如 steps=12,25），现：{spec}")
    name, vals = str(spec).split("=", 1)
    name = name.strip()
    if name not in GRID_PARAMS:
        raise ValueError(f"未知网格参数 {name}，可选 {GRID_PARAMS}")
    values = [v.strip() for v in vals.split(",") if v.strip()]
    if not values:
        raise ValueError(f"网格轴 {name} 没有值")
    return name, values

def _apply_grid_value(wf, name, value):
    if name in ("seed", "steps"):
        for n in wf.find("sampler"): n.params[name] = int(float(value))
    elif name in ("cfg", "denoise"):
        for n in wf.find("sampler"): n.params[name] = float(value)
    elif name in ("sampler", "scheduler"):
        for n in wf.find("sampler"): n.params[name] = value
    elif name == "style":
        if value not in STYLE_PRESETS:
            raise ValueError(f"未知风格 {value}，可选 {list(STYLE_PRESETS)}")
        if not wf.find("style"):
            raise ValueError("工作流没有风格节点，无法扫 style 轴")
        for n in wf.find("style"): n.params["style"] = value
    elif name == "size":
        if value in SIZE_PRESETS:
            apply_size_preset(wf, value)
        elif "x" in value.lower():
            w, h = value.lower().split("x", 1)
            apply_size(wf, int(w), int(h))
        else:
            w, h = size_for_ratio(value, 1024)
            apply_size(wf, w, h)
    elif name == "prompt":
        set_prompt(wf, value)
    return wf

def grid_variants(wf, axes, max_variants=64):
    """axes=[(param,[values]),...] 笛卡尔积生成变体工作流（深拷贝不改原图）。
    返回 [{label, params:{轴:值}, workflow}]，每变体校验通过才交付。"""
    if not axes:
        raise ValueError("网格至少要一个轴（如 --x steps=12,25）")
    names = [a[0] for a in axes]
    if len(set(names)) != len(names):
        raise ValueError(f"网格轴重复：{names}")
    total = 1
    for _, vals in axes: total *= len(vals)
    if total > max_variants:
        raise ValueError(f"网格共 {total} 个变体，超过上限 {max_variants}，已停止")
    out = []
    for combo in itertools.product(*(vals for _, vals in axes)):
        snap = Workflow.from_dict(copy.deepcopy(wf.to_dict()))
        params = dict(zip(names, combo))
        for name, value in params.items():
            _apply_grid_value(snap, name, value)
        v = snap.validate()
        if not v.ok:
            raise ValueError(f"网格变体 {params} 校验失败：" + "；".join(v.errors))
        label = " ".join(f"{k}={v}" for k, v in params.items())
        snap.name = f"{wf.name}·网格 {label}"
        out.append({"label": label, "params": params, "workflow": snap})
    return out

def run_grid(wf, axes, out_dir="outputs", history=None):
    """占位模式真跑网格：逐变体出图 + 对照拼图 grid-contact.png +
    grid.json/grid.html 对照表（学 X/Y Plot 的对照浏览，自写）。
    真出图请用 grid --queue 入队后 queue-run --mode comfy/sdwebui。"""
    variants = grid_variants(wf, axes)
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    cols = len(axes[0][1])
    rows = (len(variants) + cols - 1) // cols
    cells = []
    for i, var in enumerate(variants):
        vwf = var["workflow"]
        for n in vwf.find("save"):
            n.params["prefix"] = f"grid-{i:02d}"
        res = execute_placeholder(vwf, out_dir)
        img_path = res["saved"][0] if res["saved"] else None
        cells.append({"index": i, "label": var["label"], "params": var["params"],
                      "image": img_path, "prompt": res["prompt"],
                      "placeholder": True})
        if history is not None:
            history.record(vwf, res["saved"], placeholder=True, source="grid",
                           seed=get_seed(vwf))
    # 对照拼图：缩略到统一格子（纯标准库最近邻，白底间隔）
    contact = None
    thumbs = []
    for c in cells:
        if c["image"]:
            im = load_image_file(c["image"])
            tw = 256
            thumbs.append(resize_nearest(im, tw, max(8, round(im.height * tw / im.width))))
    if thumbs:
        cw = max(t.width for t in thumbs); ch = max(t.height for t in thumbs)
        gap = 6
        W, H = cols * cw + (cols + 1) * gap, rows * ch + (rows + 1) * gap
        buf = bytearray(b"\xff" * (W * H * 3))
        for i, t in enumerate(thumbs):
            ox = gap + (i % cols) * (cw + gap); oy = gap + (i // cols) * (ch + gap)
            for y in range(t.height):
                src = t.rgb[y * t.width * 3:(y + 1) * t.width * 3]
                dst = ((oy + y) * W + ox) * 3
                buf[dst:dst + len(src)] = src
        contact = str(out_dir / "grid-contact.png")
        Path(contact).write_bytes(encode_png(RasterImage(W, H, bytes(buf))))
    report = {"axes": [{"param": n, "values": v} for n, v in axes],
              "cols": cols, "rows": rows, "cells": cells, "contact": contact,
              "placeholder": True,
              "note": "占位预览对照（非 AI 生成，占位图只随提示词/种子变化，步数/CFG 等参数差异要接真端点才看得出）；真图用 grid --queue 入队后接端点跑"}
    (out_dir / "grid.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    cards = "".join(
        f'<figure><img src="{html.escape(Path(c["image"]).name if c["image"] else "")}">'
        f"<figcaption>{html.escape(c['label'])}</figcaption></figure>"
        for c in cells)
    (out_dir / "grid.html").write_text(
        "<!doctype html><meta charset=utf-8><title>小狗绘图参数网格对照</title>"
        f"<h1>参数网格对照（占位预览，非 AI 生成；步数/CFG 差异需接真端点才看得出）</h1>"
        f'<div style="display:grid;grid-template-columns:repeat({cols},1fr);gap:8px">'
        f"{cards}</div>", encoding="utf-8")
    report["html"] = str(out_dir / "grid.html")
    report["json"] = str(out_dir / "grid.json")
    return report
