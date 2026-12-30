import argparse, json, sys, time
from pathlib import Path
from .core import (NODE_TYPES, PARAM_PRESETS, STYLE_PRESETS, VERSION, EndpointConfig,
                   Workflow, apply_preset, default_workflow, execute_placeholder,
                   fetch_comfy_images, gallery, health_check, resolve_prompt,
                   img2img_workflow, submit_comfy, submit_sdwebui, to_comfy_api,
                   to_sdwebui_payload)
from .features import (BatchQueue, HistoryStore, SEED_MODES, SIZE_PRESETS,
                       apply_size, apply_size_preset, apply_words, aspect_ratio,
                       expand_prompt, grid_variants, list_templates,
                       load_template, parse_axis, run_grid, search_library,
                       seed_sequence, set_prompt, size_for_ratio)

def _cfg(a):
    kind = getattr(a, "kind", None) or "comfy"
    url = getattr(a, "url", None)
    return EndpointConfig(kind, url) if url else EndpointConfig.default(kind)

def main(argv=None):
    p = argparse.ArgumentParser(prog="puppy-draw", description="小狗绘图：节点工作流 AI 出图（无广告）")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("gui"); sub.add_parser("version"); sub.add_parser("nodes")
    sub.add_parser("presets")
    n = sub.add_parser("new"); n.add_argument("--out", default="workflow.json")
    n.add_argument("--prompt"); n.add_argument("--preset", default="均衡",
                                              choices=list(PARAM_PRESETS))
    for name in ("validate", "show", "comfy-json", "sd-payload"):
        q = sub.add_parser(name); q.add_argument("file")
    ap = sub.add_parser("apply-preset"); ap.add_argument("file")
    ap.add_argument("preset", choices=list(PARAM_PRESETS)); ap.add_argument("--out")
    r = sub.add_parser("run"); r.add_argument("file")
    r.add_argument("--out-dir", default="outputs")
    r.add_argument("--mode", default="placeholder",
                   choices=["placeholder", "comfy", "sdwebui"])
    r.add_argument("--url"); r.add_argument("--wait", type=int, default=0,
                                             help="comfy 模式轮询等待秒数")
    r.add_argument("--no-history", action="store_true")
    h = sub.add_parser("health"); h.add_argument("--kind", default="comfy",
                                                  choices=["comfy", "sdwebui"])
    h.add_argument("--url")
    c = sub.add_parser("config"); c.add_argument("--kind", default="comfy",
                                                  choices=["comfy", "sdwebui"])
    c.add_argument("--url"); c.add_argument("--save", action="store_true")
    g = sub.add_parser("gallery"); g.add_argument("dir", nargs="?", default="outputs")
    tp = sub.add_parser("templates"); tp.add_argument("--search", default="")
    sub.add_parser("sizes")
    ex = sub.add_parser("expand", help="动态提示词展开 {a|b} {2$$a|b|c} __光线__")
    ex.add_argument("template"); ex.add_argument("--mode", default="combinatorial",
                    choices=["combinatorial", "random"])
    ex.add_argument("--count", type=int, default=10); ex.add_argument("--seed", type=int, default=42)
    ex.add_argument("--max", type=int, default=100); ex.add_argument("--wildcard-dir")
    ex.add_argument("--queue", help="工作流 JSON：展开结果逐条入队")
    ex.add_argument("--queue-file")
    gr = sub.add_parser("grid", help="参数网格对比（学 SwarmUI Grid/X/Y Plot）")
    gr.add_argument("file"); gr.add_argument("--x", required=True, help="如 steps=12,25")
    gr.add_argument("--y", help="如 cfg=5,7"); gr.add_argument("--out-dir", default="outputs")
    gr.add_argument("--queue", action="store_true", help="变体入队（接真端点跑）而非占位出图")
    gr.add_argument("--queue-file"); gr.add_argument("--no-history", action="store_true")
    nm = sub.add_parser("node-mode", help="节点状态 normal/bypass/mute（学 ComfyUI）")
    nm.add_argument("file"); nm.add_argument("node_id")
    nm.add_argument("mode", choices=["normal", "bypass", "mute"]); nm.add_argument("--out")
    tg = sub.add_parser("tags", help="工作流标签（学 InvokeAI Workflow Tags）")
    tg.add_argument("file"); tg.add_argument("--add", action="append", default=[])
    tg.add_argument("--remove", action="append", default=[])
    im = sub.add_parser("img2img", help="建图生图工作流（可带蒙版/ControlNet）")
    im.add_argument("image"); im.add_argument("--out", default="workflow.json")
    im.add_argument("--prompt"); im.add_argument("--denoise", type=float, default=0.6)
    im.add_argument("--mask", default="")
    im.add_argument("--controlnet", default="", help="ControlNet 模型文件名")
    im.add_argument("--control-image", default="")
    im.add_argument("--preprocessor", default="none")
    im.add_argument("--preset", default="均衡", choices=list(PARAM_PRESETS))
    t = sub.add_parser("template"); t.add_argument("name")
    t.add_argument("--out", default="workflow.json"); t.add_argument("--prompt")
    sz = sub.add_parser("size"); sz.add_argument("spec", help="尺寸预设名或比例如 16:9")
    sz.add_argument("--long", type=int, default=1024); sz.add_argument("--apply")
    pr = sub.add_parser("prompts"); pr.add_argument("--negative", action="store_true")
    pr.add_argument("--search", default=""); pr.add_argument("--apply")
    pr.add_argument("--pick", action="append", default=[])
    sd = sub.add_parser("seeds"); sd.add_argument("--base", type=int, default=42)
    sd.add_argument("--count", type=int, default=5)
    sd.add_argument("--mode", default="increment", choices=list(SEED_MODES))
    qa = sub.add_parser("queue-add"); qa.add_argument("file")
    qa.add_argument("--prompt", action="append", default=[])
    qa.add_argument("--prompts-file"); qa.add_argument("--negative")
    qa.add_argument("--seed-mode", default="increment", choices=list(SEED_MODES))
    qa.add_argument("--expand", choices=["combinatorial", "random"],
                    help="先把每条提示词按动态语法展开再入队")
    qa.add_argument("--expand-seed", type=int, default=42)
    qa.add_argument("--expand-count", type=int, default=10)
    qa.add_argument("--queue-file")
    for nm in ("queue-list", "queue-clear"):
        q = sub.add_parser(nm); q.add_argument("--queue-file")
        if nm == "queue-clear": q.add_argument("--status", default="done")
    qr = sub.add_parser("queue-run"); qr.add_argument("--queue-file")
    qr.add_argument("--out-dir", default="outputs")
    qr.add_argument("--mode", default="placeholder",
                    choices=["placeholder", "comfy", "sdwebui"])
    qr.add_argument("--url"); qr.add_argument("--wait", type=int, default=0)
    qr.add_argument("--no-history", action="store_true")
    qm = sub.add_parser("queue-move"); qm.add_argument("job_id")
    qm.add_argument("delta", type=int); qm.add_argument("--queue-file")
    qd = sub.add_parser("queue-remove"); qd.add_argument("job_id")
    qd.add_argument("--queue-file")
    qrt = sub.add_parser("queue-retry"); qrt.add_argument("job_id", nargs="?")
    qrt.add_argument("--queue-file")
    qc = sub.add_parser("queue-cancel"); qc.add_argument("job_id")
    qc.add_argument("--queue-file")
    hl = sub.add_parser("history"); hl.add_argument("--search", default="")
    hl.add_argument("--favorite", action="store_true"); hl.add_argument("--history-file")
    for nm in ("history-restore", "history-favorite", "history-delete"):
        q = sub.add_parser(nm); q.add_argument("entry_id"); q.add_argument("--history-file")
        if nm == "history-restore": q.add_argument("--out", default="workflow.json")
    hi = sub.add_parser("history-import"); hi.add_argument("dir", nargs="?", default="outputs")
    hi.add_argument("--history-file")
    a = p.parse_args(argv)
    try:
        if a.cmd in (None, "gui"):
            from .gui import run_gui; return run_gui()
        elif a.cmd == "version": print(f"puppy-draw {VERSION}")
        elif a.cmd == "nodes":
            for key, spec in NODE_TYPES.items():
                print(f"{key:10s} {spec['label']}  入:{spec['inputs']} 出:{spec['outputs']}")
        elif a.cmd == "presets":
            print("参数预设：", "、".join(PARAM_PRESETS))
            print("风格预设：", "、".join(STYLE_PRESETS))
            for name, pr in PARAM_PRESETS.items(): print(f"  {name}: {pr}")
        elif a.cmd == "new":
            wf = default_workflow(a.prompt, a.preset)
            print("已建默认工作流：", wf.save_json(a.out))
            v = wf.validate()
            print("校验：", "通过" if v.ok else "；".join(v.errors))
            for w in v.warnings: print("提醒：", w)
        elif a.cmd == "validate":
            wf = Workflow.load_json(a.file); v = wf.validate()
            print("执行顺序：", " → ".join(wf.topological_order()) if v.ok else "（有错误）")
            print("校验：", "通过" if v.ok else "未通过")
            for e in v.errors: print("错误：", e)
            for w in v.warnings: print("提醒：", w)
            return 0 if v.ok else 1
        elif a.cmd == "show":
            wf = Workflow.load_json(a.file)
            pos, neg = resolve_prompt(wf)
            print(f"工作流：{wf.name}（{len(wf.nodes)} 节点 / {len(wf.edges)} 连线）"
                  + (f" 标签：{' '.join(wf.tags)}" if wf.tags else ""))
            for node in wf.nodes:
                mark = {"bypass": "（旁路）", "mute": "（静音）"}.get(node.mode, "")
                print(f"  {node.id} [{NODE_TYPES.get(node.type, {}).get('label', node.type)}]{mark} {node.params}")
            print("正向提示词：", pos); print("负向提示词：", neg)
        elif a.cmd == "apply-preset":
            wf = apply_preset(Workflow.load_json(a.file), a.preset)
            print("已套用预设并保存：", wf.save_json(a.out or a.file))
        elif a.cmd == "comfy-json":
            print(json.dumps(to_comfy_api(Workflow.load_json(a.file)),
                             ensure_ascii=False, indent=2))
        elif a.cmd == "sd-payload":
            print(json.dumps(to_sdwebui_payload(Workflow.load_json(a.file)),
                             ensure_ascii=False, indent=2))
        elif a.cmd == "health":
            print(json.dumps(health_check(_cfg(a)), ensure_ascii=False, indent=2))
        elif a.cmd == "config":
            cfg = _cfg(a)
            if a.save: print("已保存端点配置：", cfg.save())
            print(json.dumps({"kind": cfg.kind, "base_url": cfg.base_url},
                             ensure_ascii=False))
        elif a.cmd == "gallery":
            items = gallery(a.dir)
            if not items: print("画廊为空（先 run 出图）")
            for it in items:
                tag = "占位" if it["placeholder"] else "真图"
                print(f"[{tag}] {it['image']} 种子={it['seed']} {it['width']}x{it['height']}  {it['prompt'][:60]}")
        elif a.cmd == "run":
            wf = Workflow.load_json(a.file)
            if a.mode == "placeholder":
                print("模式：占位预览（无模型/无端点时验证管线，不是 AI 出图）")
                result = execute_placeholder(wf, a.out_dir)
                for line in result["log"]: print(" ", line)
                for w in result["warnings"]: print("提醒：", w)
                print("已保存：", ", ".join(result["saved"]) or "（无保存节点）")
                if not a.no_history:
                    e = HistoryStore().record(wf, result["saved"], placeholder=True)
                    print("已记入历史：", e["id"], "（history-restore 可回溯）")
            elif a.mode == "comfy":
                cfg = EndpointConfig("comfy", a.url) if a.url else EndpointConfig.default("comfy")
                health = health_check(cfg)
                if not health["ok"]:
                    print("错误：", health["detail"], file=sys.stderr); return 1
                pid = submit_comfy(wf, cfg); print("已提交 ComfyUI 队列，prompt_id =", pid)
                _saved = []
                deadline = time.time() + max(0, a.wait)
                while True:
                    got = fetch_comfy_images(cfg, pid, a.out_dir)
                    if got["done"]:
                        _saved = got["saved"]
                        print("已下载：", ", ".join(got["saved"])); break
                    if time.time() >= deadline:
                        print(f"尚未完成（可用 --wait 秒数等待），prompt_id={pid}"); break
                    time.sleep(2)
                if not a.no_history:
                    e = HistoryStore().record(wf, _saved, placeholder=False,
                                              source="comfy")
                    print("已记入历史：", e["id"], f"（prompt_id={pid}）")
            else:
                cfg = EndpointConfig("sdwebui", a.url) if a.url else EndpointConfig.default("sdwebui")
                health = health_check(cfg)
                if not health["ok"]:
                    print("错误：", health["detail"], file=sys.stderr); return 1
                result = submit_sdwebui(wf, cfg, a.out_dir)
                print("已保存：", ", ".join(result["saved"]))
                if not a.no_history:
                    e = HistoryStore().record(wf, result["saved"],
                                              placeholder=False, source="sdwebui")
                    print("已记入历史：", e["id"])
        elif a.cmd == "img2img":
            wf = img2img_workflow(a.image, a.prompt, a.denoise, a.mask,
                                  a.controlnet, a.control_image,
                                  a.preprocessor, a.preset)
            print("已建图生图工作流：", wf.save_json(a.out),
                  f"（denoise={a.denoise}"
                  + ("，带蒙版局部重绘" if a.mask else "")
                  + (f"，ControlNet {a.controlnet}/{a.preprocessor}"
                     if a.controlnet else "") + "）")
            print("下一步：run 占位预览，或填模型后 run --mode comfy/sdwebui 真出图"
                  "（ComfyUI 需把输入图放进其 input 目录）")
        elif a.cmd == "templates":
            for t in list_templates(a.search):
                print(f"{t['name']}：{t['desc']}（预设 {t['preset']} / 风格 {t['style']} / {t['size']} / 标签 {t['tags']}）")
        elif a.cmd == "template":
            wf = load_template(a.name, a.prompt)
            print("已载入模板并保存：", wf.save_json(a.out), f"（{len(wf.nodes)} 节点，校验通过）")
        elif a.cmd == "sizes":
            for name, (w, h) in SIZE_PRESETS.items():
                print(f"{name}: {w}x{h}（{aspect_ratio(w, h)}）")
        elif a.cmd == "size":
            if a.spec in SIZE_PRESETS:
                w, h = SIZE_PRESETS[a.spec]
            else:
                w, h = size_for_ratio(a.spec, a.long)
            print(f"{a.spec} -> {w}x{h}（{aspect_ratio(w, h)}，已对齐 8 的倍数）")
            if a.apply:
                wf = apply_size(Workflow.load_json(a.apply), w, h)
                print("已应用并保存：", wf.save_json(a.apply))
        elif a.cmd == "prompts":
            lib = search_library(a.search, a.negative)
            for cat, words in lib.items():
                print(f"[{cat}] " + " / ".join(words))
            if a.apply and a.pick:
                wf = apply_words(Workflow.load_json(a.apply), a.pick, a.negative)
                print("已拼入并保存：", wf.save_json(a.apply))
                pos, neg = resolve_prompt(wf)
                print("负向提示词：" if a.negative else "正向提示词：",
                      neg if a.negative else pos)
        elif a.cmd == "seeds":
            print("种子序列：", seed_sequence(a.base, a.count, a.mode))
        elif a.cmd == "queue-add":
            prompts = list(a.prompt)
            if a.prompts_file:
                prompts += [ln.strip() for ln in
                            Path(a.prompts_file).read_text(encoding="utf-8").splitlines()]
            if a.expand:
                prompts = [p for t in prompts if t.strip() for p in
                           expand_prompt(t, a.expand, a.expand_count, a.expand_seed)]
            jobs = BatchQueue(a.queue_file).add_many(
                Workflow.load_json(a.file), prompts, a.seed_mode, a.negative)
            for j in jobs:
                print(f"已排队 {j['id']} 种子={j['seed']} {j['prompt'][:60]}")
        elif a.cmd == "queue-list":
            q = BatchQueue(a.queue_file)
            print("队列统计：", q.stats() or "空")
            for j in q.jobs:
                extra = j["error"] or j.get("prompt_id") or ", ".join(j["outputs"])
                print(f"[{j['status']}] {j['id']} 种子={j['seed']} "
                      f"{j.get('label','')} {j['prompt'][:50]} {extra}")
        elif a.cmd == "queue-run":
            q = BatchQueue(a.queue_file)
            cfg = None
            if a.mode != "placeholder":
                cfg = EndpointConfig(a.mode, a.url) if a.url else EndpointConfig.default(a.mode)
            hist = None if a.no_history else HistoryStore()
            res = q.run(a.out_dir, a.mode, cfg=cfg, history=hist, wait=a.wait)
            print(f"队列执行：跑 {res['ran']}，成功 {res['done']}，失败 {res['failed']}")
            for j in res["results"]:
                print(f"[{j['status']}] {j['id']} 种子={j['seed']} "
                      + (j["error"] or j.get("prompt_id") or ", ".join(j["outputs"])))
            return 0 if res["failed"] == 0 else 1
        elif a.cmd == "queue-clear":
            print("已清除：", BatchQueue(a.queue_file).clear(a.status), "条")
        elif a.cmd == "queue-move":
            j = BatchQueue(a.queue_file).move(a.job_id, a.delta)
            print("已移动：", j["id"])
        elif a.cmd == "queue-remove":
            print("已移除：", BatchQueue(a.queue_file).remove(a.job_id)["id"])
        elif a.cmd == "history":
            items = HistoryStore(a.history_file).list(a.search, a.favorite)
            if not items: print("历史为空（先 run 或 queue-run 出图）")
            for e in items:
                p = e["params"]
                print(f"{'★' if e.get('favorite') else ' '} {e['id']} "
                      f"[{'占位' if e['placeholder'] else e['source']}] 种子={p.get('seed')} "
                      f"{p.get('width')}x{p.get('height')} 步{p.get('steps')} {e['prompt'][:60]}")
        elif a.cmd == "history-restore":
            wf = HistoryStore(a.history_file).restore(a.entry_id)
            print("已回溯工作流（种子/参数/快照）并保存：", wf.save_json(a.out))
        elif a.cmd == "history-favorite":
            e = HistoryStore(a.history_file).toggle_favorite(a.entry_id)
            print("收藏状态：", e["id"], e["favorite"])
        elif a.cmd == "history-delete":
            print("已删除历史：", HistoryStore(a.history_file).delete(a.entry_id)["id"])
        elif a.cmd == "expand":
            items = expand_prompt(a.template, a.mode, a.count, a.seed,
                                  wildcard_dir=a.wildcard_dir, max_results=a.max)
            for it in items: print(it)
            print(f"共展开 {len(items)} 条（{a.mode}）")
            if a.queue:
                base = Workflow.load_json(a.queue)
                jobs = BatchQueue(a.queue_file).add_many(base, items, "increment")
                print(f"已入队 {len(jobs)} 条（queue-run 执行，--mode comfy/sdwebui 真出图）")
        elif a.cmd == "grid":
            axes = [parse_axis(a.x)] + ([parse_axis(a.y)] if a.y else [])
            wf = Workflow.load_json(a.file)
            if a.queue:
                variants = grid_variants(wf, axes)
                items = [(v["workflow"],
                          v["workflow"].find("prompt")[0].params.get("text", "")
                          if v["workflow"].find("prompt") else "", v["label"])
                         for v in variants]
                jobs = BatchQueue(a.queue_file).add_workflows(items)
                for j in jobs: print(f"已入队 {j['id']} {j['label']}")
                print(f"网格 {len(jobs)} 个变体已入队（queue-run --mode comfy/sdwebui 真出图对照）")
            else:
                hist = None if a.no_history else HistoryStore()
                rep = run_grid(wf, axes, a.out_dir, history=hist)
                for c in rep["cells"]:
                    print(f"[{c['index']}] {c['label']} -> {c['image']}")
                print(f"对照拼图：{rep['contact']}；对照表：{rep['html']} / {rep['json']}"
                      "（占位预览非 AI 生成）")
        elif a.cmd == "node-mode":
            wf = Workflow.load_json(a.file)
            wf.set_node_mode(a.node_id, a.mode)
            print("已保存：", wf.save_json(a.out or a.file),
                  f"（{a.node_id} -> {a.mode}）")
            v = wf.validate()
            print("校验：", "通过" if v.ok else "；".join(v.errors))
            for w in v.warnings: print("提醒：", w)
        elif a.cmd == "tags":
            wf = Workflow.load_json(a.file)
            for t in a.add:
                if t not in wf.tags: wf.tags.append(t)
            wf.tags = [t for t in wf.tags if t not in a.remove]
            if a.add or a.remove: wf.save_json(a.file)
            print("标签：", " ".join(wf.tags) or "（无）")
        elif a.cmd == "queue-retry":
            print("已重置为待执行：", BatchQueue(a.queue_file).retry(a.job_id), "条")
        elif a.cmd == "queue-cancel":
            j = BatchQueue(a.queue_file).cancel(a.job_id)
            print("已取消：", j["id"], j["prompt"][:50])
        elif a.cmd == "history-import":
            print("从画廊导入历史：",
                  HistoryStore(a.history_file).import_gallery(a.dir), "条")
    except (ValueError, KeyError, RuntimeError, OSError) as e:
        print("错误：", e, file=sys.stderr); return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
