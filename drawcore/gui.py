"""tkinter GUI：节点画布（拖拽/连线基础版）+ 参数面板 + 预设/校验/占位出图/
端点健康检查。中文界面，清爽配色，无广告无弹窗骚扰（仅操作结果提示）。"""
import json, tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox
from .core import (NODE_TYPES, PARAM_PRESETS, VERSION, EndpointConfig, Workflow,
                   apply_preset, default_workflow, execute_placeholder,
                   health_check, resolve_prompt)
from .features import (BatchQueue, HistoryStore, PROMPT_LIBRARY, SIZE_PRESETS,
                       WORKFLOW_TEMPLATES, apply_size_preset, apply_words,
                       expand_prompt, load_template, run_grid, parse_axis)

NODE_W, NODE_H = 168, 64
BG = "#f4f6fb"

class DrawApp:
    def __init__(self, root, workflow=None):
        self.root = root
        self.wf = workflow or default_workflow()
        self.selected = None
        self.connect_from = None
        self._drag = None
        root.title(f"小狗绘图 puppy-draw v{VERSION}")
        root.geometry("1280x720")
        root.configure(bg=BG)

        top = ttk.Frame(root); top.pack(fill="x", padx=8, pady=6)
        ttk.Label(top, text="预设").pack(side="left")
        self.preset = tk.StringVar(value="均衡")
        ttk.Combobox(top, textvariable=self.preset, values=list(PARAM_PRESETS),
                     width=10, state="readonly").pack(side="left", padx=4)
        ttk.Button(top, text="套用预设", command=self.apply_preset).pack(side="left", padx=2)
        self.new_type = tk.StringVar(value="lora")
        ttk.Combobox(top, textvariable=self.new_type, values=list(NODE_TYPES),
                     width=11, state="readonly").pack(side="left", padx=(12, 4))
        ttk.Button(top, text="添加节点", command=self.add_node).pack(side="left", padx=2)
        ttk.Button(top, text="连线模式", command=self.arm_connect).pack(side="left", padx=2)
        ttk.Button(top, text="删除节点", command=self.delete_node).pack(side="left", padx=2)
        ttk.Button(top, text="节点状态(旁路/静音)", command=self.cycle_mode).pack(side="left", padx=2)
        ttk.Button(top, text="校验", command=self.validate).pack(side="left", padx=2)
        ttk.Button(top, text="导入JSON", command=self.import_json).pack(side="left", padx=2)
        ttk.Button(top, text="导出JSON", command=self.export_json).pack(side="left", padx=2)
        ttk.Button(top, text="占位出图", command=self.run_placeholder).pack(side="left", padx=2)
        ttk.Button(top, text="端点检查", command=self.check_endpoint).pack(side="left", padx=2)

        body = ttk.Frame(root); body.pack(fill="both", expand=True, padx=8)
        self.canvas = tk.Canvas(body, bg=BG, highlightthickness=1,
                                highlightbackground="#d5dbe8")
        self.canvas.pack(side="left", fill="both", expand=True)
        side = ttk.Frame(body, width=300); side.pack(side="right", fill="y", padx=(8, 0))
        ttk.Label(side, text="节点参数（选中节点后编辑）").pack(anchor="w", pady=4)
        self.param_frame = ttk.Frame(side); self.param_frame.pack(fill="x")
        self.param_vars = {}
        ttk.Button(side, text="保存参数", command=self.save_params).pack(pady=6, anchor="w")
        ttk.Label(side, text="端点（真出图需本地 ComfyUI/SD WebUI）").pack(anchor="w", pady=(10, 2))
        self.ep_kind = tk.StringVar(value="comfy")
        ttk.Combobox(side, textvariable=self.ep_kind, values=["comfy", "sdwebui"],
                     state="readonly", width=12).pack(anchor="w")
        self.ep_url = tk.StringVar(value="http://127.0.0.1:8188")
        ttk.Entry(side, textvariable=self.ep_url, width=32).pack(anchor="w", pady=2)
        # ---- v1.1 分组：模板/尺寸、词库、队列/历史（与参数区同色系） ----
        grp = ttk.LabelFrame(side, text="模板与尺寸"); grp.pack(fill="x", pady=(10, 4))
        self.template_name = tk.StringVar(value="文生图基础")
        ttk.Combobox(grp, textvariable=self.template_name,
                     values=list(WORKFLOW_TEMPLATES), state="readonly",
                     width=16).pack(side="left", padx=4, pady=4)
        ttk.Button(grp, text="载入模板", command=self.load_template_ui).pack(side="left", padx=2)
        grp2 = ttk.LabelFrame(side, text="尺寸预设"); grp2.pack(fill="x", pady=4)
        self.size_name = tk.StringVar(value="头像方形 1:1")
        ttk.Combobox(grp2, textvariable=self.size_name, values=list(SIZE_PRESETS),
                     state="readonly", width=16).pack(side="left", padx=4, pady=4)
        ttk.Button(grp2, text="应用尺寸", command=self.apply_size_ui).pack(side="left", padx=2)
        grp3 = ttk.LabelFrame(side, text="提示词词库（自写）"); grp3.pack(fill="x", pady=4)
        self.word_pick = tk.StringVar(value=PROMPT_LIBRARY["光线"][0])
        all_words = [w for words in PROMPT_LIBRARY.values() for w in words]
        ttk.Combobox(grp3, textvariable=self.word_pick, values=all_words,
                     width=24).pack(side="left", padx=4, pady=4)
        ttk.Button(grp3, text="拼入提示词", command=self.apply_word_ui).pack(side="left", padx=2)
        grp5 = ttk.LabelFrame(side, text="动态提示词与参数网格"); grp5.pack(fill="x", pady=4)
        ttk.Button(grp5, text="展开提示词入队", command=self.expand_queue_ui).pack(
            side="left", padx=4, pady=4)
        ttk.Button(grp5, text="步数×CFG网格", command=self.grid_ui).pack(side="left", padx=2)
        grp4 = ttk.LabelFrame(side, text="批量队列与历史"); grp4.pack(fill="x", pady=4)
        ttk.Button(grp4, text="当前提示词入队", command=self.queue_add_ui).pack(
            side="left", padx=4, pady=4)
        ttk.Button(grp4, text="跑队列(占位)", command=self.queue_run_ui).pack(side="left", padx=2)
        ttk.Button(grp4, text="回溯最近历史", command=self.history_restore_ui).pack(
            side="left", padx=2)
        self.preview_label = ttk.Label(side, text="出图预览将显示在这里")
        self.preview_label.pack(anchor="w", pady=10)
        self._preview_img = None

        self.status = tk.StringVar(value="就绪：拖动节点排布，选中改参数；「连线模式」后点源节点再点目标节点。")
        ttk.Label(root, textvariable=self.status, wraplength=1240).pack(
            fill="x", padx=8, pady=6)

        self.canvas.bind("<Button-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.redraw()

    # ---------- 绘制 ----------
    def redraw(self):
        c = self.canvas; c.delete("all")
        pos = {n.id: (n.x, n.y) for n in self.wf.nodes}
        for e in self.wf.edges:
            if e.from_node not in pos or e.to_node not in pos: continue
            x1, y1 = pos[e.from_node]; x2, y2 = pos[e.to_node]
            c.create_line(x1 + NODE_W, y1 + NODE_H // 2, x2, y2 + NODE_H // 2,
                          fill="#8a97ad", width=2, arrow="last", smooth=True)
        for n in self.wf.nodes:
            spec = NODE_TYPES[n.type]
            outline = "#e74c3c" if n.id == self.selected else "#c3cbdb"
            width = 3 if n.id == self.selected else 1
            fill = "#e8e8e8" if n.mode != "normal" else "white"
            c.create_rectangle(n.x, n.y, n.x + NODE_W, n.y + NODE_H,
                               fill=fill, outline=outline, width=width,
                               dash=(4, 3) if n.mode != "normal" else None,
                               tags=(f"node:{n.id}",))
            c.create_rectangle(n.x, n.y, n.x + NODE_W, n.y + 24,
                               fill="#9aa3b2" if n.mode != "normal" else spec["color"],
                               outline="", tags=(f"node:{n.id}",))
            c.create_text(n.x + 8, n.y + 12, anchor="w", fill="white",
                          font=("", 10, "bold"),
                          text=f"{spec['label']} · {n.id}"
                               + {"bypass": "（旁路）", "mute": "（静音）"}.get(n.mode, ""),
                          tags=(f"node:{n.id}",))
            summary = self._summary(n)
            c.create_text(n.x + 8, n.y + 42, anchor="w", fill="#44506a",
                          font=("", 9), text=summary[:26], tags=(f"node:{n.id}",))
            if spec["inputs"]:
                c.create_oval(n.x - 5, n.y + NODE_H // 2 - 5, n.x + 5,
                              n.y + NODE_H // 2 + 5, fill="#f39c12", outline="white")
            if spec["outputs"]:
                c.create_oval(n.x + NODE_W - 5, n.y + NODE_H // 2 - 5,
                              n.x + NODE_W + 5, n.y + NODE_H // 2 + 5,
                              fill="#27ae60", outline="white")

    @staticmethod
    def _summary(n):
        p = n.params
        if n.type in ("prompt", "negative"): return str(p.get("text", ""))
        if n.type == "model": return str(p.get("checkpoint") or "未填 checkpoint")
        if n.type == "latent": return f"{p.get('width')}×{p.get('height')} ×{p.get('batch')}"
        if n.type == "sampler": return f"{p.get('sampler')} 步{p.get('steps')} CFG{p.get('cfg')}"
        if n.type == "style": return f"风格：{p.get('style')}"
        if n.type == "lora": return f"{p.get('name') or '未填'} @{p.get('strength')}"
        if n.type == "upscale": return f"放大 ×{p.get('scale')}"
        if n.type == "save": return f"{p.get('prefix')}.{p.get('format')}"
        if n.type == "image_input": return str(p.get("path") or "未填输入图片")
        if n.type == "controlnet":
            return f"{p.get('model') or '未填模型'} @{p.get('strength')} {p.get('preprocessor')}"
        return ""

    def _node_at(self, x, y):
        for n in reversed(self.wf.nodes):
            if n.x <= x <= n.x + NODE_W and n.y <= y <= n.y + NODE_H:
                return n
        return None

    # ---------- 交互 ----------
    def on_press(self, event):
        node = self._node_at(event.x, event.y)
        if self.connect_from is not None:
            if node is not None and node.id != self.connect_from:
                try:
                    e = self.wf.auto_connect(self.connect_from, node.id)
                    self.status.set(f"已连线：{e.from_node}.{e.from_port} → {e.to_node}.{e.to_port}")
                except ValueError as ex:
                    self.status.set(f"连线失败：{ex}")
            self.connect_from = None
            self.redraw(); return
        self.selected = node.id if node else None
        self._drag = (node, event.x - node.x, event.y - node.y) if node else None
        self._build_params(); self.redraw()

    def on_drag(self, event):
        if not self._drag: return
        node, dx, dy = self._drag
        node.x, node.y = max(0, event.x - dx), max(0, event.y - dy)
        self.redraw()

    def on_release(self, _event):
        self._drag = None

    def _build_params(self):
        for w in self.param_frame.winfo_children(): w.destroy()
        self.param_vars = {}
        if not self.selected: return
        node = self.wf.node(self.selected)
        ttk.Label(self.param_frame,
                  text=f"{NODE_TYPES[node.type]['label']}（{node.id}）").pack(anchor="w")
        for key, value in node.params.items():
            row = ttk.Frame(self.param_frame); row.pack(fill="x", pady=2)
            ttk.Label(row, text=key, width=12).pack(side="left")
            var = tk.StringVar(value=str(value)); self.param_vars[key] = var
            ttk.Entry(row, textvariable=var, width=30).pack(side="left", fill="x", expand=True)

    def save_params(self):
        if not self.selected:
            self.status.set("先选中一个节点再保存参数。"); return
        node = self.wf.node(self.selected)
        for key, var in self.param_vars.items():
            raw = var.get().strip()
            old = node.params.get(key)
            try:
                if isinstance(old, bool): node.params[key] = raw.lower() in ("1", "true", "是")
                elif isinstance(old, int): node.params[key] = int(float(raw))
                elif isinstance(old, float): node.params[key] = float(raw)
                else: node.params[key] = raw
            except ValueError:
                self.status.set(f"参数 {key} 不是数字：{raw}"); return
        v = self.wf.validate()
        self.status.set("参数已保存。" + ("校验通过。" if v.ok
                                         else "校验问题：" + "；".join(v.errors)))
        self.redraw()

    def add_node(self):
        n = self.wf.add_node(self.new_type.get(), 60 + 30 * (len(self.wf.nodes) % 6),
                             60 + 40 * (len(self.wf.nodes) % 8))
        self.selected = n.id; self._build_params(); self.redraw()
        self.status.set(f"已添加 {NODE_TYPES[n.type]['label']}（{n.id}），用连线模式接上它。")

    def delete_node(self):
        if not self.selected:
            self.status.set("先选中要删除的节点。"); return
        nid, self.selected = self.selected, None
        self.wf.remove_node(nid); self._build_params(); self.redraw()
        self.status.set(f"已删除 {nid} 及其连线。")

    def arm_connect(self):
        if not self.selected:
            self.status.set("连线模式：先选中源节点，再点「连线模式」，然后点目标节点。"); return
        self.connect_from = self.selected
        self.status.set(f"连线模式：源={self.selected}，现在点击目标节点自动连同类型端口。")

    def apply_preset(self):
        apply_preset(self.wf, self.preset.get()); self._build_params(); self.redraw()
        self.status.set(f"已套用预设「{self.preset.get()}」（尺寸/步数/CFG/采样器/风格）。")

    def validate(self):
        v = self.wf.validate()
        msg = "校验通过，执行顺序：" + " → ".join(self.wf.topological_order()) if v.ok \
            else "校验未通过：" + "；".join(v.errors)
        if v.warnings: msg += " 提醒：" + "；".join(v.warnings)
        self.status.set(msg)

    def import_json(self):
        path = filedialog.askopenfilename(filetypes=[("工作流 JSON", "*.json")])
        if not path: return
        try:
            self.wf = Workflow.load_json(path); self.selected = None
            self._build_params(); self.redraw()
            self.status.set(f"已导入 {path}（{len(self.wf.nodes)} 节点）")
        except Exception as e:
            messagebox.showerror("导入失败", str(e))

    def export_json(self):
        path = filedialog.asksaveasfilename(defaultextension=".json",
                                            filetypes=[("工作流 JSON", "*.json")])
        if path:
            self.wf.save_json(path); self.status.set(f"已导出 {path}")

    def run_placeholder(self):
        try:
            result = execute_placeholder(self.wf, Path("outputs"))
        except ValueError as e:
            self.status.set(f"出图失败：{e}"); return
        saved = result["saved"]
        try:
            HistoryStore().record(self.wf, saved, placeholder=True)
        except OSError:
            pass
        self.status.set("占位出图完成（已记入历史，可回溯）（非 AI 生成，接端点才是真图）："
                        + ("、".join(saved) or "无保存节点"))
        if saved and saved[0].endswith(".png"):
            try:
                img = tk.PhotoImage(file=saved[0])
                factor = max(1, img.width() // 260)
                self._preview_img = img.subsample(factor, factor)
                self.preview_label.configure(image=self._preview_img, text="")
            except tk.TclError:
                pass

    # ---------- v1.1：模板/尺寸/词库/队列/历史 ----------
    def load_template_ui(self):
        try:
            self.wf = load_template(self.template_name.get())
        except ValueError as e:
            self.status.set(str(e)); return
        self.selected = None; self._build_params(); self.redraw()
        self.status.set(f"已载入模板「{self.template_name.get()}」"
                        f"（{len(self.wf.nodes)} 节点，校验通过），可继续改节点。")

    def apply_size_ui(self):
        apply_size_preset(self.wf, self.size_name.get())
        w, h = SIZE_PRESETS[self.size_name.get()]
        self._build_params(); self.redraw()
        self.status.set(f"已应用尺寸「{self.size_name.get()}」{w}x{h}。")

    def apply_word_ui(self):
        try:
            apply_words(self.wf, [self.word_pick.get()])
        except ValueError as e:
            self.status.set(str(e)); return
        self._build_params(); self.redraw()
        self.status.set("已拼入提示词：" + resolve_prompt(self.wf)[0][:90])

    def queue_add_ui(self):
        pos, _ = resolve_prompt(self.wf)
        # 去掉风格后缀只排原始提示词节点文本
        prompts = [n.params.get("text", "") for n in self.wf.find("prompt")]
        try:
            jobs = BatchQueue().add_many(self.wf, prompts or [pos])
        except ValueError as e:
            self.status.set(str(e)); return
        self.status.set(f"已入队 {len(jobs)} 条（种子 {jobs[0]['seed']}，"
                        "离线排队已保存，跑队列逐个执行）。")

    def queue_run_ui(self):
        try:
            res = BatchQueue().run(Path("outputs"), "placeholder",
                                   history=HistoryStore())
        except (RuntimeError, ValueError, OSError) as e:
            self.status.set(f"队列执行失败：{e}"); return
        self.status.set(f"队列完成：跑 {res['ran']}，成功 {res['done']}，"
                        f"失败 {res['failed']}（占位图非 AI 生成，已记入历史）。")

    def history_restore_ui(self):
        store = HistoryStore()
        items = store.list(limit=1)
        if not items:
            self.status.set("历史为空：先占位出图或跑队列，再回溯。"); return
        self.wf = store.restore(items[0]["id"])
        self.selected = None; self._build_params(); self.redraw()
        self.status.set(f"已回溯最近历史 {items[0]['id']}：种子/参数/工作流快照已恢复。")

    def cycle_mode(self):
        """学 ComfyUI Ctrl+B/Ctrl+M：normal→bypass→mute→normal 循环。"""
        if not self.selected:
            self.status.set("先选中节点再切状态（旁路=直通跳过，静音=该节点不跑）。"); return
        node = self.wf.node(self.selected)
        nxt = {"normal": "bypass", "bypass": "mute", "mute": "normal"}[node.mode]
        try:
            self.wf.set_node_mode(node.id, nxt)
        except ValueError:
            self.wf.set_node_mode(node.id, "mute")  # 不可旁路的节点直接静音
            nxt = "mute"
        self.redraw()
        self.status.set(f"{node.id} 状态 -> {nxt}"
                        + ("（执行时直通跳过）" if nxt == "bypass"
                           else "（不执行，下游缺输入会校验报错）" if nxt == "mute" else "（恢复正常）"))

    def expand_queue_ui(self):
        prompts = [n.params.get("text", "") for n in self.wf.find("prompt")]
        try:
            items = [p for t in prompts for p in expand_prompt(t)]
            jobs = BatchQueue().add_many(self.wf, items, "increment")
        except ValueError as e:
            self.status.set(f"展开失败：{e}（语法 {{a|b}} {{2$$a|b|c}} __光线__）"); return
        self.status.set(f"动态提示词展开 {len(items)} 条已入队，点「跑队列(占位)」或 CLI 接端点真跑。")

    def grid_ui(self):
        try:
            rep = run_grid(self.wf, [parse_axis("steps=12,25"), parse_axis("cfg=5,7")],
                           Path("outputs"), history=HistoryStore())
        except (ValueError, OSError) as e:
            self.status.set(f"网格失败：{e}"); return
        self.status.set(f"参数网格 4 格已出（占位对照，步数/CFG 差异需真端点）：{rep['html']}")

    def check_endpoint(self):
        try:
            cfg = EndpointConfig(self.ep_kind.get(), self.ep_url.get().strip())
        except ValueError as e:
            self.status.set(str(e)); return
        result = health_check(cfg, timeout=3)
        self.status.set(("端点在线：" if result["ok"] else "端点不可用：")
                        + f"{result['url']} {result['detail']}")

def create_app(root=None, workflow=None):
    root = root or tk.Tk()
    return DrawApp(root, workflow)

def run_gui(workflow=None):
    root = tk.Tk()
    DrawApp(root, workflow)
    root.mainloop()
    return 0
