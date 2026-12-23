import json, os, random, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from drawcore.core import EndpointConfig, default_workflow, execute_placeholder
from drawcore.features import (BatchQueue, HistoryStore, WORKFLOW_TEMPLATES,
                               apply_size_preset, apply_words, aspect_ratio,
                               compose_prompt, list_templates, load_template,
                               search_library, seed_sequence, size_for_ratio)
from drawcore.cli import main as cli_main

class TestTemplatesSizesSeedsWords(unittest.TestCase):
    def test_all_templates_load_and_validate(self):
        self.assertGreaterEqual(len(WORKFLOW_TEMPLATES), 8)
        for t in list_templates():
            wf = load_template(t["name"], "a puppy test")
            self.assertTrue(wf.validate().ok, (t["name"], wf.validate().errors))
            self.assertIn("a puppy test", wf.find("prompt")[0].params["text"])
        lora = load_template("LoRA串联")
        self.assertEqual(len(lora.find("lora")), 1)
        with self.assertRaises(ValueError):
            load_template("不存在")

    def test_size_presets_and_ratio(self):
        wf = apply_size_preset(default_workflow(), "横屏壁纸 16:9")
        lat = wf.find("latent")[0].params
        self.assertEqual((lat["width"], lat["height"]), (1344, 768))
        self.assertEqual(size_for_ratio("16:9", 1024), (1024, 576))
        w, h = size_for_ratio("9:16", 1000)
        self.assertEqual(w % 8, 0); self.assertEqual(h % 8, 0)
        self.assertEqual(aspect_ratio(1344, 768), "7:4")
        with self.assertRaises(ValueError):
            size_for_ratio("0:9")

    def test_seed_modes(self):
        self.assertEqual(seed_sequence(42, 3, "increment"), [42, 43, 44])
        self.assertEqual(seed_sequence(42, 3, "decrement"), [42, 41, 40])
        self.assertEqual(seed_sequence(42, 3, "fixed"), [42, 42, 42])
        rnd = seed_sequence(-1, 3, "random", rng=random.Random(7))
        self.assertEqual(len(set(rnd)), 3)
        with self.assertRaises(ValueError):
            seed_sequence(1, 2, "nope")

    def test_prompt_library_compose_dedup(self):
        self.assertIn("光线", search_library("golden"))
        self.assertIn("通用", search_library("blurry", negative=True))
        self.assertEqual(compose_prompt(["sharp focus", "Sharp Focus"], "a puppy"),
                         "a puppy, sharp focus")
        wf = apply_words(default_workflow("a puppy"), ["golden hour lighting"])
        self.assertIn("golden hour", wf.find("prompt")[0].params["text"])
        wf = apply_words(wf, ["watermark"], negative=True)  # 已有则不重复
        self.assertEqual(wf.find("negative")[0].params["text"].count("watermark"), 1)

class TestQueueAndHistory(unittest.TestCase):
    def _small_wf(self):
        wf = load_template("像素图标", "base")
        wf.node("upscale-1").params["scale"] = 1.0
        return wf

    def test_queue_placeholder_run_and_history(self):
        with tempfile.TemporaryDirectory() as d:
            q = BatchQueue(Path(d) / "q.json")
            jobs = q.add_many(self._small_wf(), ["a puppy", "a cat", "  "],
                              seed_mode="increment")
            self.assertEqual([j["seed"] for j in jobs], [42, 43])
            # 持久化：重开仍在
            q2 = BatchQueue(Path(d) / "q.json")
            self.assertEqual(q2.stats(), {"pending": 2})
            q2.move(jobs[1]["id"], -1)
            self.assertEqual(q2.jobs[0]["prompt"], "a cat")
            hist = HistoryStore(Path(d) / "h.json")
            res = q2.run(Path(d) / "out", "placeholder", history=hist)
            self.assertEqual((res["done"], res["failed"]), (2, 0))
            for j in res["results"]:
                self.assertTrue(Path(j["outputs"][0]).exists())
            self.assertEqual(len(hist.list()), 2)
            self.assertEqual(q2.clear("done"), 2)

    def test_queue_endpoint_unreachable_stays_pending(self):
        with tempfile.TemporaryDirectory() as d:
            q = BatchQueue(Path(d) / "q.json")
            q.add_many(self._small_wf(), ["a puppy"])
            def boom(req, timeout=None):
                raise OSError("connection refused")
            with self.assertRaises(RuntimeError):
                q.run(Path(d) / "out", "comfy",
                      cfg=EndpointConfig.default("comfy"), opener=boom)
            self.assertEqual(BatchQueue(Path(d) / "q.json").stats(), {"pending": 1})

    def test_queue_empty_rejected_and_remove(self):
        with tempfile.TemporaryDirectory() as d:
            q = BatchQueue(Path(d) / "q.json")
            with self.assertRaises(ValueError):
                q.add_many(self._small_wf(), ["", " "])
            job = q.add_many(self._small_wf(), ["x"])[0]
            q.remove(job["id"])
            self.assertEqual(q.jobs, [])

    def test_history_record_restore_favorite_search(self):
        with tempfile.TemporaryDirectory() as d:
            wf = self._small_wf()
            wf.node("sampler-1").params["seed"] = 123
            store = HistoryStore(Path(d) / "h.json")
            e = store.record(wf, ["out.png"], placeholder=True)
            self.assertEqual(e["params"]["seed"], 123)
            self.assertEqual(len(store.list("123")), 1)
            store.toggle_favorite(e["id"])
            self.assertEqual(len(store.list(favorite_only=True)), 1)
            wf.node("sampler-1").params["seed"] = 999  # 改原工作流不影响快照
            back = store.restore(e["id"])
            self.assertEqual(back.node("sampler-1").params["seed"], 123)
            self.assertTrue(back.validate().ok)
            store.delete(e["id"])
            self.assertEqual(store.list(), [])
            with self.assertRaises(KeyError):
                store.get("nope")

    def test_history_import_gallery_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "out"
            execute_placeholder(self._small_wf(), out)
            store = HistoryStore(Path(d) / "h.json")
            self.assertEqual(store.import_gallery(out), 1)
            self.assertEqual(store.import_gallery(out), 0)  # 去重

class TestCliV11(unittest.TestCase):
    def test_cli_templates_queue_history(self):
        with tempfile.TemporaryDirectory() as d:
            env_home = Path(d) / "home"
            old = os.environ.get("PUPPY_DRAW_HOME")
            os.environ["PUPPY_DRAW_HOME"] = str(env_home)
            try:
                wf_path = str(Path(d) / "wf.json")
                self.assertEqual(cli_main(["templates"]), 0)
                self.assertEqual(cli_main(["template", "像素图标", "--out", wf_path,
                                           "--prompt", "a puppy"]), 0)
                self.assertEqual(cli_main(["sizes"]), 0)
                self.assertEqual(cli_main(["size", "16:9", "--long", "1024"]), 0)
                self.assertEqual(cli_main(["prompts", "--search", "golden"]), 0)
                self.assertEqual(cli_main(["seeds", "--base", "10", "--count", "3"]), 0)
                qf = str(Path(d) / "q.json")
                self.assertEqual(cli_main(["queue-add", wf_path, "--queue-file", qf,
                                           "--prompt", "a puppy",
                                           "--prompt", "a cat"]), 0)
                self.assertEqual(cli_main(["queue-list", "--queue-file", qf]), 0)
                self.assertEqual(cli_main(["queue-run", "--queue-file", qf,
                                           "--out-dir", str(Path(d) / "out")]), 0)
                self.assertEqual(cli_main(["history"]), 0)
                hist = HistoryStore(env_home / "history.json")
                self.assertEqual(len(hist.list()), 2)
                eid = hist.list()[0]["id"]
                restored = str(Path(d) / "restored.json")
                self.assertEqual(cli_main(["history-restore", eid,
                                           "--out", restored]), 0)
                self.assertTrue(Path(restored).exists())
                self.assertEqual(cli_main(["version"]), 0)
            finally:
                if old is None:
                    os.environ.pop("PUPPY_DRAW_HOME", None)
                else:
                    os.environ["PUPPY_DRAW_HOME"] = old

if __name__ == "__main__":
    unittest.main()
