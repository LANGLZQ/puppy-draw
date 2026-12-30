"""小狗绘图核心：节点工作流数据模型、校验、拓扑执行、预设、JSON 导入导出、
本地 ComfyUI / SD WebUI 端点对接（真实 HTTP 代码路径）、无端点时的占位预览图。

纯标准库。诚实原则：本软件不内置扩散模型、不下载模型；没有本地端点时生成的
只是确定性占位预览图（验证管线用），绝不冒充 AI 出图。
"""
import base64, hashlib, json, math, os, random, struct, time, urllib.error
import urllib.parse, urllib.request, uuid, zlib
from dataclasses import dataclass, field, asdict
from pathlib import Path

VERSION = "1.3.0"
WORKFLOW_FORMAT = "puppy-draw-workflow"
WORKFLOW_VERSION = 1

def home() -> Path:
    return Path(os.environ.get("PUPPY_DRAW_HOME", Path.home() / ".puppy-draw"))

# ---------------- 节点类型注册表 ----------------
# ports: 输入/输出端口名 -> 数据类型；required: 必连输入；defaults: 默认参数
NODE_TYPES = {
    "prompt":   {"label": "正向提示词", "color": "#4a90d9", "inputs": {},
                 "outputs": {"text": "TEXT"}, "required": [],
                 "defaults": {"text": "a cute puppy in a sunny garden, detailed"}},
    "negative": {"label": "负向提示词", "color": "#9b59b6", "inputs": {},
                 "outputs": {"text": "TEXT"}, "required": [],
                 "defaults": {"text": "blurry, low quality, deformed, watermark"}},
    "style":    {"label": "风格预设", "color": "#e67e22",
                 "inputs": {"text": "TEXT"}, "outputs": {"text": "TEXT"},
                 "required": ["text"], "defaults": {"style": "写实"}},
    "model":    {"label": "模型", "color": "#27ae60", "inputs": {},
                 "outputs": {"model": "MODEL"}, "required": [],
                 "defaults": {"checkpoint": "", "vae": ""}},
    "lora":     {"label": "LoRA", "color": "#16a085",
                 "inputs": {"model": "MODEL"}, "outputs": {"model": "MODEL"},
                 "required": ["model"], "defaults": {"name": "", "strength": 0.8}},
    "latent":   {"label": "画布尺寸", "color": "#7f8c8d", "inputs": {},
                 "outputs": {"latent": "LATENT"}, "required": [],
                 "defaults": {"width": 768, "height": 768, "batch": 1}},
    "image_input": {"label": "输入图片（图生图）", "color": "#8e44ad",
                 "inputs": {}, "outputs": {"image": "IMAGE"}, "required": [],
                 "defaults": {"path": "", "mask_path": ""}},
    "controlnet": {"label": "ControlNet 控制", "color": "#d35400",
                 "inputs": {"text": "TEXT", "image": "IMAGE"},
                 "outputs": {"text": "TEXT"}, "required": ["text", "image"],
                 "defaults": {"model": "", "strength": 0.8,
                              "start_percent": 0.0, "end_percent": 1.0,
                              "preprocessor": "none"}},
    "sampler":  {"label": "采样器", "color": "#c0392b",
                 "inputs": {"model": "MODEL", "positive": "TEXT",
                            "negative": "TEXT", "latent": "LATENT",
                            "image": "IMAGE"},
                 "outputs": {"image": "IMAGE"},
                 "required": ["model", "positive", "latent"],
                 "defaults": {"seed": 42, "steps": 25, "cfg": 7.0,
                              "sampler": "dpmpp_2m", "scheduler": "karras",
                              "denoise": 1.0}},
    "upscale":  {"label": "放大", "color": "#2980b9",
                 "inputs": {"image": "IMAGE"}, "outputs": {"image": "IMAGE"},
                 "required": ["image"],
                 "defaults": {"scale": 2.0, "method": "nearest-exact"}},
    "save":     {"label": "保存图片", "color": "#2c3e50",
                 "inputs": {"image": "IMAGE"}, "outputs": {},
                 "required": ["image"],
                 "defaults": {"prefix": "puppy-draw", "format": "png"}},
}

CONTROLNET_PREPROCESSORS = ["none", "canny", "depth", "openpose", "lineart",
                            "scribble", "softedge", "tile"]

STYLE_PRESETS = {
    "无": "",
    "写实": ", photorealistic, sharp focus, natural lighting, 8k detail",
    "动漫": ", anime style, vibrant colors, clean lineart, studio quality",
    "水彩": ", watercolor painting, soft washes, paper texture",
    "油画": ", oil painting, visible brushstrokes, classical composition",
    "像素": ", pixel art, 16-bit game sprite, crisp pixels",
    "赛博朋克": ", cyberpunk, neon lights, futuristic city, cinematic",
    "国风": ", chinese ink painting style, elegant, misty mountains",
}

# 参数预设（学 Fooocus 强默认：新手一键套用，老手再改节点）
PARAM_PRESETS = {
    "快速预览": {"width": 512, "height": 512, "steps": 12, "cfg": 6.0,
                 "sampler": "euler", "scheduler": "normal", "style": "无"},
    "均衡":     {"width": 768, "height": 768, "steps": 25, "cfg": 7.0,
                 "sampler": "dpmpp_2m", "scheduler": "karras", "style": "写实"},
    "高清精细": {"width": 1024, "height": 1024, "steps": 40, "cfg": 7.5,
                 "sampler": "dpmpp_2m", "scheduler": "karras", "style": "写实"},
    "动漫":     {"width": 768, "height": 1024, "steps": 28, "cfg": 7.0,
                 "sampler": "dpmpp_2m", "scheduler": "karras", "style": "动漫"},
    "竖屏壁纸": {"width": 768, "height": 1344, "steps": 30, "cfg": 7.0,
                 "sampler": "dpmpp_2m", "scheduler": "karras", "style": "写实"},
}

SAMPLERS = ["euler", "euler_ancestral", "heun", "dpmpp_2m", "dpmpp_sde",
            "ddim", "uni_pc", "lcm"]
SCHEDULERS = ["normal", "karras", "exponential", "sgm_uniform", "simple"]

NODE_MODES = ("normal", "bypass", "mute")  # 学 ComfyUI Bypass/Mute，自写语义见 effective_workflow
# 可旁路的节点：有同类型输入→输出可直通（风格/LoRA/ControlNet/放大）
BYPASSABLE = ("style", "lora", "controlnet", "upscale")

@dataclass
class Node:
    id: str
    type: str
    x: float = 0.0
    y: float = 0.0
    params: dict = field(default_factory=dict)
    mode: str = "normal"  # normal|bypass|mute，旧 JSON 无此字段默认 normal
    def __post_init__(self):
        if self.type in NODE_TYPES:
            merged = dict(NODE_TYPES[self.type]["defaults"]); merged.update(self.params)
            self.params = merged

@dataclass
class Edge:
    from_node: str
    from_port: str
    to_node: str
    to_port: str

@dataclass
class Validation:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    @property
    def ok(self): return not self.errors

class Workflow:
    def __init__(self, name="未命名工作流", nodes=None, edges=None, tags=None):
        self.name = name
        self.nodes = list(nodes or [])
        self.edges = list(edges or [])
        self.tags = list(tags or [])  # 学 InvokeAI Workflow Tags：任意文本标签便于检索

    # ---- 增删改 ----
    def node(self, node_id):
        for n in self.nodes:
            if n.id == node_id: return n
        raise KeyError(f"没有节点 {node_id}")

    def add_node(self, node_type, x=0.0, y=0.0, params=None, node_id=None):
        if node_type not in NODE_TYPES:
            raise ValueError(f"未知节点类型 {node_type}，可选：{', '.join(NODE_TYPES)}")
        if node_id is None:
            i = 1
            while any(n.id == f"{node_type}-{i}" for n in self.nodes): i += 1
            node_id = f"{node_type}-{i}"
        if any(n.id == node_id for n in self.nodes):
            raise ValueError(f"节点 id 重复：{node_id}")
        n = Node(node_id, node_type, x, y, params or {})
        self.nodes.append(n); return n

    def remove_node(self, node_id):
        self.node(node_id)
        self.nodes = [n for n in self.nodes if n.id != node_id]
        self.edges = [e for e in self.edges
                      if e.from_node != node_id and e.to_node != node_id]

    def connect(self, from_node, from_port, to_node, to_port):
        """连线并立即校验类型/占用/成环，非法直接报错（GUI 与 CLI 共用）。"""
        src, dst = self.node(from_node), self.node(to_node)
        st, dt = NODE_TYPES[src.type], NODE_TYPES[dst.type]
        if from_port not in st["outputs"]:
            raise ValueError(f"{src.id} 没有输出端口 {from_port}")
        if to_port not in dt["inputs"]:
            raise ValueError(f"{dst.id} 没有输入端口 {to_port}")
        if st["outputs"][from_port] != dt["inputs"][to_port]:
            raise ValueError(f"类型不匹配：{st['outputs'][from_port]} 不能连到 "
                             f"{dt['inputs'][to_port]}（{from_node}.{from_port} → {to_node}.{to_port}）")
        if any(e.to_node == to_node and e.to_port == to_port for e in self.edges):
            raise ValueError(f"{to_node}.{to_port} 已有连线，先断开再连")
        e = Edge(from_node, from_port, to_node, to_port)
        self.edges.append(e)
        try:
            self.topological_order()
        except ValueError:
            self.edges.remove(e); raise ValueError("这条连线会形成环，已拒绝")
        return e

    def disconnect(self, to_node, to_port):
        before = len(self.edges)
        self.edges = [e for e in self.edges
                      if not (e.to_node == to_node and e.to_port == to_port)]
        return len(self.edges) != before

    def auto_connect(self, from_node, to_node):
        """GUI 基础连线：自动找第一对类型匹配且空闲的端口。"""
        src, dst = self.node(from_node), self.node(to_node)
        for op, ot in NODE_TYPES[src.type]["outputs"].items():
            for ip, it in NODE_TYPES[dst.type]["inputs"].items():
                if ot == it and not any(e.to_node == to_node and e.to_port == ip
                                        for e in self.edges):
                    return self.connect(from_node, op, to_node, ip)
        raise ValueError(f"{from_node} 与 {to_node} 之间没有可连的空闲同类型端口")

    # ---- 校验 / 拓扑 ----
    def topological_order(self):
        indeg = {n.id: 0 for n in self.nodes}
        adj = {n.id: [] for n in self.nodes}
        for e in self.edges:
            if e.from_node in adj and e.to_node in indeg:
                adj[e.from_node].append(e.to_node); indeg[e.to_node] += 1
        queue = [nid for nid, d in indeg.items() if d == 0]
        order = []
        while queue:
            nid = queue.pop(0); order.append(nid)
            for nxt in adj[nid]:
                indeg[nxt] -= 1
                if indeg[nxt] == 0: queue.append(nxt)
        if len(order) != len(self.nodes):
            raise ValueError("工作流存在环，无法确定执行顺序")
        return order

    def validate(self) -> Validation:
        v = Validation()
        ids = [n.id for n in self.nodes]
        if len(ids) != len(set(ids)): v.errors.append("节点 id 重复")
        for n in self.nodes:
            if n.type not in NODE_TYPES:
                v.errors.append(f"{n.id}: 未知节点类型 {n.type}"); continue
            if n.mode not in NODE_MODES:
                v.errors.append(f"{n.id}: 未知节点状态 {n.mode}，可选 {NODE_MODES}")
            if n.mode == "bypass" and n.type not in BYPASSABLE:
                v.errors.append(f"{n.id}（{NODE_TYPES[n.type]['label']}）不能旁路，"
                                f"只有 {BYPASSABLE} 可直通；整支关掉请用 mute")
            if n.mode != "normal":
                continue  # 旁路/静音节点的参数与必需连线不参与校验（切回时再查）
            spec = NODE_TYPES[n.type]
            for port in spec["required"]:
                if not any(e.to_node == n.id and e.to_port == port for e in self.edges):
                    # 图生图：采样器接了输入图片时 latent 可省（尺寸取原图）
                    if n.type == "sampler" and port == "latent" and any(
                            e.to_node == n.id and e.to_port == "image"
                            for e in self.edges):
                        continue
                    v.errors.append(f"{n.id}（{spec['label']}）缺少必需连线：{port}")
            v.errors += _validate_params(n)
        # 上游被静音/旁路断开后，下游必需输入落空要在有效图上查出来
        if any(n.mode != "normal" for n in self.nodes) and not v.errors:
            eff = self.effective_workflow()
            for n in eff.nodes:
                spec = NODE_TYPES[n.type]
                for port in spec["required"]:
                    if any(e.to_node == n.id and e.to_port == port
                           for e in eff.edges):
                        continue
                    if n.type == "sampler" and port == "latent" and any(
                            e.to_node == n.id and e.to_port == "image"
                            for e in eff.edges):
                        continue
                    v.errors.append(f"{n.id}（{spec['label']}）缺少必需连线：{port}"
                                    "（上游被静音/旁路断开）")
        seen_inputs = set()
        for e in self.edges:
            try: src, dst = self.node(e.from_node), self.node(e.to_node)
            except KeyError:
                v.errors.append(f"连线引用了不存在的节点：{e.from_node} → {e.to_node}"); continue
            if src.type in NODE_TYPES and dst.type in NODE_TYPES:
                ot = NODE_TYPES[src.type]["outputs"].get(e.from_port)
                it = NODE_TYPES[dst.type]["inputs"].get(e.to_port)
                if ot is None: v.errors.append(f"{e.from_node} 没有输出端口 {e.from_port}")
                elif it is None: v.errors.append(f"{e.to_node} 没有输入端口 {e.to_port}")
                elif ot != it: v.errors.append(
                    f"类型不匹配：{e.from_node}.{e.from_port}({ot}) → {e.to_node}.{e.to_port}({it})")
            key = (e.to_node, e.to_port)
            if key in seen_inputs: v.errors.append(f"{e.to_node}.{e.to_port} 有多条连线")
            seen_inputs.add(key)
        try: self.topological_order()
        except ValueError as ex: v.errors.append(str(ex))
        _eff_types = [n.type for n in self.effective_workflow().nodes] \
            if any(n.mode != "normal" for n in self.nodes) else [n.type for n in self.nodes]
        if "save" not in _eff_types:
            v.warnings.append("没有「保存图片」节点，执行后不会落盘")
        if "sampler" not in _eff_types:
            v.warnings.append("没有「采样器」节点，这不是完整的出图管线")
        for n in self.nodes:
            if n.mode == "bypass":
                v.warnings.append(f"{n.id}: 已旁路（执行时直通跳过，切回 normal 恢复）")
            if n.mode == "mute":
                v.warnings.append(f"{n.id}: 已静音（该节点不执行）")
            if n.mode != "normal":
                continue
            if n.type == "model" and not str(n.params.get("checkpoint", "")).strip():
                v.warnings.append(f"{n.id}: 未填模型 checkpoint（占位模式可忽略，真出图必须填）")
            if n.type == "prompt" and not str(n.params.get("text", "")).strip():
                v.warnings.append(f"{n.id}: 正向提示词为空")
            if n.type == "image_input" and not str(n.params.get("path", "")).strip():
                v.warnings.append(f"{n.id}: 未填输入图片路径（图生图/ControlNet 必须填）")
            if n.type == "controlnet" and not str(n.params.get("model", "")).strip():
                v.warnings.append(f"{n.id}: 未填 ControlNet 模型文件名（真出图必须填）")
        return v

    # ---- JSON 导入导出 ----
    def to_dict(self):
        return {"format": WORKFLOW_FORMAT, "version": WORKFLOW_VERSION,
                "name": self.name, "tags": list(self.tags),
                "nodes": [asdict(n) for n in self.nodes],
                "edges": [asdict(e) for e in self.edges]}

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or data.get("format") != WORKFLOW_FORMAT:
            raise ValueError("不是小狗绘图工作流 JSON（format 字段不对）")
        nodes = [Node(str(n["id"]), str(n["type"]), float(n.get("x", 0)),
                      float(n.get("y", 0)), dict(n.get("params", {})),
                      str(n.get("mode", "normal")))
                 for n in data.get("nodes", [])]
        edges = [Edge(str(e["from_node"]), str(e["from_port"]),
                      str(e["to_node"]), str(e["to_port"]))
                 for e in data.get("edges", [])]
        tags = [str(t) for t in data.get("tags", []) if str(t).strip()]
        return cls(str(data.get("name", "未命名工作流")), nodes, edges, tags)

    def save_json(self, path):
        path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return path

    @classmethod
    def load_json(cls, path):
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def find(self, node_type):
        return [n for n in self.nodes if n.type == node_type]

    def upstream(self, node_id, port):
        for e in self.edges:
            if e.to_node == node_id and e.to_port == port:
                return self.node(e.from_node)
        return None

    def set_node_mode(self, node_id, mode):
        """学 ComfyUI：bypass=跳过该节点同类型直通（临时关风格/LoRA/ControlNet/
        放大不用拆线）；mute=该节点及下游整支不执行。状态随 JSON 保存。"""
        if mode not in NODE_MODES:
            raise ValueError(f"未知节点状态 {mode}，可选 {NODE_MODES}")
        n = self.node(node_id)
        if mode == "bypass" and n.type not in BYPASSABLE:
            raise ValueError(f"{node_id}（{NODE_TYPES[n.type]['label']}）不能旁路："
                             f"只有 {BYPASSABLE} 有同类型直通端口；"
                             "整支关掉请用 mute")
        n.mode = mode
        return n

    def effective_workflow(self):
        """把 bypass/mute 展开成真正执行的图：旁路节点被上游直连下游替代，
        静音节点被移除（下游缺必需输入由 validate 在有效图上报错，
        不悄悄连下游一起吞掉）。原图不变（状态保留可切回）。"""
        wf = Workflow.from_dict(json.loads(json.dumps(self.to_dict())))
        muted = {n.id for n in wf.nodes if n.mode == "mute"}
        if muted:
            wf.nodes = [n for n in wf.nodes if n.id not in muted]
            wf.edges = [e for e in wf.edges
                        if e.from_node not in muted and e.to_node not in muted]
        # bypass：逐个直通重连（支持串联旁路，如 LoRA 串/ControlNet 串）
        for n in list(wf.nodes):
            if n.mode != "bypass":
                continue
            spec = NODE_TYPES.get(n.type, {"inputs": {}, "outputs": {}})
            out_port, out_type = next(iter(spec["outputs"].items()), (None, None))
            src_edge = next((e for e in wf.edges if e.to_node == n.id
                             and spec["inputs"].get(e.to_port) == out_type), None)
            down = [e for e in wf.edges if e.from_node == n.id]
            wf.edges = [e for e in wf.edges
                        if e.from_node != n.id and e.to_node != n.id]
            if src_edge is not None:
                for e in down:
                    wf.edges.append(Edge(src_edge.from_node, src_edge.from_port,
                                         e.to_node, e.to_port))
            wf.nodes = [x for x in wf.nodes if x.id != n.id]
        for n in wf.nodes:
            n.mode = "normal"
        return wf

def _validate_params(n: Node):
    errs, p = [], n.params
    def num(key):
        try: return float(p.get(key))
        except (TypeError, ValueError): return None
    if n.type == "latent":
        for k in ("width", "height"):
            val = num(k)
            if val is None or not (64 <= val <= 4096) or int(val) % 8:
                errs.append(f"{n.id}: {k} 须为 64~4096 且是 8 的倍数（现 {p.get(k)}）")
        if not (1 <= (num("batch") or 0) <= 16):
            errs.append(f"{n.id}: batch 须为 1~16")
    elif n.type == "sampler":
        if not (1 <= (num("steps") or 0) <= 150): errs.append(f"{n.id}: steps 须为 1~150")
        if not (0 <= (num("cfg") if num("cfg") is not None else -1) <= 30):
            errs.append(f"{n.id}: cfg 须为 0~30")
        if (num("seed") if num("seed") is not None else -2) < -1:
            errs.append(f"{n.id}: seed 须 >= -1（-1=随机）")
        if p.get("sampler") not in SAMPLERS:
            errs.append(f"{n.id}: 未知采样器 {p.get('sampler')}，可选 {SAMPLERS}")
        if p.get("scheduler") not in SCHEDULERS:
            errs.append(f"{n.id}: 未知调度器 {p.get('scheduler')}，可选 {SCHEDULERS}")
        if not (0 < (num("denoise") or 0) <= 1): errs.append(f"{n.id}: denoise 须为 (0,1]")
    elif n.type == "upscale":
        if not (1 <= (num("scale") or 0) <= 4): errs.append(f"{n.id}: 放大倍数须为 1~4")
    elif n.type == "lora":
        if not (0 <= (num("strength") if num("strength") is not None else -1) <= 2):
            errs.append(f"{n.id}: LoRA 强度须为 0~2")
    elif n.type == "style":
        if p.get("style") not in STYLE_PRESETS:
            errs.append(f"{n.id}: 未知风格 {p.get('style')}，可选 {list(STYLE_PRESETS)}")
    elif n.type == "controlnet":
        if not (0 <= (num("strength") if num("strength") is not None else -1) <= 2):
            errs.append(f"{n.id}: ControlNet 强度须为 0~2")
        sp, ep = num("start_percent"), num("end_percent")
        if sp is None or ep is None or not (0 <= sp < ep <= 1):
            errs.append(f"{n.id}: ControlNet start/end 须满足 0<=start<end<=1")
        if p.get("preprocessor") not in CONTROLNET_PREPROCESSORS:
            errs.append(f"{n.id}: 未知预处理器 {p.get('preprocessor')}，"
                        f"可选 {CONTROLNET_PREPROCESSORS}（none=已预处理好的控制图）")
    elif n.type == "save":
        if p.get("format") not in ("png", "ppm", "bmp"):
            errs.append(f"{n.id}: 保存格式只支持 png/ppm/bmp")
    return errs

def default_workflow(prompt=None, preset="均衡") -> Workflow:
    """默认文生图管线：提示词→风格→采样 ←模型/负向/尺寸 →放大→保存。"""
    wf = Workflow("默认文生图")
    wf.add_node("prompt", 40, 60, {"text": prompt} if prompt else {}, "prompt-1")
    wf.add_node("style", 300, 60, {}, "style-1")
    wf.add_node("negative", 40, 220, {}, "negative-1")
    wf.add_node("model", 40, 380, {}, "model-1")
    wf.add_node("latent", 300, 380, {}, "latent-1")
    wf.add_node("sampler", 580, 200, {}, "sampler-1")
    wf.add_node("upscale", 860, 200, {"scale": 1.0}, "upscale-1")
    wf.add_node("save", 1120, 200, {}, "save-1")
    wf.connect("prompt-1", "text", "style-1", "text")
    wf.connect("style-1", "text", "sampler-1", "positive")
    wf.connect("negative-1", "text", "sampler-1", "negative")
    wf.connect("model-1", "model", "sampler-1", "model")
    wf.connect("latent-1", "latent", "sampler-1", "latent")
    wf.connect("sampler-1", "image", "upscale-1", "image")
    wf.connect("upscale-1", "image", "save-1", "image")
    if preset: apply_preset(wf, preset)
    return wf

def apply_preset(wf: Workflow, preset_name: str) -> Workflow:
    if preset_name not in PARAM_PRESETS:
        raise ValueError(f"未知预设 {preset_name}，可选：{', '.join(PARAM_PRESETS)}")
    p = PARAM_PRESETS[preset_name]
    for n in wf.find("latent"):
        n.params.update(width=p["width"], height=p["height"])
    for n in wf.find("sampler"):
        n.params.update(steps=p["steps"], cfg=p["cfg"],
                        sampler=p["sampler"], scheduler=p["scheduler"])
    for n in wf.find("style"):
        n.params["style"] = p["style"]
    return wf

def resolve_prompt(wf: Workflow):
    """沿 sampler.positive 上游追溯，拼出最终正/负提示词（含风格后缀）。
    旁路的风格/ControlNet 不拼、静音支不算（走有效图）。"""
    if any(n.mode != "normal" for n in wf.nodes):
        wf = wf.effective_workflow()
    samplers = wf.find("sampler")
    if not samplers: return "", ""
    s = samplers[0]
    def text_of(node, depth=0):
        if node is None or depth > 20: return ""
        if node.type in ("prompt", "negative"): return str(node.params.get("text", ""))
        if node.type == "style":
            base = text_of(wf.upstream(node.id, "text"), depth + 1)
            return base + STYLE_PRESETS.get(node.params.get("style", "无"), "")
        if node.type == "controlnet":  # 控制节点透传正向提示词
            return text_of(wf.upstream(node.id, "text"), depth + 1)
        return ""
    return (text_of(wf.upstream(s.id, "positive")),
            text_of(wf.upstream(s.id, "negative")))

# ---------------- 光栅图（纯标准库 PNG/PPM/BMP） ----------------
@dataclass
class RasterImage:
    width: int
    height: int
    rgb: bytes  # width*height*3
    def __post_init__(self):
        if len(self.rgb) != self.width * self.height * 3:
            raise ValueError("像素数据长度与尺寸不符")

def _png_chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

def encode_png(img: RasterImage) -> bytes:
    raw = b"".join(b"\x00" + img.rgb[y * img.width * 3:(y + 1) * img.width * 3]
                   for y in range(img.height))
    ihdr = struct.pack(">IIBBBBB", img.width, img.height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(raw, 6)) + _png_chunk(b"IEND", b""))

def encode_ppm(img: RasterImage) -> bytes:
    return f"P6\n{img.width} {img.height}\n255\n".encode() + img.rgb

def encode_bmp(img: RasterImage) -> bytes:
    row = img.width * 3; pad = (-row) % 4
    data = b"".join(img.rgb[y * row:(y + 1) * row][::-1] if False else
                    b"".join(img.rgb[y * row + x * 3:y * row + x * 3 + 3][::-1]
                             for x in range(img.width)) + b"\x00" * pad
                    for y in range(img.height - 1, -1, -1))
    size = 54 + len(data)
    return (b"BM" + struct.pack("<IHHI", size, 0, 0, 54)
            + struct.pack("<IiiHHIIiiII", 40, img.width, img.height, 1, 24,
                          0, len(data), 2835, 2835, 0, 0) + data)

ENCODERS = {"png": encode_png, "ppm": encode_ppm, "bmp": encode_bmp}

def resize_nearest(img: RasterImage, new_w, new_h) -> RasterImage:
    new_w, new_h = max(1, int(new_w)), max(1, int(new_h))
    if (new_w, new_h) == (img.width, img.height): return img
    out = bytearray(new_w * new_h * 3)
    for y in range(new_h):
        sy = min(img.height - 1, y * img.height // new_h)
        for x in range(new_w):
            sx = min(img.width - 1, x * img.width // new_w)
            si, di = (sy * img.width + sx) * 3, (y * new_w + x) * 3
            out[di:di + 3] = img.rgb[si:si + 3]
    return RasterImage(new_w, new_h, bytes(out))


# ---------------- 输入图片解码（纯标准库 PNG/PPM/BMP，供图生图/蒙版） ----------------
def decode_png(data: bytes) -> RasterImage:
    """解 8/16 位非交织 PNG（灰度/真彩/调色板/灰度+alpha/RGBA），
    alpha 与白底合成。交织（Adam7）如实报错，不假装支持。"""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("不是 PNG 文件")
    pos, idat, plte, trns = 8, b"", None, None
    width = height = bit_depth = color_type = interlace = None
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag, chunk = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            (width, height, bit_depth, color_type, _c, _f,
             interlace) = struct.unpack(">IIBBBBB", chunk[:13])
        elif tag == b"PLTE": plte = chunk
        elif tag == b"tRNS": trns = chunk
        elif tag == b"IDAT": idat += chunk
        elif tag == b"IEND": break
    if width is None or not idat:
        raise ValueError("PNG 缺 IHDR/IDAT，文件可能损坏")
    if interlace:
        raise ValueError("暂不支持交织（Adam7）PNG，请另存为非交织 PNG/PPM/BMP")
    if bit_depth not in (8, 16):
        raise ValueError(f"暂不支持 {bit_depth} 位 PNG（支持 8/16 位）")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise ValueError(f"不支持的 PNG 颜色类型 {color_type}")
    raw = zlib.decompress(idat)
    bpp = channels * (bit_depth // 8)          # 每像素字节数（过滤用）
    stride = width * bpp
    if len(raw) < height * (stride + 1):
        raise ValueError("PNG 像素数据不完整，文件可能损坏")
    rows, prev, off = [], bytearray(stride), 0
    for _y in range(height):
        ftype = raw[off]; line = bytearray(raw[off + 1:off + 1 + stride])
        off += stride + 1
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if ftype == 1: line[i] = (line[i] + a) & 0xFF
            elif ftype == 2: line[i] = (line[i] + b) & 0xFF
            elif ftype == 3: line[i] = (line[i] + (a + b) // 2) & 0xFF
            elif ftype == 4:
                pp = a + b - c
                pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pred) & 0xFF
            elif ftype != 0:
                raise ValueError(f"PNG 未知过滤类型 {ftype}")
        rows.append(bytes(line)); prev = line
    step = bit_depth // 8
    out = bytearray(width * height * 3)
    for y, line in enumerate(rows):
        for x in range(width):
            px = line[x * bpp:(x + 1) * bpp:step]  # 16 位取高字节
            if color_type == 3:
                idx = px[0] * 3
                if plte is None or idx + 2 >= len(plte):
                    raise ValueError("调色板 PNG 缺 PLTE 或索引越界")
                r, g, b = plte[idx], plte[idx + 1], plte[idx + 2]
                a = trns[px[0]] if trns and px[0] < len(trns) else 255
            elif color_type == 0:
                r = g = b = px[0]; a = 255
            elif color_type == 4:
                r = g = b = px[0]; a = px[1]
            elif color_type == 2:
                r, g, b, a = px[0], px[1], px[2], 255
            else:
                r, g, b, a = px[0], px[1], px[2], px[3]
            i = (y * width + x) * 3
            out[i] = (r * a + 255 * (255 - a)) // 255
            out[i + 1] = (g * a + 255 * (255 - a)) // 255
            out[i + 2] = (b * a + 255 * (255 - a)) // 255
    return RasterImage(width, height, bytes(out))

def decode_ppm(data: bytes) -> RasterImage:
    parts, idx = [], 0
    while len(parts) < 4:  # 魔数/宽/高/最大值，支持 # 注释
        while idx < len(data) and chr(data[idx]) in " \t\r\n": idx += 1
        if idx < len(data) and data[idx:idx + 1] == b"#":
            while idx < len(data) and data[idx] not in (10, 13): idx += 1
            continue
        start = idx
        while idx < len(data) and chr(data[idx]) not in " \t\r\n": idx += 1
        parts.append(data[start:idx])
    idx += 1
    magic = parts[0].decode("ascii", "replace")
    width, height, maxval = int(parts[1]), int(parts[2]), int(parts[3])
    if maxval <= 0 or maxval > 65535:
        raise ValueError("PPM 最大值不合法")
    channels = 3 if magic in ("P6", "P3") else 1
    if magic in ("P6", "P5"):
        bps = 2 if maxval > 255 else 1
        need = width * height * channels * bps
        body = data[idx:idx + need]
        if len(body) < need:
            raise ValueError("PPM 像素数据不完整")
        vals = [body[i] if bps == 1 else body[i] for i in range(0, need, bps)]
    elif magic in ("P3", "P2"):
        vals = [int(v) for v in data[idx:].split()[:width * height * channels]]
        if len(vals) < width * height * channels:
            raise ValueError("PPM 像素数据不完整")
    else:
        raise ValueError(f"不支持的 PPM 类型 {magic}（支持 P2/P3/P5/P6）")
    out = bytearray(width * height * 3)
    for i in range(width * height):
        if channels == 3:
            r, g, b = vals[i * 3:i * 3 + 3]
        else:
            r = g = b = vals[i]
        out[i * 3] = r * 255 // maxval
        out[i * 3 + 1] = g * 255 // maxval
        out[i * 3 + 2] = b * 255 // maxval
    return RasterImage(width, height, bytes(out))

def decode_bmp(data: bytes) -> RasterImage:
    if data[:2] != b"BM" or len(data) < 54:
        raise ValueError("不是 BMP 文件")
    offset = struct.unpack("<I", data[10:14])[0]
    header = struct.unpack("<I", data[14:18])[0]
    if header < 40:
        raise ValueError("暂不支持旧版 BMP 头")
    width, height = struct.unpack("<ii", data[18:26])
    planes, bpp = struct.unpack("<HH", data[26:30])
    compression = struct.unpack("<I", data[30:34])[0]
    if planes != 1 or compression != 0 or bpp not in (24, 32, 8):
        raise ValueError(f"暂不支持该 BMP（bpp={bpp} compression={compression}，"
                         "支持未压缩 8/24/32 位）")
    top_down = height < 0
    height = abs(height)
    palette = []
    if bpp == 8:
        for i in range(256):
            o = 14 + header + i * 4
            if o + 2 < len(data):
                palette.append((data[o + 2], data[o + 1], data[o]))
    row_bytes = ((width * bpp + 31) // 32) * 4
    out = bytearray(width * height * 3)
    for row in range(height):
        y = row if top_down else height - 1 - row
        base = offset + row * row_bytes
        for x in range(width):
            if bpp == 8:
                r, g, b = palette[data[base + x]] if data[base + x] < len(palette) else (0, 0, 0)
            else:
                o = base + x * (bpp // 8)
                b, g, r = data[o], data[o + 1], data[o + 2]
            i = (y * width + x) * 3
            out[i], out[i + 1], out[i + 2] = r, g, b
    return RasterImage(width, height, bytes(out))

def load_image_file(path) -> RasterImage:
    """按文件头识别 PNG/PPM/BMP 并解码；JPEG 等如实报错（纯标准库无解码器，
    真出图时原文件直接交给端点，不受此限）。"""
    p = Path(path).expanduser()
    if not p.is_file():
        raise ValueError(f"输入图片不存在：{p}")
    data = p.read_bytes()
    if data[:8] == b"\x89PNG\r\n\x1a\n": return decode_png(data)
    if data[:2] in (b"P2", b"P3", b"P5", b"P6"): return decode_ppm(data)
    if data[:2] == b"BM": return decode_bmp(data)
    raise ValueError(f"占位模式暂不能解码 {p.suffix or '该格式'} 图片"
                     "（支持 PNG/PPM/BMP；JPEG 请先转 PNG，或接真端点出图）")

def blend_images(source: RasterImage, generated: RasterImage, denoise,
                 mask: RasterImage = None) -> RasterImage:
    """占位图生图预览：按 denoise 把生成占位图混入原图；有蒙版时只混
    蒙版亮处（局部重绘预览），暗处原样保留。明确非 AI 重绘。"""
    denoise = max(0.0, min(1.0, float(denoise)))
    gen = resize_nearest(generated, source.width, source.height)
    m = resize_nearest(mask, source.width, source.height) if mask else None
    out = bytearray(len(source.rgb))
    for i in range(source.width * source.height):
        w = denoise
        if m is not None:
            lum = (m.rgb[i * 3] + m.rgb[i * 3 + 1] + m.rgb[i * 3 + 2]) / 765.0
            w = denoise * lum
        for c in range(3):
            j = i * 3 + c
            out[j] = int(source.rgb[j] * (1 - w) + gen.rgb[j] * w)
    return RasterImage(source.width, source.height, bytes(out))

def img2img_workflow(image_path, prompt=None, denoise=0.6, mask_path="",
                     controlnet_model="", control_image="",
                     preprocessor="none", preset="均衡") -> Workflow:
    """一键图生图工作流（可带蒙版局部重绘 / ControlNet 控制图）。"""
    wf = default_workflow(prompt, preset)
    wf.name = "图生图" + ("+ControlNet" if controlnet_model else "")
    wf.add_node("image_input", 300, 540,
                {"path": str(image_path), "mask_path": str(mask_path or "")},
                "image-1")
    wf.connect("image-1", "image", "sampler-1", "image")
    wf.node("sampler-1").params["denoise"] = float(denoise)
    if controlnet_model:
        wf.add_node("image_input", 40, 700,
                    {"path": str(control_image or image_path)}, "control-image-1")
        wf.add_node("controlnet", 300, 700,
                    {"model": controlnet_model, "preprocessor": preprocessor},
                    "controlnet-1")
        wf.disconnect("sampler-1", "positive")
        wf.connect("style-1", "text", "controlnet-1", "text")
        wf.connect("control-image-1", "image", "controlnet-1", "image")
        wf.connect("controlnet-1", "text", "sampler-1", "positive")
    v = wf.validate()
    if not v.ok:
        raise ValueError("图生图工作流校验失败：" + "；".join(v.errors))
    return wf

def placeholder_image(prompt, seed, width, height) -> RasterImage:
    """确定性占位预览：同提示词+种子永远同图（渐变+圆+噪点），明确非 AI 生成。
    大尺寸按比例缩到最长边 1024 以免纯 Python 逐像素太慢，元数据会标注。"""
    scale = min(1.0, 1024 / max(width, height))
    w, h = max(8, int(width * scale)), max(8, int(height * scale))
    digest = hashlib.sha256(f"{seed}|{prompt}".encode("utf-8")).digest()
    rng = random.Random(int.from_bytes(digest[:8], "big"))
    c1 = tuple(60 + b % 160 for b in digest[8:11])
    c2 = tuple(60 + b % 160 for b in digest[11:14])
    circles = [(rng.random() * w, rng.random() * h, rng.uniform(0.06, 0.28) * max(w, h),
                tuple(80 + rng.randrange(160) for _ in range(3))) for _ in range(14)]
    out = bytearray(w * h * 3)
    for y in range(h):
        t = y / max(1, h - 1)
        base = [int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3)]
        active = [(cx, rad, col, rad * rad - (y - cy) ** 2)
                  for cx, cy, rad, col in circles if abs(y - cy) < rad]
        for x in range(w):
            r, g, b = base
            glow = int(30 * math.sin((x + y) / max(1, w) * math.pi))
            r, g, b = r + glow // 2, g + glow // 3, b + glow // 2
            for cx, rad, col, rem in active:
                if (x - cx) ** 2 < rem:
                    r, g, b = (r + col[0]) // 2, (g + col[1]) // 2, (b + col[2]) // 2
            i = (y * w + x) * 3
            out[i] = max(0, min(255, r)); out[i + 1] = max(0, min(255, g))
            out[i + 2] = max(0, min(255, b))
    return RasterImage(w, h, bytes(out))

# ---------------- 本地执行（占位管线） ----------------
def execute_placeholder(wf: Workflow, out_dir) -> dict:
    """按拓扑序真执行每个节点；采样器产出占位图，放大真缩放，保存真落盘
    并写同名 .json 元数据（提示词/种子/参数/placeholder=true）。"""
    v = wf.validate()
    if not v.ok:
        raise ValueError("工作流校验未通过：" + "；".join(v.errors))
    orig_wf = wf
    wf = wf.effective_workflow()  # 旁路直通、静音支不执行
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    order = wf.topological_order()
    values, saved, log = {}, [], []
    for n in orig_wf.nodes:
        if n.mode == "bypass": log.append(f"{n.id}: 已旁路，执行时直通跳过")
        if n.mode == "mute": log.append(f"{n.id}: 已静音，不执行")
    pos_prompt, neg_prompt = resolve_prompt(wf)
    for nid in order:
        n = wf.node(nid); p = n.params
        if n.type in ("prompt", "negative"):
            values[nid] = str(p.get("text", ""))
        elif n.type == "style":
            up = wf.upstream(nid, "text")
            values[nid] = values.get(up.id, "") + STYLE_PRESETS.get(p.get("style", "无"), "")
        elif n.type == "model":
            values[nid] = {"checkpoint": p.get("checkpoint", ""), "vae": p.get("vae", "")}
        elif n.type == "lora":
            up = wf.upstream(nid, "model")
            values[nid] = dict(values.get(up.id, {}), lora=p.get("name", ""),
                               lora_strength=p.get("strength"))
        elif n.type == "image_input":
            path = str(p.get("path", "")).strip()
            if not path:
                raise ValueError(f"{nid}: 未填输入图片路径")
            img = load_image_file(path)
            mask = (load_image_file(p["mask_path"])
                    if str(p.get("mask_path", "")).strip() else None)
            values[nid] = {"images": [img], "mask": mask, "path": path,
                           "mask_path": str(p.get("mask_path", "") or ""),
                           "seed": 0, "placeholder": False}
            log.append(f"{nid}: 已载入输入图片 {path}（{img.width}x{img.height}"
                       + ("，带蒙版）" if mask else "）"))
        elif n.type == "controlnet":
            up = wf.upstream(nid, "text")
            values[nid] = values.get(up.id, "")
            log.append(f"{nid}: ControlNet {p.get('model') or '（未填模型）'} "
                       f"强度 {p.get('strength')} 预处理 {p.get('preprocessor')}"
                       "（占位模式不真控制，真出图由端点执行）")
        elif n.type == "latent":
            values[nid] = {"width": int(p["width"]), "height": int(p["height"]),
                           "batch": int(p["batch"])}
        elif n.type == "sampler":
            lat_node = wf.upstream(nid, "latent")
            lat = values[lat_node.id] if lat_node else None
            seed = int(p["seed"])
            if seed == -1: seed = random.randrange(0, 2 ** 31)
            img_node = wf.upstream(nid, "image")
            if img_node is not None:  # 图生图占位预览：原图与占位图按 denoise 混合
                src = values[img_node.id]
                base = src["images"][0]
                if lat:  # 接了尺寸节点则先把原图缩放到目标尺寸
                    base = resize_nearest(base, lat["width"], lat["height"])
                batch = lat["batch"] if lat else 1
                imgs = [blend_images(
                            base,
                            placeholder_image(pos_prompt, seed + i,
                                              base.width, base.height),
                            float(p["denoise"]), src.get("mask"))
                        for i in range(batch)]
                values[nid] = {"images": imgs, "seed": seed, "placeholder": True,
                               "img2img": True, "denoise": float(p["denoise"]),
                               "init_image": src.get("path", ""),
                               "mask_image": src.get("mask_path", "")}
                log.append(f"{nid}: 图生图占位预览 {len(imgs)} 张（denoise "
                           f"{p['denoise']}，原图混合预览，非 AI 重绘）")
            else:
                imgs = [placeholder_image(pos_prompt, seed + i,
                                          lat["width"], lat["height"])
                        for i in range(lat["batch"])]
                values[nid] = {"images": imgs, "seed": seed, "placeholder": True}
                log.append(f"{nid}: 占位采样 {len(imgs)} 张（种子 {seed}，非 AI 生成）")
        elif n.type == "upscale":
            src = values[wf.upstream(nid, "image").id]
            scale = float(p["scale"])
            values[nid] = dict(src, images=[
                resize_nearest(im, round(im.width * scale), round(im.height * scale))
                for im in src["images"]])
            log.append(f"{nid}: 放大 x{scale}")
        elif n.type == "save":
            src = values[wf.upstream(nid, "image").id]
            fmt = p.get("format", "png"); stamp = time.strftime("%Y%m%d-%H%M%S")
            for i, im in enumerate(src["images"]):
                name = (f"{p.get('prefix', 'puppy-draw')}_{stamp}_{src['seed']}_{i}"
                        f"_{uuid.uuid4().hex[:6]}.{fmt}")
                path = out_dir / name
                path.write_bytes(ENCODERS[fmt](im))
                meta = {"placeholder": True,
                        "note": "占位预览图，非 AI 生成；接本地 ComfyUI/SD WebUI 后才是真出图",
                        "prompt": pos_prompt, "negative_prompt": neg_prompt,
                        "seed": src["seed"] + i, "width": im.width, "height": im.height,
                        "img2img": bool(src.get("img2img")),
                        "denoise": src.get("denoise"),
                        "init_image": src.get("init_image", ""),
                        "mask_image": src.get("mask_image", ""),
                        "controlnet": [{"model": c.params.get("model", ""),
                                         "strength": c.params.get("strength"),
                                         "preprocessor": c.params.get("preprocessor")}
                                        for c in wf.find("controlnet")],
                        "workflow": orig_wf.to_dict(), "created": time.time()}
                path.with_suffix(".json").write_text(
                    json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                saved.append(str(path))
            values[nid] = saved
            log.append(f"{nid}: 已保存 {len(src['images'])} 张到 {out_dir}")
        else:
            values[nid] = None
    return {"order": order, "saved": saved, "log": log,
            "warnings": v.warnings, "placeholder": True,
            "prompt": pos_prompt, "negative_prompt": neg_prompt}

def gallery(out_dir):
    """学 InvokeAI 画廊：扫输出目录的元数据 sidecar，返回可复现的条目。"""
    out_dir = Path(out_dir); items = []
    if not out_dir.is_dir(): return items
    for meta_path in sorted(out_dir.glob("*.json")):
        try: meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (ValueError, OSError): continue
        if not isinstance(meta, dict) or "prompt" not in meta: continue
        img = next((meta_path.with_suffix(ext) for ext in (".png", ".ppm", ".bmp", ".jpg")
                    if meta_path.with_suffix(ext).exists()), None)
        items.append({"image": str(img) if img else None, "meta": str(meta_path),
                      "prompt": meta.get("prompt", ""), "seed": meta.get("seed"),
                      "placeholder": bool(meta.get("placeholder")),
                      "width": meta.get("width"), "height": meta.get("height"),
                      "created": meta.get("created", 0)})
    return sorted(items, key=lambda x: x["created"], reverse=True)

# ---------------- 转 ComfyUI API / SD WebUI 载荷 ----------------
def _sampler_parts(wf):
    samplers = wf.find("sampler")
    if not samplers: raise ValueError("工作流没有采样器节点")
    s = samplers[0]
    model_node = wf.upstream(s.id, "model")
    loras = []
    while model_node is not None and model_node.type == "lora":
        loras.append(model_node); model_node = wf.upstream(model_node.id, "model")
    latent_node = wf.upstream(s.id, "latent")
    image_node = wf.upstream(s.id, "image")
    # 正向链上的 ControlNet（可串联多个，顺序与连线一致）
    controlnets, cur = [], wf.upstream(s.id, "positive")
    while cur is not None and cur.type == "controlnet":
        controlnets.append(cur); cur = wf.upstream(cur.id, "text")
    pos, neg = resolve_prompt(wf)
    return (s, model_node, list(reversed(loras)), latent_node, pos, neg,
            image_node, list(reversed(controlnets)))

def to_comfy_api(wf: Workflow) -> dict:
    """转 ComfyUI API 格式（POST /prompt 的 prompt 字段）：CheckpointLoaderSimple
    → CLIPTextEncode×2 / EmptyLatentImage → KSampler → VAEDecode → SaveImage，
    LoRA 串 LoraLoader，放大串 ImageScaleBy。节点 id 用数字字符串。"""
    v = wf.validate()
    if not v.ok: raise ValueError("工作流校验未通过：" + "；".join(v.errors))
    wf = wf.effective_workflow()
    (s, model_node, loras, latent_node, pos, neg,
     image_node, controlnets) = _sampler_parts(wf)
    ckpt = str(model_node.params.get("checkpoint", "")).strip() if model_node else ""
    if not ckpt:
        raise ValueError("模型节点未填 checkpoint 文件名（如 sd_xl_base_1.0.safetensors），"
                         "请填你本地 ComfyUI models/checkpoints 里真实存在的文件")
    api, nid = {}, 0
    def add(class_type, inputs):
        nonlocal nid; nid += 1
        api[str(nid)] = {"class_type": class_type, "inputs": inputs}
        return str(nid)
    ck = add("CheckpointLoaderSimple", {"ckpt_name": ckpt})
    model_ref, clip_ref, vae_ref = [ck, 0], [ck, 1], [ck, 2]
    for lora in loras:
        if not str(lora.params.get("name", "")).strip():
            raise ValueError(f"{lora.id}: LoRA 节点未填文件名")
        lid = add("LoraLoader", {"model": model_ref, "clip": clip_ref,
                                 "lora_name": lora.params["name"],
                                 "strength_model": float(lora.params["strength"]),
                                 "strength_clip": float(lora.params["strength"])})
        model_ref, clip_ref = [lid, 0], [lid, 1]
    pos_id = add("CLIPTextEncode", {"clip": clip_ref, "text": pos})
    neg_id = add("CLIPTextEncode", {"clip": clip_ref, "text": neg})
    pos_ref, neg_ref = [pos_id, 0], [neg_id, 0]
    for cn in controlnets:  # 学 ComfyUI: ControlNetLoader + ApplyControlNetAdvanced
        cn_model = str(cn.params.get("model", "")).strip()
        if not cn_model:
            raise ValueError(f"{cn.id}: ControlNet 节点未填模型文件名"
                             "（须为 ComfyUI models/controlnet 里真实文件）")
        cn_img = wf.upstream(cn.id, "image")
        cn_path = str(cn_img.params.get("path", "")).strip() if cn_img else ""
        if not cn_path:
            raise ValueError(f"{cn.id}: ControlNet 控制图未填路径")
        loader = add("ControlNetLoader", {"control_net_name": cn_model})
        load = add("LoadImage", {"image": Path(cn_path).name})
        applied = add("ControlNetApplyAdvanced", {
            "positive": pos_ref, "negative": neg_ref,
            "control_net": [loader, 0], "image": [load, 0],
            "strength": float(cn.params["strength"]),
            "start_percent": float(cn.params["start_percent"]),
            "end_percent": float(cn.params["end_percent"])})
        pos_ref, neg_ref = [applied, 0], [applied, 1]
    if image_node is not None:  # 图生图: LoadImage -> VAEEncode(/ForInpaint)
        img_path = str(image_node.params.get("path", "")).strip()
        if not img_path:
            raise ValueError(f"{image_node.id}: 图生图输入图片未填路径"
                             "（文件须放在 ComfyUI input 目录，节点只写文件名）")
        load = add("LoadImage", {"image": Path(img_path).name})
        if str(image_node.params.get("mask_path", "")).strip():
            # 蒙版随 LoadImage 的 MASK 输出（把蒙版画进图片 alpha 通道时），
            # 单独蒙版文件走 LoadImageMask
            mask_load = add("LoadImageMask", {
                "image": Path(image_node.params["mask_path"]).name,
                "channel": "red"})
            lat_id = add("VAEEncodeForInpaint", {
                "pixels": [load, 0], "vae": vae_ref, "mask": [mask_load, 0],
                "grow_mask_by": 6})
        else:
            lat_id = add("VAEEncode", {"pixels": [load, 0], "vae": vae_ref})
    else:
        lat = latent_node.params
        lat_id = add("EmptyLatentImage", {"width": int(lat["width"]),
                                          "height": int(lat["height"]),
                                          "batch_size": int(lat["batch"])})
    sp = s.params
    seed = int(sp["seed"])
    if seed == -1: seed = random.randrange(0, 2 ** 31)
    ks = add("KSampler", {"model": model_ref, "positive": pos_ref,
                          "negative": neg_ref, "latent_image": [lat_id, 0],
                          "seed": seed, "steps": int(sp["steps"]),
                          "cfg": float(sp["cfg"]), "sampler_name": sp["sampler"],
                          "scheduler": sp["scheduler"],
                          "denoise": float(sp["denoise"])})
    dec = add("VAEDecode", {"samples": [ks, 0], "vae": vae_ref})
    img_ref = [dec, 0]
    _chain, _cur = [], s.id  # 只串采样器下游链上的放大节点，游离节点不算
    while True:
        _nxt = next((wf.node(e.to_node) for e in wf.edges
                     if e.from_node == _cur and e.to_port == "image"), None)
        if _nxt is None or _nxt.type != "upscale":
            break
        _chain.append(_nxt); _cur = _nxt.id
    for up in _chain:
        if float(up.params["scale"]) != 1.0:
            uid = add("ImageScaleBy", {"image": img_ref,
                                       "upscale_method": up.params.get("method", "nearest-exact"),
                                       "scale_by": float(up.params["scale"])})
            img_ref = [uid, 0]
    prefix = "puppy-draw"
    saves = wf.find("save")
    if saves: prefix = str(saves[0].params.get("prefix", prefix))
    add("SaveImage", {"images": img_ref, "filename_prefix": prefix})
    return api

# A1111 采样器名映射（ComfyUI 名 → SD WebUI 名）
_SD_SAMPLER = {"euler": "Euler", "euler_ancestral": "Euler a", "heun": "Heun",
               "dpmpp_2m": "DPM++ 2M", "dpmpp_sde": "DPM++ SDE",
               "ddim": "DDIM", "uni_pc": "UniPC", "lcm": "LCM"}

def to_sdwebui_payload(wf: Workflow) -> dict:
    """转 SD WebUI POST /sdapi/v1/txt2img 载荷。"""
    v = wf.validate()
    if not v.ok: raise ValueError("工作流校验未通过：" + "；".join(v.errors))
    wf = wf.effective_workflow()
    (s, model_node, loras, latent_node, pos, neg,
     image_node, controlnets) = _sampler_parts(wf)
    prompt = pos
    for lora in loras:  # A1111 用 <lora:name:strength> 语法
        name = str(lora.params.get("name", "")).strip()
        if name:
            stem = Path(name).stem
            prompt += f" <lora:{stem}:{float(lora.params['strength']):g}>"
    sp = s.params
    lat = latent_node.params if latent_node else {"width": 768, "height": 768,
                                                  "batch": 1}
    sampler = _SD_SAMPLER.get(sp["sampler"], "Euler")
    if sp["scheduler"] == "karras" and "Karras" not in sampler:
        sampler += " Karras"
    payload = {"prompt": prompt, "negative_prompt": neg,
               "steps": int(sp["steps"]), "cfg_scale": float(sp["cfg"]),
               "width": int(lat["width"]), "height": int(lat["height"]),
               "seed": int(sp["seed"]), "sampler_name": sampler,
               "batch_size": int(lat["batch"]), "n_iter": 1,
               "override_settings": {}}
    ckpt = str(model_node.params.get("checkpoint", "")).strip() if model_node else ""
    if ckpt:
        payload["override_settings"]["sd_model_checkpoint"] = ckpt
    if image_node is not None:  # 图生图: init_images + denoising_strength(+mask)
        img_path = str(image_node.params.get("path", "")).strip()
        if not img_path or not Path(img_path).expanduser().is_file():
            raise ValueError(f"{image_node.id}: 图生图输入图片不存在：{img_path}")
        payload["init_images"] = [base64.b64encode(
            Path(img_path).expanduser().read_bytes()).decode("ascii")]
        payload["denoising_strength"] = float(sp["denoise"])
        payload["resize_mode"] = 0
        mask_path = str(image_node.params.get("mask_path", "")).strip()
        if mask_path:
            if not Path(mask_path).expanduser().is_file():
                raise ValueError(f"{image_node.id}: 蒙版图片不存在：{mask_path}")
            payload["mask"] = base64.b64encode(
                Path(mask_path).expanduser().read_bytes()).decode("ascii")
            payload["inpainting_mask_invert"] = 0
            payload["inpaint_full_res"] = True
    if controlnets:  # SD WebUI ControlNet 扩展 alwayson_scripts 形状
        args = []
        for cn in controlnets:
            cn_img = wf.upstream(cn.id, "image")
            cn_path = str(cn_img.params.get("path", "")).strip() if cn_img else ""
            if not str(cn.params.get("model", "")).strip():
                raise ValueError(f"{cn.id}: ControlNet 节点未填模型名")
            if not cn_path or not Path(cn_path).expanduser().is_file():
                raise ValueError(f"{cn.id}: ControlNet 控制图不存在：{cn_path}")
            args.append({
                "enabled": True,
                "module": cn.params.get("preprocessor", "none"),
                "model": cn.params["model"],
                "weight": float(cn.params["strength"]),
                "image": base64.b64encode(
                    Path(cn_path).expanduser().read_bytes()).decode("ascii"),
                "guidance_start": float(cn.params["start_percent"]),
                "guidance_end": float(cn.params["end_percent"]),
                "control_mode": "Balanced", "resize_mode": "Crop and Resize"})
        payload["alwayson_scripts"] = {"controlnet": {"args": args}}
    return payload

def is_img2img(wf: Workflow) -> bool:
    if any(n.mode != "normal" for n in wf.nodes):
        wf = wf.effective_workflow()
    samplers = wf.find("sampler")
    return bool(samplers and wf.upstream(samplers[0].id, "image") is not None)

# ---------------- 端点配置与真实 HTTP ----------------
@dataclass
class EndpointConfig:
    kind: str = "comfy"            # comfy | sdwebui
    base_url: str = "http://127.0.0.1:8188"
    def __post_init__(self):
        if self.kind not in ("comfy", "sdwebui"):
            raise ValueError("端点类型只支持 comfy / sdwebui")
        u = urllib.parse.urlparse(self.base_url)
        if u.scheme not in ("http", "https") or not u.netloc:
            raise ValueError(f"端点地址不合法：{self.base_url}（须 http(s)://主机:端口）")
        self.base_url = self.base_url.rstrip("/")
    @classmethod
    def default(cls, kind):
        return cls(kind, "http://127.0.0.1:8188" if kind == "comfy"
                   else "http://127.0.0.1:7860")
    def save(self, path=None):
        path = Path(path) if path else home() / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return path
    @classmethod
    def load(cls, path=None):
        path = Path(path) if path else home() / "config.json"
        if not path.exists(): return cls()
        return cls(**json.loads(path.read_text(encoding="utf-8")))

def _http_json(method, url, payload=None, timeout=10, opener=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    open_fn = opener or urllib.request.urlopen
    with open_fn(req, timeout=timeout) as resp:
        body = resp.read()
        status = getattr(resp, "status", 200)
    return status, json.loads(body.decode("utf-8")) if body else {}

def health_check(cfg: EndpointConfig, timeout=5, opener=None) -> dict:
    """真实健康检查：ComfyUI GET /queue；SD WebUI GET /sdapi/v1/sd-models。
    连不上如实返回 ok=False + 原因 + 怎么启动，绝不假装在线。"""
    path = "/queue" if cfg.kind == "comfy" else "/sdapi/v1/sd-models"
    try:
        status, data = _http_json("GET", cfg.base_url + path, timeout=timeout, opener=opener)
        detail = ""
        if cfg.kind == "comfy" and isinstance(data, dict):
            detail = (f"队列运行中 {len(data.get('queue_running', []))}，"
                      f"等待 {len(data.get('queue_pending', []))}")
        elif cfg.kind == "sdwebui" and isinstance(data, list):
            detail = f"可用模型 {len(data)} 个"
        return {"ok": status == 200, "kind": cfg.kind, "url": cfg.base_url,
                "status": status, "detail": detail}
    except Exception as e:  # URLError/超时/JSON 等都如实报
        hint = ("请先启动本地 ComfyUI（默认 http://127.0.0.1:8188）"
                if cfg.kind == "comfy" else
                "请先以 --api 启动本地 SD WebUI（默认 http://127.0.0.1:7860）")
        return {"ok": False, "kind": cfg.kind, "url": cfg.base_url,
                "status": None, "detail": f"连不上：{e}。{hint}；没有端点时可用占位模式验证管线。"}

def submit_comfy(wf, cfg, timeout=30, opener=None):
    """POST /prompt 提交队列，返回 prompt_id。"""
    api = to_comfy_api(wf)
    status, data = _http_json("POST", cfg.base_url + "/prompt",
                              {"prompt": api, "client_id": str(uuid.uuid4())},
                              timeout=timeout, opener=opener)
    if status != 200 or "prompt_id" not in data:
        raise RuntimeError(f"ComfyUI 拒绝了工作流（HTTP {status}）：{data}")
    return data["prompt_id"]

def fetch_comfy_images(cfg, prompt_id, out_dir, timeout=10, opener=None):
    """GET /history/<id> 取输出清单，再 GET /view 下载图片落盘。"""
    status, data = _http_json("GET", f"{cfg.base_url}/history/{prompt_id}",
                              timeout=timeout, opener=opener)
    entry = data.get(prompt_id, {}) if isinstance(data, dict) else {}
    if not entry:
        return {"done": False, "saved": []}
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    saved, open_fn = [], opener or urllib.request.urlopen
    for node_out in entry.get("outputs", {}).values():
        for img in node_out.get("images", []):
            qs = urllib.parse.urlencode({"filename": img["filename"],
                                         "subfolder": img.get("subfolder", ""),
                                         "type": img.get("type", "output")})
            req = urllib.request.Request(f"{cfg.base_url}/view?{qs}")
            with open_fn(req, timeout=timeout) as resp:
                blob = resp.read()
            path = out_dir / Path(img["filename"]).name
            path.write_bytes(blob); saved.append(str(path))
    return {"done": True, "saved": saved}

def submit_sdwebui(wf, cfg, out_dir, timeout=300, opener=None):
    """POST /sdapi/v1/txt2img（图生图自动切 /img2img），base64 落盘+sidecar。"""
    payload = to_sdwebui_payload(wf)
    endpoint = "/sdapi/v1/img2img" if is_img2img(wf) else "/sdapi/v1/txt2img"
    status, data = _http_json("POST", cfg.base_url + endpoint,
                              payload, timeout=timeout, opener=opener)
    if status != 200 or not data.get("images"):
        raise RuntimeError(f"SD WebUI 出图失败（HTTP {status}）：{str(data)[:300]}")
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    pos, neg = resolve_prompt(wf); saved = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for i, b64 in enumerate(data["images"]):
        raw = base64.b64decode(b64.split(",", 1)[-1])
        path = out_dir / (f"puppy-draw_{stamp}_{payload['seed']}_{i}"
                          f"_{uuid.uuid4().hex[:6]}.png")
        path.write_bytes(raw)
        path.with_suffix(".json").write_text(json.dumps(
            {"placeholder": False, "source": "sdwebui", "prompt": pos,
             "negative_prompt": neg, "seed": payload["seed"],
             "width": payload["width"], "height": payload["height"],
             "workflow": wf.to_dict(), "created": time.time()},
            ensure_ascii=False, indent=2), encoding="utf-8")
        saved.append(str(path))
    return {"saved": saved, "info": data.get("info", "")}
