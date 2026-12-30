"""v1.3.0：动态提示词展开 / 参数网格对比 / 节点旁路静音 / 标签与队列管理。"""
import json, tempfile, unittest
from pathlib import Path
from drawcore.core import (Workflow, default_workflow, execute_placeholder,
                           resolve_prompt, to_comfy_api, to_sdwebui_payload)
from drawcore.features import (BatchQueue, HistoryStore, expand_prompt,
                               grid_variants, list_templates, load_template,
                               parse_axis, run_grid)
from drawcore.cli import main as cli_main

def small_wf(prompt="a puppy"):
    wf = default_workflow(prompt, "快速预览")
    return wf

class TestDynamicPrompt(unittest.TestCase):
    def test_combinatorial_and_permutation(self):
        self.assertEqual(
            expand_prompt("a {red|blue} puppy in {summer,winter}"),
            ["a red puppy in summer", "a red puppy in winter",
             "a blue puppy in summer", "a blue puppy in winter"])

    def test_pick_k_and_range(self):
        self.assertEqual(len(expand_prompt("{2$$a|b|c} x")), 3)
        self.assertIn("a, b x", expand_prompt("{2$$a|b|c} x"))
        self.assertEqual(len(expand_prompt("{1-2$$a|b|c} x")), 6)

    def test_nested_and_wildcard_builtin(self):
        out = expand_prompt("{a {red|blue}|a green} puppy, __light__",
                            mode="random", count=5, seed=3)
        self.assertEqual(len(out), 5)
        self.assertTrue(all("puppy" in o for o in out))

    def test_random_deterministic_dedup(self):
        a = expand_prompt("puppy __光线__", mode="random", count=4, seed=7)
        b = expand_prompt("puppy __光线__", mode="random", count=4, seed=7)
        self.assertEqual(a, b)
        self.assertEqual(len(set(a)), 4)

    def test_wildcard_dir_and_errors(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "color.txt").write_text("# 注释\nred\n\nblue\n", encoding="utf-8")
            self.assertEqual(expand_prompt("{__color__} puppy", wildcard_dir=d),
                             ["red puppy", "blue puppy"])
        with self.assertRaises(ValueError):
            expand_prompt("__不存在__ puppy")
        with self.assertRaises(ValueError):
            expand_prompt("a {red|blue puppy")
        with self.assertRaises(ValueError):  # 爆量上限
            expand_prompt("{a|b}" * 8)
        with self.assertRaises(ValueError):  # 循环通配符
            expand_prompt("__x__", wildcards={"x": ["__x__"]})

class TestGrid(unittest.TestCase):
    def test_variants_no_mutate_original(self):
        wf = small_wf()
        vs = grid_variants(wf, [parse_axis("steps=12,25"), parse_axis("cfg=5,7")])
        self.assertEqual(len(vs), 4)
        self.assertEqual(vs[0]["label"], "steps=12 cfg=5")
        self.assertEqual(vs[3]["workflow"].node("sampler-1").params["cfg"], 7.0)
        self.assertEqual(wf.node("sampler-1").params["steps"], 12)

    def test_grid_style_size_prompt_axes_and_caps(self):
        wf = small_wf()
        vs = grid_variants(wf, [parse_axis("style=动漫,水彩"),
                                parse_axis("size=512x512")])
        self.assertEqual(vs[0]["workflow"].node("style-1").params["style"], "动漫")
        with self.assertRaises(ValueError):
            grid_variants(wf, [parse_axis("seed=" + ",".join(str(i) for i in range(100)))])
        with self.assertRaises(ValueError):
            parse_axis("bogus=1,2")
        with self.assertRaises(ValueError):
            grid_variants(wf, [parse_axis("steps=999")])

    def test_run_grid_contact_and_report(self):
        with tempfile.TemporaryDirectory() as d:
            rep = run_grid(small_wf(), [parse_axis("seed=1,2")], d)
            self.assertEqual(len(rep["cells"]), 2)
            self.assertTrue(Path(rep["contact"]).exists())
            self.assertTrue(Path(rep["html"]).exists())
            data = json.loads(Path(rep["json"]).read_text(encoding="utf-8"))
            self.assertTrue(data["placeholder"])
            self.assertIn("真端点", data["note"])
            # 两格种子不同 -> 文件不互相覆盖
            imgs = [c["image"] for c in rep["cells"]]
            self.assertEqual(len(set(imgs)), 2)

class TestNodeMode(unittest.TestCase):
    def test_bypass_style_prompt_and_endpoints(self):
        wf = small_wf()
        wf.node("style-1").params["style"] = "写实"
        wf.node("model-1").params["checkpoint"] = "m.safetensors"
        self.assertIn("photorealistic", resolve_prompt(wf)[0])
        wf.set_node_mode("style-1", "bypass")
        self.assertEqual(resolve_prompt(wf)[0], "a puppy")
        self.assertTrue(wf.validate().ok)
        api = to_comfy_api(wf)
        texts = [v["inputs"]["text"] for v in api.values()
                 if v["class_type"] == "CLIPTextEncode"]
        self.assertIn("a puppy", texts)
        self.assertEqual(to_sdwebui_payload(wf)["prompt"], "a puppy")
        wf.set_node_mode("style-1", "normal")
        self.assertIn("photorealistic", resolve_prompt(wf)[0])

    def test_bypass_upscale_and_invalid_bypass(self):
        wf = small_wf()
        wf.node("upscale-1").params["scale"] = 2.0
        wf.node("model-1").params["checkpoint"] = "m.safetensors"
        wf.set_node_mode("upscale-1", "bypass")
        classes = [v["class_type"] for v in to_comfy_api(wf).values()]
        self.assertNotIn("ImageScaleBy", classes)
        with self.assertRaises(ValueError):
            wf.set_node_mode("sampler-1", "bypass")
        with self.assertRaises(ValueError):
            wf.set_node_mode("style-1", "bogus")

    def test_mute_branch_and_downstream_error(self):
        wf = small_wf()
        wf.set_node_mode("upscale-1", "mute")  # save 缺输入 -> 校验报错（学 ComfyUI）
        self.assertFalse(wf.validate().ok)
        wf.set_node_mode("save-1", "mute")  # 整支都静音 -> 通过但警告不落盘
        v = wf.validate()
        self.assertTrue(v.ok)
        self.assertTrue(any("不会落盘" in w for w in v.warnings))
        wf2 = small_wf()
        wf2.set_node_mode("model-1", "mute")  # 采样器 model 落空 -> 错误
        self.assertFalse(wf2.validate().ok)

    def test_mode_and_tags_roundtrip_old_json(self):
        wf = small_wf()
        wf.set_node_mode("style-1", "bypass")
        wf.tags = ["狗狗", "测试"]
        wf2 = Workflow.from_dict(json.loads(json.dumps(wf.to_dict())))
        self.assertEqual(wf2.node("style-1").mode, "bypass")
        self.assertEqual(wf2.tags, ["狗狗", "测试"])
        old = wf.to_dict()
        for n in old["nodes"]:
            n.pop("mode", None)
        old.pop("tags", None)
        wf3 = Workflow.from_dict(old)  # 旧版 JSON 兼容
        self.assertEqual(wf3.node("style-1").mode, "normal")
        self.assertEqual(wf3.tags, [])

    def test_execute_bypass_placeholder(self):
        with tempfile.TemporaryDirectory() as d:
            wf = small_wf()
            wf.set_node_mode("style-1", "bypass")
            res = execute_placeholder(wf, d)
            self.assertEqual(len(res["saved"]), 1)
            self.assertEqual(res["prompt"], "a puppy")
            self.assertTrue(any("旁路" in line for line in res["log"]))
            meta = json.loads(Path(res["saved"][0]).with_suffix(".json")
                              .read_text(encoding="utf-8"))
            modes = {n["id"]: n.get("mode") for n in meta["workflow"]["nodes"]}
            self.assertEqual(modes["style-1"], "bypass")  # 元数据保留原图状态

class TestQueueHistoryTags(unittest.TestCase):
    def test_queue_retry_cancel_add_workflows(self):
        with tempfile.TemporaryDirectory() as d:
            q = BatchQueue(str(Path(d) / "q.json"))
            jobs = q.add_many(small_wf(), ["a puppy", "a cat"])
            q.jobs[0]["status"] = "failed"; q.jobs[0]["error"] = "x"; q._save()
            self.assertEqual(q.retry(), 1)
            self.assertEqual(q.jobs[0]["status"], "pending")
            q.cancel(jobs[1]["id"])
            self.assertEqual(q.jobs[1]["status"], "cancelled")
            with self.assertRaises(ValueError):
                q.cancel(jobs[1]["id"])
            vs = grid_variants(small_wf(), [parse_axis("seed=5,6")])
            added = q.add_workflows([(v["workflow"], "a puppy", v["label"])
                                     for v in vs])
            self.assertEqual([j["label"] for j in added], ["seed=5", "seed=6"])
            self.assertEqual([j["seed"] for j in added], [5, 6])

    def test_history_search_broad_and_template_tags(self):
        with tempfile.TemporaryDirectory() as d:
            h = HistoryStore(str(Path(d) / "h.json"))
            wf = small_wf("a red puppy")
            wf.node("model-1").params["checkpoint"] = "special-model.safetensors"
            h.record(wf, [], placeholder=True)
            self.assertEqual(len(h.list("special-model")), 1)
            self.assertEqual(len(h.list("blurry")), 1)  # 负向词也可搜
            self.assertEqual(len(h.list("不存在xyz")), 0)
        hits = list_templates("动漫")
        self.assertTrue(any(t["name"] == "动漫竖屏" for t in hits))
        self.assertTrue(load_template("动漫竖屏").tags)

    def test_cli_expand_grid_node_mode_tags(self):
        with tempfile.TemporaryDirectory() as d:
            wf_path = str(Path(d) / "wf.json")
            small_wf().save_json(wf_path)
            self.assertEqual(cli_main(["expand", "a {red|blue} puppy"]), 0)
            self.assertEqual(cli_main(["node-mode", wf_path, "style-1", "bypass"]), 0)
            self.assertEqual(Workflow.load_json(wf_path).node("style-1").mode,
                             "bypass")
            self.assertEqual(cli_main(["tags", wf_path, "--add", "狗狗"]), 0)
            self.assertEqual(Workflow.load_json(wf_path).tags, ["狗狗"])
            qf = str(Path(d) / "q.json")
            self.assertEqual(cli_main(["grid", wf_path, "--x", "seed=1,2",
                                       "--queue", "--queue-file", qf]), 0)
            self.assertEqual(len(BatchQueue(qf).jobs), 2)
            self.assertEqual(cli_main(["queue-add", wf_path, "--prompt",
                                       "a {red|blue} cat", "--expand",
                                       "combinatorial", "--queue-file", qf]), 0)
            self.assertEqual(len(BatchQueue(qf).jobs), 4)

if __name__ == "__main__":
    unittest.main()
