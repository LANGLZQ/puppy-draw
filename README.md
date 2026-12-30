# 小狗绘图 puppy-draw

节点工作流 AI 出图：把「提示词 → 风格 → 采样 ← 模型/负向/尺寸 → 放大 → 保存」
摆成节点图，连线校验、拓扑执行、参数预设、工作流 JSON 导入导出。
可对接你本机已装的 ComfyUI / Stable Diffusion WebUI 真出图；没有模型/端点时
诚实提示，并能生成占位预览图验证整条管线。无广告、无会员、无弹窗、数据全在本机。

> 诚实说明：本软件不内置、不下载扩散模型。占位图是确定性渐变图（同提示词+种子
> 同图），明确标注 placeholder，不是 AI 生成。真出图必须自备本地端点和模型。

## 用法
```bash
python puppy_draw.py                 # 图形界面（节点画布：拖拽/连线/改参数）
python puppy_draw.py new --out wf.json --prompt "a cute puppy" --preset 均衡
python puppy_draw.py validate wf.json        # 连线/参数校验 + 执行顺序
python puppy_draw.py show wf.json            # 节点与最终提示词
python puppy_draw.py presets                 # 参数预设与风格预设
python puppy_draw.py apply-preset wf.json 高清精细
python puppy_draw.py run wf.json --out-dir outputs          # 占位出图（验证管线）
python puppy_draw.py gallery outputs         # 画廊（提示词/种子/占位或真图）
python puppy_draw.py health --kind comfy     # 检查本地 ComfyUI 是否在线
python puppy_draw.py health --kind sdwebui   # 检查本地 SD WebUI（需 --api 启动）
python puppy_draw.py comfy-json wf.json      # 导出 ComfyUI API 格式 JSON
python puppy_draw.py sd-payload wf.json      # 导出 SD WebUI txt2img 载荷
python puppy_draw.py run wf.json --mode comfy --wait 120    # 提交 ComfyUI 并下载
python puppy_draw.py run wf.json --mode sdwebui             # SD WebUI 真出图
python puppy_draw.py nodes                   # 节点类型清单
python puppy_draw.py templates               # v1.1 模板库（8 个自写模板）
python puppy_draw.py template 动漫竖屏 --out wf.json --prompt "a puppy"
python puppy_draw.py sizes                   # 尺寸预设；size 16:9 --long 1024 算比例
python puppy_draw.py prompts --search golden # 词库搜索；--apply wf.json --pick "..." 拼入
python puppy_draw.py queue-add wf.json --prompt "a puppy" --prompt "a cat"  # 批量排队
python puppy_draw.py queue-list              # 队列状态（离线持久化，重启不丢）
python puppy_draw.py queue-run --out-dir outputs   # 逐个执行（--mode comfy/sdwebui 真提交）
python puppy_draw.py history                 # 出图历史（种子/参数/快照）
python puppy_draw.py history-restore <id> --out wf.json  # 一键回溯复用
python puppy_draw.py seeds --base 42 --count 5 --mode increment
python puppy_draw.py img2img in.png --prompt "a blue puppy" --denoise 0.6  # v1.2 图生图
python puppy_draw.py img2img in.png --mask mask.png --controlnet cn.safetensors --preprocessor canny
python puppy_draw.py expand "a {red|blue} puppy, __光线__"          # v1.3 动态提示词全组合
python puppy_draw.py expand "a puppy {2$$moonlight|soft light|rim light}" --mode random --count 5 --seed 7
python puppy_draw.py expand "a {red|blue} cat" --queue wf.json      # 展开后逐条入队
python puppy_draw.py grid wf.json --x steps=12,25 --y cfg=5,7       # 参数网格对照拼图+表
python puppy_draw.py grid wf.json --x seed=1,2,3 --queue            # 变体入队接真端点跑
python puppy_draw.py node-mode wf.json style-1 bypass               # 旁路风格节点（mute 静音）
python puppy_draw.py tags wf.json --add 狗狗 --add 测试              # 工作流标签
python puppy_draw.py templates --search 动漫                         # 模板按标签/风格检索
python puppy_draw.py queue-cancel <id> / queue-retry                # 取消待执行 / 失败重跑
```

## 真出图前置条件
1. 本机装好 ComfyUI（默认 http://127.0.0.1:8188）或 SD WebUI（以 `--api` 启动，
   默认 http://127.0.0.1:7860），并下载好 checkpoint 模型。
2. 在工作流「模型」节点填 checkpoint 文件名（须与端点 models 目录里真实文件一致）。
3. `health` 检查在线后，用 `--mode comfy/sdwebui` 运行；或在 GUI 里填端点地址检查。

## 节点
正向提示词 / 负向提示词 / 风格预设（写实/动漫/水彩/油画/像素/赛博朋克/国风）/
模型 / LoRA / 画布尺寸 / 采样器（种子/步数/CFG/采样器/调度器）/ 放大 / 保存图片。
端口带类型（TEXT/MODEL/LATENT/IMAGE），类型不匹配、端口占用、成环都会被拒绝。

## v1.2.0 新增
图生图（输入图片节点+denoise，蒙版局部重绘）、ControlNet 节点（强度/
起止百分比/预处理器选择，可串联）；ComfyUI 转 LoadImage→VAEEncode
（/ForInpaint）+ControlNetApplyAdvanced，SD WebUI 切 img2img 接口+
ControlNet 扩展参数；占位模式纯标准库解码 PNG/PPM/BMP 并按 denoise
混合预览（蒙版亮处才变，明确非 AI 重绘；JPEG 需转 PNG 或接真端点）。
ComfyUI 真出图时输入图/控制图/蒙版须放进其 input 目录（节点写文件名）。

## v1.1.0 新增
模板库一键载入、批量队列（多提示词离线排队+种子模式+逐个提交，端点不可达
保持 pending 如实报错）、出图历史与参数回溯（种子/参数/工作流快照可复用、
收藏/搜索）、正负向词库自写扩充、尺寸预设与比例计算。GUI 侧栏同色系分组。

## v1.3.0 新增
动态提示词展开（{a|b} 选项、{a,b} 排列、{2$$a|b|c} 组合、__光线__ 通配符，
组合防爆量/随机种子可复现，可直接入队）、参数网格对比（两轴扫参数出对照
拼图与 HTML/JSON 表，或入队接真端点）、节点旁路/静音（临时关风格/LoRA/
ControlNet/放大不用拆线，静音缺输入校验报错）、工作流标签与模板检索、
队列取消/失败重跑。占位网格只随提示词/种子变化，步数/CFG 差异需真端点。

## 短板（v1.3.0）
- 不内置模型与推理引擎，真出图依赖本地 ComfyUI/SD WebUI；未在真 GPU 端点上验证
  （HTTP 代码路径已用假端点测试覆盖，见 tests）。
- 图生图/蒙版/ControlNet 已有节点与真端点转换，但无手绘蒙版画布/选区
  扩图（Krita AI、InvokeAI 的强项）；预处理器模型本体不内置，
  preprocessor 只是选择透传（ComfyUI 需自备预处理节点，SD 需 ControlNet 扩展）。
- GUI 连线为基础版（点源→点目标自动匹配端口），无缩放/小地图/框选；
  GUI 未真机验证（仅无头冒烟）。
- 放大在占位模式是最近邻缩放；真放大靠端点的 ImageScaleBy 节点。
路线：安卓（尚未启动，无安卓工程结构；核心纯标准库可移植，GUI 需重做）。
队列为同步逐个执行，无运行中取消/实时进度条；历史为本地 JSON，无语义搜索。
